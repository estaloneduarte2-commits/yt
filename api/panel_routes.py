# api/panel_routes.py
# =====================================================================
# Integração do Painel Web (DEV + Revenda + Vitrine) no servidor HTTP
# nativo do RevendaBot (https://github.com/estaloneduarte2-commits/yt)
#
# - Zero dependências externas (somente stdlib Python + módulos de `core/`).
# - Não altera rotas existentes do cPanel/cliente em `api/server.py`.
# - Usa o mesmo SQLite `data/bot.db` com migrações idempotentes.
# =====================================================================

import hashlib
import hmac
import importlib
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
import urllib.request
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import (
    BOT_TOKEN,
    COOKIES_CR_DIR,
    COOKIES_DIR,
    COOKIES_HBO_DIR,
    COOKIES_INVALID_DIR,
    COOKIES_PRIME_DIR,
    COOKIES_TV_DIR,
    DATA_DIR,
    DB_PATH,
    DEV_ID,
    JANELA_REATIVACAO_DIAS_PADRAO,
    MAX_REATIVACOES_POR_COMPRA,
    PRODUTOS,
    get_nome_produto,
)

PANEL_DIST_DIR = (Path(__file__).resolve().parent / "panel_dist").resolve()

COOKIE_POOL_MAP = [
    {"produtoId": "netflix_basic", "poolName": "Netflix 1 Tela", "jsonFile": "valid_cookies_1t.json", "servico": "netflix", "variacao": "basic"},
    {"produtoId": "netflix_standard", "poolName": "Netflix 2 Telas", "jsonFile": "valid_cookies_2t.json", "servico": "netflix", "variacao": "standard"},
    {"produtoId": "netflix_premium", "poolName": "Netflix 4 Telas Global", "jsonFile": "valid_cookies_4t.json", "servico": "netflix", "variacao": "premium"},
    {"produtoId": "netflix_premium_br", "poolName": "Netflix 4 Telas BR/PT", "jsonFile": "valid_cookies_4t_br.json", "servico": "netflix", "variacao": "premium_br"},
    {"produtoId": "hbo_global", "poolName": "HBO Max Global", "jsonFile": "hbomax_cookies.json", "servico": "hbo", "variacao": "global"},
    {"produtoId": "hbo_br", "poolName": "HBO Max BR", "jsonFile": "hbomax_cookies_br.json", "servico": "hbo", "variacao": "br"},
    {"produtoId": "crunchyroll", "poolName": "Crunchyroll", "jsonFile": "crunchyroll_cookies.json", "servico": "crunchyroll", "variacao": "unico"},
    {"produtoId": "primevideo_global", "poolName": "Prime Video Global", "jsonFile": "primevideo_cookies.json", "servico": "primevideo", "variacao": "global"},
    {"produtoId": "primevideo_br", "poolName": "Prime Video BR", "jsonFile": "primevideo_cookies_br.json", "servico": "primevideo", "variacao": "br"},
    {"produtoId": "clarotv_basico", "poolName": "Claro TV+ Básico", "jsonFile": "clarotv_basico.json", "servico": "clarotv", "variacao": "basico"},
    {"produtoId": "clarotv_premiere", "poolName": "Claro TV+ Premiere", "jsonFile": "clarotv_premiere.json", "servico": "clarotv", "variacao": "premiere"},
]

_SESSION_LOCK = threading.Lock()
_SESSIONS: Dict[str, Dict[str, Any]] = {}
_CAPTCHAS: Dict[str, Dict[str, Any]] = {}
_LOGIN_RATE_LIMITS: Dict[str, Dict[str, Any]] = {}
_MFA_CHALLENGES: Dict[str, Dict[str, Any]] = {}
_ACTION_MFA_CHALLENGES: Dict[str, Dict[str, Any]] = {}
_DB_INIT_DONE = False
_DB_INIT_LOCK = threading.Lock()

RATE_WINDOW_SEC = 15 * 60
RATE_LOCK_SEC = 10 * 60
MAX_LOGIN_FAILURES = 5
MFA_RESEND_COOLDOWN_SEC = 30


# =====================================================================
# HELPERS DE SEGURANÇA & HASH
# =====================================================================
def _now_iso() -> str:
    return datetime.now().isoformat()


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"


def _verify_password(password: str, stored: Optional[str]) -> bool:
    if not stored or not password:
        return False
    if stored.startswith("scrypt$"):
        parts = stored.split("$", 2)
        if len(parts) != 3:
            return False
        try:
            salt = bytes.fromhex(parts[1])
            expected = bytes.fromhex(parts[2])
            dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=len(expected))
            return hmac.compare_digest(dk, expected)
        except Exception:
            return False
    # Compatibilidade caso haja hash legado do database.py (salt:sha256)
    try:
        from core import database as db
        return bool(db.verificar_senha(password, stored))
    except Exception:
        return False


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_panel_tables() -> None:
    global _DB_INIT_DONE
    if _DB_INIT_DONE:
        return
    with _DB_INIT_LOCK:
        if _DB_INIT_DONE:
            return
        from core import database as _core_db  # garante init_db() das tabelas base
        _core_db.init_db()
        conn = _conn()
        try:
            for col_sql in [
                "ALTER TABLE revendas ADD COLUMN panel_username TEXT",
                "ALTER TABLE revendas ADD COLUMN panel_password_hash TEXT",
            ]:
                try:
                    conn.execute(col_sql)
                except Exception:
                    pass

            conn.execute("""
                CREATE TABLE IF NOT EXISTS panel_config (
                    chave TEXT PRIMARY KEY,
                    valor TEXT NOT NULL,
                    atualizado_em TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS panel_notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    type TEXT DEFAULT 'info',
                    status TEXT DEFAULT 'active',
                    criado_em TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS panel_tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    revenda_id INTEGER NOT NULL,
                    mensagem TEXT NOT NULL,
                    resposta_dev TEXT DEFAULT '',
                    status TEXT DEFAULT 'aberto',
                    criado_em TEXT NOT NULL,
                    respondido_em TEXT,
                    FOREIGN KEY (revenda_id) REFERENCES revendas(id) ON DELETE CASCADE
                )
            """)
            conn.execute("""
                UPDATE revendas
                SET panel_username = slug
                WHERE panel_username IS NULL OR panel_username = ''
            """)
            defaults = {
                "dev_username": "admin",
                "bot_payment_module": os.getenv("BOT_PAYMENT_MODULE", "mistic"),
                "default_payment_module": os.getenv("DEFAULT_PAYMENT_MODULE", "mistic"),
                "janela_reativacao_padrao": str(JANELA_REATIVACAO_DIAS_PADRAO),
                "max_reativacoes_padrao": str(MAX_REATIVACOES_POR_COMPRA),
                "mensalidade_valor_padrao": "20",
                "storefront_base_url": "",
            }
            agora = _now_iso()
            for k, v in defaults.items():
                conn.execute(
                    "INSERT OR IGNORE INTO panel_config (chave, valor, atualizado_em) VALUES (?, ?, ?)",
                    (k, v, agora),
                )
            conn.commit()
            _DB_INIT_DONE = True
        finally:
            conn.close()


def _get_cfg(chave: str, default: str = "") -> str:
    init_panel_tables()
    conn = _conn()
    try:
        row = conn.execute("SELECT valor FROM panel_config WHERE chave = ?", (chave,)).fetchone()
        return row["valor"] if row else default
    finally:
        conn.close()


def _set_cfg(chave: str, valor: str) -> None:
    init_panel_tables()
    conn = _conn()
    try:
        conn.execute(
            """
            INSERT INTO panel_config (chave, valor, atualizado_em) VALUES (?, ?, ?)
            ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor, atualizado_em = excluded.atualizado_em
            """,
            (chave, valor, _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def _needs_admin_setup() -> bool:
    env_pw = (os.getenv("DEV_PANEL_PASSWORD") or "").strip()
    if env_pw:
        return False
    return not bool(_get_cfg("dev_password_hash", ""))


def _verify_dev_login(username: str, password: str) -> bool:
    expected_user = (_get_cfg("dev_username", "admin") or "admin").strip().lower()
    if username.strip().lower() != expected_user:
        return False
    env_pw = (os.getenv("DEV_PANEL_PASSWORD") or "").strip()
    if env_pw:
        return hmac.compare_digest(password, env_pw)
    stored = _get_cfg("dev_password_hash", "")
    return _verify_password(password, stored)


def _create_session(payload: Dict[str, Any]) -> str:
    token = secrets.token_hex(32)
    with _SESSION_LOCK:
        _SESSIONS[token] = {
            **payload,
            "token": token,
            "expiresAt": time.time() + 7 * 24 * 60 * 60,
        }
    return token


def _get_session(handler) -> Optional[Dict[str, Any]]:
    auth = handler.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return None
    token = auth[7:].strip()
    if not token:
        return None
    with _SESSION_LOCK:
        sess = _SESSIONS.get(token)
        if not sess or sess["expiresAt"] < time.time():
            if token in _SESSIONS:
                del _SESSIONS[token]
            return None
        return dict(sess)


def _send_panel_json(handler, payload: Any, code: int = 200) -> None:
    body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8", "ignore")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    handler.wfile.write(body)


def _send_panel_error(handler, message: str, code: int = 400) -> None:
    _send_panel_json(handler, {"error": message}, code)


def _read_json_body(handler) -> Dict[str, Any]:
    try:
        length = int(handler.headers.get("Content-Length", 0) or 0)
        if length <= 0 or length > 10 * 1024 * 1024:
            return {}
        raw = handler.rfile.read(length).decode("utf-8", "ignore")
        parsed = json.loads(raw) if raw.strip() else {}
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _client_ip(handler) -> str:
    xff = handler.headers.get("X-Forwarded-For", "")
    if xff:
        return xff.split(",")[0].strip()
    return handler.client_address[0]


def _cleanup_auth_maps() -> None:
    now = time.time()
    for cid in [k for k, v in _CAPTCHAS.items() if v["expiresAt"] < now]:
        del _CAPTCHAS[cid]
    for mid in [k for k, v in _MFA_CHALLENGES.items() if v["expiresAt"] < now]:
        del _MFA_CHALLENGES[mid]
    for amid in [k for k, v in _ACTION_MFA_CHALLENGES.items() if v["expiresAt"] < now]:
        del _ACTION_MFA_CHALLENGES[amid]
    for rkey in [
        k for k, v in _LOGIN_RATE_LIMITS.items()
        if v["lockedUntil"] < now and (now - v["windowStart"]) > RATE_WINDOW_SEC
    ]:
        del _LOGIN_RATE_LIMITS[rkey]


def _get_rate_limit_status(keys: List[str]) -> Tuple[bool, int]:
    now = time.time()
    max_retry = 0.0
    with _SESSION_LOCK:
        _cleanup_auth_maps()
        for key in keys:
            bucket = _LOGIN_RATE_LIMITS.get(key)
            if bucket and bucket["lockedUntil"] > now:
                max_retry = max(max_retry, bucket["lockedUntil"] - now)
    return (max_retry > 0, int(max_retry + 0.999) if max_retry > 0 else 0)


def _record_login_failure(keys: List[str]) -> Tuple[bool, int, int]:
    now = time.time()
    locked = False
    min_remaining = MAX_LOGIN_FAILURES
    retry_sec = 0
    with _SESSION_LOCK:
        for key in keys:
            existing = _LOGIN_RATE_LIMITS.get(key)
            if not existing or (existing["lockedUntil"] <= now and (now - existing["windowStart"]) > RATE_WINDOW_SEC):
                bucket = {"failures": 1, "windowStart": now, "lockedUntil": 0.0}
            else:
                bucket = {
                    "failures": existing["failures"] + 1,
                    "windowStart": existing["windowStart"],
                    "lockedUntil": existing["lockedUntil"],
                }
            if bucket["failures"] >= MAX_LOGIN_FAILURES:
                bucket["lockedUntil"] = now + RATE_LOCK_SEC
                locked = True
                retry_sec = max(retry_sec, RATE_LOCK_SEC)
            min_remaining = min(min_remaining, max(0, MAX_LOGIN_FAILURES - bucket["failures"]))
            _LOGIN_RATE_LIMITS[key] = bucket
    return locked, min_remaining, retry_sec


def _clear_login_failures(keys: List[str]) -> None:
    with _SESSION_LOCK:
        for key in keys:
            _LOGIN_RATE_LIMITS.pop(key, None)


def _format_retry_time(seconds: int) -> str:
    mins = seconds // 60
    secs = seconds % 60
    if mins > 0:
        return f"{mins} min {secs}s" if secs > 0 else f"{mins} min"
    return f"{secs}s"


def _mask_chat_id(chat_id: Any) -> str:
    raw = str(chat_id or "").strip()
    if len(raw) <= 4:
        return "••••"
    return f"ID ••••{raw[-4:]}"


def _hash_mfa_code(mfa_token: str, code: str) -> str:
    return hashlib.sha256(f"{mfa_token}:{code}".encode("utf-8")).hexdigest()


def _verify_mfa_code_hash(mfa_token: str, code: str, expected_hex: str) -> bool:
    return hmac.compare_digest(_hash_mfa_code(mfa_token, code), expected_hex)


def _has_bot_token() -> bool:
    tok = str(BOT_TOKEN or "").strip()
    return bool(tok and tok != "SEU_TOKEN_AQUI" and ":" in tok)


def _send_telegram_message(chat_id: Any, text: str) -> Tuple[bool, str]:
    if not _has_bot_token() or not chat_id:
        return False, "Telegram Bot não configurado."
    try:
        payload = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            body = json.loads(resp.read().decode("utf-8", "ignore") or "{}")
            if isinstance(body, dict) and body.get("ok") is False:
                return False, str(body.get("description") or "Falha no Telegram")
        return True, ""
    except Exception as exc:
        return False, str(exc)[:100]


def _notify_telegram_dev(text: str) -> None:
    try:
        if not DEV_ID:
            return
        _send_telegram_message(DEV_ID, text)
    except Exception:
        pass


def _resolve_operator_security_context(sess: Dict[str, Any]) -> Dict[str, Any]:
    bot_configured = _has_bot_token()
    if sess.get("role") == "dev" or sess.get("impersonatingFromDev"):
        dev_user = _get_cfg("dev_username", "admin")
        chat_id = str(DEV_ID or "").strip()
        return {
            "actor_username": dev_user,
            "telegram_bot_configured": bot_configured,
            "chat_id": chat_id,
            "destination_hint": f"Telegram DEV ({_mask_chat_id(chat_id)})" if chat_id else "",
            "verify_password": lambda pw: _verify_dev_login(dev_user, pw),
            "suspended_error": None,
        }

    from core import database as db
    rev_id = int(sess.get("revendaId") or 0)
    rev = db.get_revenda_por_id(rev_id) if rev_id else None
    if not rev or rev.get("status") != "ativo":
        return {
            "actor_username": str(sess.get("username") or ""),
            "telegram_bot_configured": bot_configured,
            "chat_id": "",
            "destination_hint": "",
            "verify_password": lambda _pw: False,
            "suspended_error": "Esta revenda está suspensa. Fale com o suporte DEV.",
        }

    tg_id = int(rev.get("telegram_id") or 0)
    chat_id = str(tg_id) if tg_id > 0 else ""
    tg_user = str(rev.get("telegram_username") or "").strip().lstrip("@")
    hint = f"@{tg_user} ({_mask_chat_id(tg_id)})" if (chat_id and tg_user) else (_mask_chat_id(tg_id) if chat_id else "")
    uname = rev.get("panel_username") or rev["slug"]
    return {
        "actor_username": uname,
        "telegram_bot_configured": bot_configured,
        "chat_id": chat_id,
        "destination_hint": hint,
        "verify_password": lambda pw, h=rev.get("panel_password_hash"): _verify_password(pw, h),
        "suspended_error": None,
    }


def _verify_manual_action_security(handler, sess: Dict[str, Any], action_type: str, b: Dict[str, Any]) -> bool:
    ctx = _resolve_operator_security_context(sess)
    if ctx["suspended_error"]:
        _send_panel_error(handler, ctx["suspended_error"], 403)
        return False

    ip = _client_ip(handler)
    actor = str(ctx["actor_username"] or "").lower()
    rate_keys = [f"action:ip:{ip}", f"action:user:{ip}:{actor}"]
    blocked, retry_sec = _get_rate_limit_status(rate_keys)
    if blocked:
        _send_panel_json(handler, {
            "error": f"Muitas tentativas inválidas. Aguarde {_format_retry_time(retry_sec)} e tente novamente.",
            "retryAfterSeconds": retry_sec,
        }, 429)
        return False

    sec_pw = str(b.get("securityPassword") or "")
    if not sec_pw or not ctx["verify_password"](sec_pw):
        locked, remaining, lock_sec = _record_login_failure(rate_keys)
        from core import database as db
        if locked:
            db.add_log(
                "acao_manual_bloqueada",
                f"Bloqueio após {MAX_LOGIN_FAILURES} senhas inválidas ({action_type})",
                sess.get("revendaId"),
                None,
                ip,
            )
            _send_panel_json(handler, {
                "error": f"Muitas tentativas de senha incorreta. Bloqueado por {_format_retry_time(lock_sec)}.",
                "retryAfterSeconds": lock_sec,
            }, 429)
            return False
        _send_panel_error(handler, f"Senha da conta incorreta. Restam {remaining} tentativa(s).", 401)
        return False

    if ctx["telegram_bot_configured"]:
        if not ctx["chat_id"]:
            _send_panel_error(
                handler,
                "Telegram ID não vinculado a esta conta. Cadastre o Telegram ID para autorizar ações manuais.",
                403,
            )
            return False
        challenge_tok = str(b.get("actionChallengeToken") or "").strip()
        tg_code = re.sub(r"\s+", "", str(b.get("telegramCode") or ""))
        with _SESSION_LOCK:
            _cleanup_auth_maps()
            mfa = _ACTION_MFA_CHALLENGES.get(challenge_tok)
            mfa_copy = dict(mfa) if mfa else None
        if (
            not mfa_copy
            or mfa_copy["expiresAt"] < time.time()
            or mfa_copy["sessionToken"] != sess["token"]
            or mfa_copy["ip"] != ip
            or mfa_copy["actionType"] != action_type
        ):
            _send_panel_error(handler, "Solicite um código de autorização no Telegram antes de confirmar.", 401)
            return False
        if not re.fullmatch(r"\d{6}", tg_code) or not _verify_mfa_code_hash(challenge_tok, tg_code, mfa_copy["codeHash"]):
            with _SESSION_LOCK:
                if challenge_tok in _ACTION_MFA_CHALLENGES:
                    _ACTION_MFA_CHALLENGES[challenge_tok]["attempts"] += 1
                    attempts = _ACTION_MFA_CHALLENGES[challenge_tok]["attempts"]
                else:
                    attempts = 5
            locked, remaining, lock_sec = _record_login_failure(rate_keys)
            if attempts >= 5 or locked:
                with _SESSION_LOCK:
                    _ACTION_MFA_CHALLENGES.pop(challenge_tok, None)
                from core import database as db
                db.add_log(
                    "acao_manual_bloqueada",
                    f"Bloqueio por código Telegram inválido ({action_type})",
                    sess.get("revendaId"),
                    None,
                    ip,
                )
                msg = (
                    f"Muitas tentativas inválidas. Bloqueado por {_format_retry_time(lock_sec)}."
                    if locked else "Muitas tentativas de código incorreto. Solicite um novo código no Telegram."
                )
                _send_panel_error(handler, msg, 429)
                return False
            _send_panel_error(handler, f"Código do Telegram incorreto. Restam {min(5 - attempts, remaining)} tentativa(s).", 401)
            return False

        with _SESSION_LOCK:
            _ACTION_MFA_CHALLENGES.pop(challenge_tok, None)

    _clear_login_failures(rate_keys)
    return True


# =====================================================================
# SERIALIZERS COMPATÍVEIS COM O PAINEL WEB
# =====================================================================
def _mask_key(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 8:
        return "••••"
    return f"{val[:4]}••••{val[-4:]}"


def _serialize_revenda(rev: Dict[str, Any]) -> Dict[str, Any]:
    from core import database as db
    from core import mensalidade_manager

    rev_id = int(rev["id"])
    pay_cfg = db.get_payment_config(rev_id)
    creds = pay_cfg.get("creds") or {}
    raw_secret = creds.get("secret_key") or creds.get("ci") or ""

    mens = mensalidade_manager.get_info(rev_id)
    total_calc = mensalidade_manager.calcular_total_a_pagar(rev_id)
    resumo = db.resumo_para_acerto(rev_id)

    conn = _conn()
    try:
        srow = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status_ativacao = 'ativa' THEN 1 ELSE 0 END) AS ativas,
                SUM(CASE WHEN status_ativacao IN ('pendente', 'processando') THEN 1 ELSE 0 END) AS pendentes,
                SUM(CASE WHEN status_pagamento IN ('paid', 'manual') THEN valor_pago ELSE 0 END) AS faturamento,
                SUM(CASE WHEN status_pagamento IN ('paid', 'manual') THEN custo ELSE 0 END) AS custo,
                SUM(CASE WHEN status_pagamento IN ('paid', 'manual') THEN margem ELSE 0 END) AS margem,
                COALESCE(SUM(reativacoes_count), 0) AS reativacoes
            FROM compras
            WHERE revenda_id = ?
              AND (payment_id IS NULL OR payment_id NOT LIKE 'reac_%')
            """,
            (rev_id,),
        ).fetchone()
    finally:
        conn.close()

    total_pago_mens = float(db.mens_total_pago(rev_id) or 0)
    total_pago_acerto = float(db.total_recebido_revenda(rev_id) or 0)

    return {
        "id": rev_id,
        "slug": rev.get("slug") or "",
        "nome": rev.get("nome") or "",
        "username": rev.get("panel_username") or rev.get("slug") or "",
        "telegramId": int(rev.get("telegram_id") or 0),
        "telegramUsername": rev.get("telegram_username") or "",
        "paymentModule": pay_cfg.get("module") or "mistic",
        "hasPaymentCreds": bool(pay_cfg.get("tem_creds")),
        "paymentKeyMasked": _mask_key(str(raw_secret)),
        "janelaReativacao": int(rev.get("janela_reativacao") or JANELA_REATIVACAO_DIAS_PADRAO),
        "maxReativacoes": int(rev.get("max_reativacoes") or MAX_REATIVACOES_POR_COMPRA),
        "linkSuporte": rev.get("link_suporte") or "",
        "linkGrupo": rev.get("link_grupo") or "",
        "status": rev.get("status") or "ativo",
        "mensalidadeStatus": mens.get("status") or "aguardando_ativacao",
        "mensalidadeValor": float(mens.get("valor") or 20.0),
        "mensalidadeVencimento": mens.get("vencimento"),
        "mensalidadeAtivadaEm": mens.get("ativada_em"),
        "diasRestantes": mens.get("dias_restantes"),
        "vencida": bool(mens.get("vencida")),
        "ultimoAcertoEm": rev.get("ultimo_acerto_em"),
        "totalPagoMensalidade": total_pago_mens,
        "totalPagoAcerto": total_pago_acerto,
        "stats": {
            "total": int((srow["total"] if srow else 0) or 0),
            "ativas": int((srow["ativas"] if srow else 0) or 0),
            "pendentes": int((srow["pendentes"] if srow else 0) or 0),
            "faturamento": float((srow["faturamento"] if srow else 0) or 0),
            "custo": float((srow["custo"] if srow else 0) or 0),
            "margem": float((srow["margem"] if srow else 0) or 0),
            "reativacoes": int((srow["reativacoes"] if srow else 0) or 0),
        },
        "acerto": {
            "ultimoAcertoEm": rev.get("ultimo_acerto_em"),
            "qtdAtivacoes": int((resumo.get("qtd_ativacoes") or 0) if resumo else 0),
            "qtdReativacoes": int((resumo.get("qtd_reativacoes") or 0) if resumo else 0),
            "custoAtivacoes": float((total_calc.get("custo_ativacoes") or 0) if total_calc else 0),
            "valorVendas": float((resumo.get("valor_total") or 0) if resumo else 0),
            "mensalidade": float((total_calc.get("mensalidade") or 0) if total_calc else 0),
            "totalAPagar": float((total_calc.get("total") or 0) if total_calc else 0),
        },
        "criadoEm": rev.get("criado_em") or "",
    }


def _serialize_precos(revenda_id: int) -> List[Dict[str, Any]]:
    from core import price_manager

    raw = price_manager.listar_precos_simples(revenda_id)
    by_id = {p["produto"]: p for p in raw}
    out = []
    for prod_id, info in PRODUTOS.items():
        p = by_id.get(prod_id)
        custo = float(p["custo"] if p else info["custo_padrao"])
        venda = float(p["venda"] if p else info["venda_padrao"])
        out.append({
            "produto": prod_id,
            "nome": info["nome"],
            "servico": info["servico"],
            "variacao": info["variacao"],
            "requerCodigoTv": info["servico"] in ("hbo", "crunchyroll", "primevideo", "clarotv"),
            "custo": custo,
            "venda": venda,
            "margem": round(venda - custo, 2),
            "origem": "custom" if p else "padrao",
        })
    return out


def _serialize_compras(
    revenda_id: Optional[int] = None,
    limit: int = 300,
    include_account: bool = True,
) -> List[Dict[str, Any]]:
    conn = _conn()
    try:
        sql = """
            SELECT
                c.*,
                r.nome AS revenda_nome,
                r.slug AS revenda_slug,
                r.janela_reativacao,
                r.max_reativacoes,
                u.username AS cliente_username
            FROM compras c
            LEFT JOIN revendas r ON r.id = c.revenda_id
            LEFT JOIN usuarios u ON u.id = c.usuario_id
            WHERE (c.payment_id IS NULL OR c.payment_id NOT LIKE 'reac_%')
        """
        params: List[Any] = []
        if revenda_id is not None:
            sql += " AND c.revenda_id = ?"
            params.append(revenda_id)
        sql += " ORDER BY c.criado_em DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            items.append({
                "id": d["id"],
                "compra_uid": d["compra_uid"],
                "revenda_id": d["revenda_id"],
                "revenda_nome": d.get("revenda_nome") or f"Revenda #{d['revenda_id']}",
                "revenda_slug": d.get("revenda_slug") or "",
                "cliente_nome": d.get("cliente_username") or "Cliente",
                "produto": d["produto"],
                "produto_nome": get_nome_produto(d["produto"]),
                "codigo_cliente": d.get("codigo_cliente") or "",
                "valor_pago": float(d.get("valor_pago") or 0),
                "custo": float(d.get("custo") or 0),
                "margem": float(d.get("margem") or 0),
                "payment_id": d.get("payment_id") or "",
                "pix_code": "",
                "status_pagamento": d.get("status_pagamento") or "pending",
                "status_ativacao": d.get("status_ativacao") or "pendente",
                "conta_usada": (d.get("conta_usada") or "") if include_account else "",
                "email_conta": (d.get("email_conta") or "") if include_account else "",
                "pais": d.get("pais") or "",
                "tentativas": int(d.get("tentativas") or 0),
                "reativacoes_count": int(d.get("reativacoes_count") or 0),
                "data_expiracao_re": d.get("data_expiracao_re"),
                "resultado_json": (d.get("resultado_json") or "") if include_account else "",
                "criado_em": d.get("criado_em") or "",
                "pago_em": d.get("pago_em"),
                "ativado_em": d.get("ativado_em"),
                "janela_reativacao": int(d.get("janela_reativacao") or JANELA_REATIVACAO_DIAS_PADRAO),
                "max_reativacoes": int(d.get("max_reativacoes") or MAX_REATIVACOES_POR_COMPRA),
            })
        return items
    finally:
        conn.close()


def _get_cookie_stock_and_entries() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    stock = []
    entries = []
    idx = 1
    seen_files = set()

    for pool in COOKIE_POOL_MAP:
        json_path = DATA_DIR / pool["jsonFile"]
        items: List[Dict[str, Any]] = []
        if json_path.exists():
            try:
                loaded = json.loads(json_path.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(loaded, dict):
                    items = loaded.get("cookies") or []
                elif isinstance(loaded, list):
                    items = loaded
            except Exception:
                items = []

        valid_count = len(items)
        stock.append({
            "produtoId": pool["produtoId"],
            "poolName": pool["poolName"],
            "jsonFile": pool["jsonFile"],
            "servico": pool["servico"],
            "variacao": pool["variacao"],
            "validos": valid_count,
            "invalidos": 0,
            "total": valid_count,
        })

        for item in items[:60]:
            if not isinstance(item, dict):
                continue
            fname = Path(str(item.get("file") or item.get("name") or "")).name or str(item.get("name") or f"cookie_{idx}")
            seen_files.add(fname)
            entries.append({
                "id": idx,
                "servico": pool["servico"],
                "variacao": pool["variacao"],
                "arquivo_nome": fname,
                "conta_identificador": str(item.get("name") or Path(fname).stem),
                "email": str(item.get("email") or ""),
                "pais": str(item.get("country") or "BR"),
                "plano": str(item.get("plan") or pool["poolName"]),
                "raw_preview": str(item.get("file") or pool["jsonFile"]),
                "status": "valido",
                "usos_count": int(item.get("uses") or 0),
                "criado_em": str(item.get("added_at") or item.get("checked_at") or _now_iso()),
                "ultimo_scan_em": item.get("checked_at"),
            })
            idx += 1

    # Também inclui arquivos inválidos/pendentes presentes nas pastas físicas
    dir_map = [
        ("netflix", COOKIES_DIR, "valido"),
        ("hbo", COOKIES_HBO_DIR, "valido"),
        ("crunchyroll", COOKIES_CR_DIR, "valido"),
        ("primevideo", COOKIES_PRIME_DIR, "valido"),
        ("clarotv", COOKIES_TV_DIR, "valido"),
        ("unknown", COOKIES_INVALID_DIR, "invalido"),
    ]
    for servico, pasta, default_status in dir_map:
        if not pasta.exists():
            continue
        for f in sorted(pasta.iterdir()):
            if not f.is_file() or f.name in seen_files:
                continue
            entries.append({
                "id": idx,
                "servico": servico,
                "variacao": "unico",
                "arquivo_nome": f.name,
                "conta_identificador": f.stem,
                "email": "",
                "pais": "BR",
                "plano": servico.upper(),
                "raw_preview": f.name,
                "status": default_status,
                "usos_count": 0,
                "criado_em": datetime.fromtimestamp(f.stat().st_mtime).isoformat(),
                "ultimo_scan_em": None,
            })
            idx += 1

    return stock, entries


def _build_dev_stats(stock: List[Dict[str, Any]]) -> Dict[str, Any]:
    from core import database as db

    g = db.stats_globais()
    mens = db.mens_stats_globais()
    pag = db.stats_pagamentos()
    por_mod = pag.get("por_modulo") or {}

    conn = _conn()
    try:
        hoje_iso = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        ativas_row = conn.execute(
            """
            SELECT
                SUM(CASE WHEN status_ativacao = 'ativa' THEN 1 ELSE 0 END) AS ativas,
                SUM(CASE WHEN status_ativacao IN ('pendente', 'processando') THEN 1 ELSE 0 END) AS pendentes
            FROM compras
            WHERE (payment_id IS NULL OR payment_id NOT LIKE 'reac_%')
            """
        ).fetchone()
        hoje_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status_ativacao = 'ativa' THEN 1 ELSE 0 END) AS ativas,
                SUM(CASE WHEN status_pagamento IN ('paid', 'manual') THEN valor_pago ELSE 0 END) AS faturamento
            FROM compras
            WHERE criado_em >= ?
              AND (payment_id IS NULL OR payment_id NOT LIKE 'reac_%')
            """,
            (hoje_iso,),
        ).fetchone()
        total_mens_recebido = conn.execute(
            "SELECT COALESCE(SUM(valor), 0) AS t FROM pagamentos_mensalidade"
        ).fetchone()["t"]
        srv_rows = conn.execute(
            """
            SELECT produto, COUNT(*) AS total,
                   SUM(CASE WHEN status_pagamento IN ('paid', 'manual') THEN valor_pago ELSE 0 END) AS faturamento
            FROM compras
            WHERE (payment_id IS NULL OR payment_id NOT LIKE 'reac_%')
            GROUP BY produto
            """
        ).fetchall()
    finally:
        conn.close()

    by_service: Dict[str, Dict[str, Any]] = {}
    for row in srv_rows:
        prod = PRODUTOS.get(row["produto"], {})
        srv = prod.get("servico", "outros")
        cur = by_service.setdefault(srv, {"servico": srv, "total": 0, "faturamento": 0.0})
        cur["total"] += int(row["total"] or 0)
        cur["faturamento"] += float(row["faturamento"] or 0)

    cookies_validos = sum(s["validos"] for s in stock)
    cookies_total = sum(s["total"] for s in stock)

    return {
        "totalRevendas": int(g.get("total_revendas") or 0),
        "revendasAtivas": int(g.get("revendas_ativas") or 0),
        "totalUsuarios": int(g.get("total_usuarios") or 0),
        "totalCompras": int(g.get("total_compras") or 0),
        "comprasAtivas": int((ativas_row["ativas"] if ativas_row else 0) or 0),
        "comprasPendentes": int((ativas_row["pendentes"] if ativas_row else 0) or 0),
        "pendentesAntigas": int(db.contar_compras_pendentes(2) or 0),
        "faturamentoTotal": float(g.get("faturamento_total") or 0),
        "custoTotal": float(g.get("custo_total") or 0),
        "margemTotal": float(g.get("margem_total") or 0),
        "mensalidades": {
            "aguardando": int(mens.get("aguardando_ativacao") or mens.get("aguardando") or 0),
            "emDia": int(mens.get("em_dia") or 0),
            "vencidas": int(mens.get("vencida") or mens.get("vencidas") or 0),
            "totalRecebido": float(total_mens_recebido or 0),
        },
        "paymentModules": {
            "mistic": int(por_mod.get("mistic") or 0),
            "stripe": int(por_mod.get("stripe") or 0),
        },
        "hoje": {
            "total": int((hoje_row["total"] if hoje_row else 0) or 0),
            "ativas": int((hoje_row["ativas"] if hoje_row else 0) or 0),
            "faturamento": float((hoje_row["faturamento"] if hoje_row else 0) or 0),
        },
        "cookiesValidos": cookies_validos,
        "cookiesTotal": cookies_total,
        "serviceBreakdown": list(by_service.values()),
    }


def _list_notifications(only_active: bool = False) -> List[Dict[str, Any]]:
    init_panel_tables()
    conn = _conn()
    try:
        sql = "SELECT * FROM panel_notifications"
        if only_active:
            sql += " WHERE status = 'active'"
        sql += " ORDER BY id DESC"
        return [dict(r) for r in conn.execute(sql).fetchall()]
    finally:
        conn.close()


def _list_tickets(revenda_id: Optional[int] = None) -> List[Dict[str, Any]]:
    init_panel_tables()
    conn = _conn()
    try:
        sql = """
            SELECT t.*, r.nome AS revenda_nome, r.slug AS revenda_slug
            FROM panel_tickets t
            JOIN revendas r ON r.id = t.revenda_id
        """
        params: List[Any] = []
        if revenda_id is not None:
            sql += " WHERE t.revenda_id = ?"
            params.append(revenda_id)
        sql += " ORDER BY t.id DESC LIMIT 100"
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def _get_all_settings() -> Dict[str, Any]:
    return {
        "botPaymentModule": "stripe" if _get_cfg("bot_payment_module", "mistic") == "stripe" else "mistic",
        "defaultPaymentModule": "stripe" if _get_cfg("default_payment_module", "mistic") == "stripe" else "mistic",
        "janelaReativacaoPadrao": int(_get_cfg("janela_reativacao_padrao", str(JANELA_REATIVACAO_DIAS_PADRAO)) or 10),
        "maxReativacoesPadrao": int(_get_cfg("max_reativacoes_padrao", str(MAX_REATIVACOES_POR_COMPRA)) or 5),
        "mensalidadeValorPadrao": float(_get_cfg("mensalidade_valor_padrao", "20") or 20),
        "storefrontBaseUrl": _get_cfg("storefront_base_url", ""),
    }


def _catalog_list() -> List[Dict[str, Any]]:
    return [
        {
            "id": pid,
            "nome": p["nome"],
            "servico": p["servico"],
            "variacao": p["variacao"],
            "custo_padrao": p["custo_padrao"],
            "venda_padrao": p["venda_padrao"],
            "requer_codigo_tv": p["servico"] in ("hbo", "crunchyroll", "primevideo", "clarotv"),
        }
        for pid, p in PRODUTOS.items()
    ]


# =====================================================================
# MULTIPART UPLOAD PARSER (compatível com Python 3.8 a 3.14+)
# =====================================================================
def _parse_multipart_files(handler) -> List[Tuple[str, bytes]]:
    content_type = handler.headers.get("Content-Type", "")
    if "multipart/form-data" not in content_type or "boundary=" not in content_type:
        return []
    m = re.search(r'boundary=([^;\s]+)', content_type)
    if not m:
        return []
    boundary = m.group(1).strip('"').encode("latin-1")
    length = int(handler.headers.get("Content-Length", 0) or 0)
    if length <= 0 or length > 55 * 1024 * 1024:
        return []
    body = handler.rfile.read(length)
    parts = body.split(b"--" + boundary)
    files: List[Tuple[str, bytes]] = []
    for part in parts[1:]:
        if part.startswith(b"--"):
            break
        if b"\r\n\r\n" not in part:
            continue
        header_raw, data = part.split(b"\r\n\r\n", 1)
        if data.endswith(b"\r\n"):
            data = data[:-2]
        header_str = header_raw.decode("utf-8", "ignore")
        fn_match = re.search(r'filename="([^"]+)"', header_str)
        if fn_match:
            safe_name = Path(fn_match.group(1)).name
            if safe_name:
                files.append((safe_name, data))
    return files


# =====================================================================
# ROTEADOR PRINCIPAL DO PAINEL (GET / POST / PUT / DELETE + ESTÁTICOS)
# =====================================================================
def handle_panel_request(handler, method: str, path: str, query: Dict[str, List[str]]) -> bool:
    """
    Processa todas as rotas do Painel Web + estáticos do frontend.
    Retorna True se tratou a requisição, False para deixar `api/server.py`
    processar as rotas originais do RevendaBot.
    """
    init_panel_tables()

    # Garante compatibilidade com /api/health do painel
    if method == "GET" and path == "/api/health":
        _send_panel_json(handler, {"ok": True, "success": True, "status": "ok", "service": "revendabot-panel", "version": "1.0.0"})
        return True

    # ---------------- AUTH ----------------
    if method == "GET" and path == "/api/auth/setup-status":
        _send_panel_json(handler, {
            "needsSetup": _needs_admin_setup(),
            "devUsername": _get_cfg("dev_username", "admin"),
        })
        return True

    if method == "POST" and path == "/api/auth/claim-admin":
        if not _needs_admin_setup():
            _send_panel_error(handler, "Administrador DEV já configurado.", 400)
            return True
        b = _read_json_body(handler)
        username = str(b.get("username") or "").strip()
        password = str(b.get("password") or "")
        if len(username) < 3:
            _send_panel_error(handler, "Usuário deve ter no mínimo 3 caracteres.")
            return True
        if len(password) < 6:
            _send_panel_error(handler, "A senha DEV deve ter no mínimo 6 caracteres.")
            return True
        _set_cfg("dev_username", username)
        _set_cfg("dev_password_hash", _hash_password(password))
        token = _create_session({"role": "dev", "username": username})
        _send_panel_json(handler, {"token": token, "role": "dev", "username": username})
        return True

    if method == "GET" and path == "/api/auth/captcha":
        a = secrets.randbelow(13) + 2
        b = secrets.randbelow(13) + 2
        cid = secrets.token_hex(12)
        now = time.time()
        with _SESSION_LOCK:
            _CAPTCHAS[cid] = {"answer": a + b, "expiresAt": now + 300}
            expired = [k for k, v in _CAPTCHAS.items() if v["expiresAt"] < now]
            for k in expired:
                del _CAPTCHAS[k]
        _send_panel_json(handler, {"challengeId": cid, "question": f"{a} + {b} = ?"})
        return True

    if method == "POST" and path == "/api/auth/login":
        ip = _client_ip(handler)
        b = _read_json_body(handler)
        clean_user = str(b.get("username") or "").strip()
        clean_pass = str(b.get("password") or "")
        ip_key = f"login:ip:{ip}"
        user_key = f"login:user:{ip}:{clean_user.lower()}" if clean_user else ""
        rate_keys = [ip_key, user_key] if user_key else [ip_key]

        blocked, retry_sec = _get_rate_limit_status(rate_keys)
        if blocked:
            _send_panel_json(handler, {
                "error": f"Muitas tentativas de login. Aguarde {_format_retry_time(retry_sec)} e tente novamente.",
                "retryAfterSeconds": retry_sec,
            }, 429)
            return True

        cid = str(b.get("captchaId") or "")
        ans = b.get("captchaAnswer")
        with _SESSION_LOCK:
            chal = _CAPTCHAS.get(cid)
            if chal:
                del _CAPTCHAS[cid]
        try:
            ans_num = int(ans)
        except Exception:
            ans_num = -999
        if not chal or chal["expiresAt"] < time.time() or ans_num != chal["answer"]:
            _send_panel_error(handler, "Verificação de segurança incorreta ou expirada.")
            return True

        if not clean_user or not clean_pass:
            _send_panel_error(handler, "Informe usuário e senha.")
            return True

        bot_configured = _has_bot_token()

        if _verify_dev_login(clean_user, clean_pass):
            dev_user = _get_cfg("dev_username", "admin")
            if bot_configured and DEV_ID:
                mfa_token = secrets.token_hex(24)
                hint = f"Telegram DEV ({_mask_chat_id(DEV_ID)})"
                with _SESSION_LOCK:
                    _MFA_CHALLENGES[mfa_token] = {
                        "role": "dev",
                        "username": dev_user,
                        "revendaId": None,
                        "chatId": DEV_ID,
                        "destinationHint": hint,
                        "ip": ip,
                        "codeHash": None,
                        "codeExpiresAt": 0.0,
                        "lastSentAt": 0.0,
                        "attempts": 0,
                        "expiresAt": time.time() + 600,
                    }
                _send_panel_json(handler, {
                    "requires2FA": True,
                    "mfaToken": mfa_token,
                    "destinationHint": hint,
                    "resendCooldownSeconds": 0,
                })
                return True

            _clear_login_failures(rate_keys)
            token = _create_session({"role": "dev", "username": dev_user})
            from core import database as db
            db.add_log("login_dev", "Acesso ao Painel DEV", None, None, ip)
            _send_panel_json(handler, {"token": token, "role": "dev", "username": dev_user})
            return True

        conn = _conn()
        try:
            row = conn.execute(
                "SELECT * FROM revendas WHERE lower(COALESCE(panel_username, slug)) = lower(?) OR lower(slug) = lower(?)",
                (clean_user, clean_user),
            ).fetchone()
            rev = dict(row) if row else None
        finally:
            conn.close()

        if rev and _verify_password(clean_pass, rev.get("panel_password_hash")):
            if rev.get("status") != "ativo":
                _send_panel_error(handler, "Esta revenda está suspensa. Fale com o suporte DEV.", 403)
                return True
            tg_id = int(rev.get("telegram_id") or 0)
            if bot_configured and tg_id > 0:
                mfa_token = secrets.token_hex(24)
                tg_user = str(rev.get("telegram_username") or "").strip().lstrip("@")
                hint = f"@{tg_user} ({_mask_chat_id(tg_id)})" if tg_user else _mask_chat_id(tg_id)
                with _SESSION_LOCK:
                    _MFA_CHALLENGES[mfa_token] = {
                        "role": "reseller",
                        "username": rev.get("panel_username") or rev["slug"],
                        "revendaId": rev["id"],
                        "chatId": tg_id,
                        "destinationHint": hint,
                        "ip": ip,
                        "codeHash": None,
                        "codeExpiresAt": 0.0,
                        "lastSentAt": 0.0,
                        "attempts": 0,
                        "expiresAt": time.time() + 600,
                    }
                _send_panel_json(handler, {
                    "requires2FA": True,
                    "mfaToken": mfa_token,
                    "destinationHint": hint,
                    "resendCooldownSeconds": 0,
                })
                return True

            _clear_login_failures(rate_keys)
            token = _create_session({
                "role": "reseller",
                "username": rev.get("panel_username") or rev["slug"],
                "revendaId": rev["id"],
            })
            from core import database as db
            db.add_log("login_revenda", f"Login web revenda {rev['slug']}", rev["id"], None, ip)
            _send_panel_json(handler, {
                "token": token,
                "role": "reseller",
                "username": rev.get("panel_username") or rev["slug"],
                "revendaId": rev["id"],
            })
            return True

        locked, remaining, lock_sec = _record_login_failure(rate_keys)
        if locked:
            from core import database as db
            db.add_log("login_bloqueado", f"Bloqueio temporário após {MAX_LOGIN_FAILURES} falhas ({clean_user})", None, None, ip)
            _send_panel_json(handler, {
                "error": f"Muitas tentativas inválidas. Acesso bloqueado temporariamente por {_format_retry_time(lock_sec)}.",
                "retryAfterSeconds": lock_sec,
            }, 429)
            return True
        _send_panel_error(
            handler,
            f"Usuário ou senha inválidos. Restam {remaining} tentativa(s) antes do bloqueio temporário.",
            401,
        )
        return True

    if method == "POST" and path == "/api/auth/2fa/send":
        ip = _client_ip(handler)
        b = _read_json_body(handler)
        mfa_token = str(b.get("mfaToken") or "").strip()
        with _SESSION_LOCK:
            _cleanup_auth_maps()
            mfa = _MFA_CHALLENGES.get(mfa_token)
            if mfa:
                mfa = dict(mfa)
        if not mfa or mfa["expiresAt"] < time.time() or mfa["ip"] != ip:
            _send_panel_error(handler, "Sessão de verificação expirada. Faça login novamente.", 401)
            return True

        rate_keys = [f"login:ip:{ip}", f"login:user:{ip}:{mfa['username'].lower()}"]
        blocked, retry_sec = _get_rate_limit_status(rate_keys)
        if blocked:
            _send_panel_json(handler, {
                "error": f"Muitas tentativas. Aguarde {_format_retry_time(retry_sec)} e tente novamente.",
                "retryAfterSeconds": retry_sec,
            }, 429)
            return True

        now = time.time()
        if mfa["lastSentAt"] > 0 and (now - mfa["lastSentAt"]) < MFA_RESEND_COOLDOWN_SEC:
            wait_sec = int(MFA_RESEND_COOLDOWN_SEC - (now - mfa["lastSentAt"]) + 0.999)
            _send_panel_json(handler, {
                "error": f"Aguarde {wait_sec}s para solicitar um novo código no Telegram.",
                "retryAfterSeconds": wait_sec,
            }, 429)
            return True

        code = str(secrets.randbelow(900000) + 100000)
        ok_tg, err_tg = _send_telegram_message(
            mfa["chatId"],
            f"🔐 Verificação em 2 Etapas — RevendaBot\n\nCódigo de acesso: {code}\nVálido por 5 minutos.\nUsuário: {mfa['username']}\nIP: {ip}",
        )
        if not ok_tg:
            _send_panel_error(handler, f"Não foi possível enviar o código no Telegram ({err_tg}). Verifique se você iniciou o bot (/start).", 502)
            return True

        with _SESSION_LOCK:
            if mfa_token in _MFA_CHALLENGES:
                _MFA_CHALLENGES[mfa_token]["codeHash"] = _hash_mfa_code(mfa_token, code)
                _MFA_CHALLENGES[mfa_token]["codeExpiresAt"] = now + 300
                _MFA_CHALLENGES[mfa_token]["lastSentAt"] = now
        _send_panel_json(handler, {"ok": True, "sent": True, "cooldownSeconds": MFA_RESEND_COOLDOWN_SEC, "expiresInSeconds": 300})
        return True

    if method == "POST" and path == "/api/auth/2fa/verify":
        ip = _client_ip(handler)
        b = _read_json_body(handler)
        mfa_token = str(b.get("mfaToken") or "").strip()
        code = re.sub(r"\s+", "", str(b.get("code") or ""))
        with _SESSION_LOCK:
            _cleanup_auth_maps()
            mfa = _MFA_CHALLENGES.get(mfa_token)
            if mfa:
                mfa = dict(mfa)
        if not mfa or mfa["expiresAt"] < time.time() or mfa["ip"] != ip:
            _send_panel_error(handler, "Sessão de verificação expirada. Faça login novamente.", 401)
            return True

        rate_keys = [f"login:ip:{ip}", f"login:user:{ip}:{mfa['username'].lower()}"]
        blocked, retry_sec = _get_rate_limit_status(rate_keys)
        if blocked:
            _send_panel_json(handler, {
                "error": f"Muitas tentativas inválidas. Aguarde {_format_retry_time(retry_sec)}.",
                "retryAfterSeconds": retry_sec,
            }, 429)
            return True

        if not mfa.get("codeHash") or mfa.get("codeExpiresAt", 0) < time.time():
            _send_panel_error(handler, "Solicite o código no Telegram ou gere um novo código.", 400)
            return True

        if not re.fullmatch(r"\d{6}", code) or not _verify_mfa_code_hash(mfa_token, code, mfa["codeHash"]):
            with _SESSION_LOCK:
                if mfa_token in _MFA_CHALLENGES:
                    _MFA_CHALLENGES[mfa_token]["attempts"] += 1
                    attempts = _MFA_CHALLENGES[mfa_token]["attempts"]
                else:
                    attempts = 5
            locked, remaining, lock_sec = _record_login_failure(rate_keys)
            if attempts >= 5 or locked:
                with _SESSION_LOCK:
                    _MFA_CHALLENGES.pop(mfa_token, None)
                msg = (
                    f"Muitas tentativas inválidas. Acesso bloqueado por {_format_retry_time(lock_sec)}."
                    if locked else "Muitas tentativas de código incorreto. Faça login novamente."
                )
                _send_panel_error(handler, msg, 429)
                return True
            _send_panel_error(handler, f"Código incorreto. Restam {min(5 - attempts, remaining)} tentativa(s).", 401)
            return True

        with _SESSION_LOCK:
            _MFA_CHALLENGES.pop(mfa_token, None)
        _clear_login_failures(rate_keys)

        from core import database as db
        if mfa["role"] == "dev":
            token = _create_session({"role": "dev", "username": mfa["username"]})
            db.add_log("login_dev", "Acesso ao Painel DEV (2FA Telegram)", None, None, ip)
            _send_panel_json(handler, {"token": token, "role": "dev", "username": mfa["username"]})
            return True

        rev = db.get_revenda_por_id(int(mfa["revendaId"])) if mfa.get("revendaId") else None
        if not rev or rev.get("status") != "ativo":
            _send_panel_error(handler, "Esta revenda está suspensa. Fale com o suporte DEV.", 403)
            return True
        uname = rev.get("panel_username") or rev["slug"]
        token = _create_session({"role": "reseller", "username": uname, "revendaId": rev["id"]})
        db.add_log("login_revenda", f"Login web revenda {rev['slug']} (2FA Telegram)", rev["id"], None, ip)
        _send_panel_json(handler, {"token": token, "role": "reseller", "username": uname, "revendaId": rev["id"]})
        return True

    if method == "POST" and path == "/api/auth/logout":
        sess = _get_session(handler)
        if not sess:
            _send_panel_error(handler, "Sessão não autenticada.", 401)
            return True
        with _SESSION_LOCK:
            _SESSIONS.pop(sess["token"], None)
        _send_panel_json(handler, {"ok": True})
        return True

    if method == "POST" and path == "/api/auth/profile":
        sess = _get_session(handler)
        if not sess:
            _send_panel_error(handler, "Sessão não autenticada.", 401)
            return True
        b = _read_json_body(handler)
        if sess["role"] == "dev":
            new_user = str(b.get("username") or sess["username"]).strip()
            new_pw = str(b.get("password") or "")
            if len(new_user) < 3:
                _send_panel_error(handler, "Usuário DEV deve ter no mínimo 3 caracteres.")
                return True
            _set_cfg("dev_username", new_user)
            if new_pw:
                if len(new_pw) < 6:
                    _send_panel_error(handler, "A senha DEV deve ter no mínimo 6 caracteres.")
                    return True
                _set_cfg("dev_password_hash", _hash_password(new_pw))
            with _SESSION_LOCK:
                if sess["token"] in _SESSIONS:
                    _SESSIONS[sess["token"]]["username"] = new_user
        else:
            new_pw = str(b.get("password") or "")
            if new_pw:
                if len(new_pw) < 4:
                    _send_panel_error(handler, "A senha deve ter no mínimo 4 caracteres.")
                    return True
                conn = _conn()
                try:
                    conn.execute(
                        "UPDATE revendas SET panel_password_hash = ?, atualizado_em = ? WHERE id = ?",
                        (_hash_password(new_pw), _now_iso(), sess["revendaId"]),
                    )
                    conn.commit()
                finally:
                    conn.close()
        _send_panel_json(handler, {"ok": True})
        return True

    if method == "POST" and path == "/api/auth/impersonate":
        sess = _get_session(handler)
        if not sess or sess["role"] != "dev":
            _send_panel_error(handler, "Acesso restrito ao painel DEV.", 403 if sess else 401)
            return True
        b = _read_json_body(handler)
        rev_id = int(b.get("revendaId") or 0)
        from core import database as db
        rev = db.get_revenda_por_id(rev_id)
        if not rev:
            _send_panel_error(handler, "Revenda não encontrada.", 404)
            return True
        token = _create_session({
            "role": "reseller",
            "username": rev.get("panel_username") or rev["slug"],
            "revendaId": rev["id"],
            "impersonatingFromDev": True,
        })
        db.add_log("dev_impersonate", f"DEV acessou painel de {rev['slug']}", rev["id"], None, _client_ip(handler))
        _send_panel_json(handler, {"token": token})
        return True

    if method == "POST" and path == "/api/auth/stop-impersonate":
        sess = _get_session(handler)
        if not sess:
            _send_panel_error(handler, "Sessão não autenticada.", 401)
            return True
        if not sess.get("impersonatingFromDev"):
            _send_panel_error(handler, "Sessão atual não é uma simulação DEV.", 403)
            return True
        with _SESSION_LOCK:
            _SESSIONS.pop(sess["token"], None)
        dev_user = _get_cfg("dev_username", "admin")
        token = _create_session({"role": "dev", "username": dev_user})
        _send_panel_json(handler, {"token": token})
        return True

    if method == "POST" and path == "/api/auth/action-2fa/send":
        sess = _get_session(handler)
        if not sess:
            _send_panel_error(handler, "Sessão não autenticada.", 401)
            return True
        ctx = _resolve_operator_security_context(sess)
        if ctx["suspended_error"]:
            _send_panel_error(handler, ctx["suspended_error"], 403)
            return True

        ip = _client_ip(handler)
        b = _read_json_body(handler)
        action_type = "manual_reactivation" if b.get("actionType") == "manual_reactivation" else "manual_sale"
        target_label = str(b.get("targetLabel") or "").strip()[:80]

        rate_keys = [f"action:ip:{ip}", f"action:user:{ip}:{str(ctx['actor_username']).lower()}"]
        blocked, retry_sec = _get_rate_limit_status(rate_keys)
        if blocked:
            _send_panel_json(handler, {
                "error": f"Muitas tentativas inválidas. Aguarde {_format_retry_time(retry_sec)}.",
                "retryAfterSeconds": retry_sec,
            }, 429)
            return True

        if not ctx["telegram_bot_configured"]:
            _send_panel_json(handler, {
                "ok": True,
                "telegramRequired": False,
                "destinationHint": "",
                "cooldownSeconds": 0,
                "message": "Bot Telegram não configurado neste servidor. Informe senha e captcha para confirmar.",
            })
            return True

        if not ctx["chat_id"]:
            _send_panel_error(
                handler,
                "Telegram ID não vinculado a esta conta. Cadastre o Telegram ID para receber o código.",
                403,
            )
            return True

        now = time.time()
        with _SESSION_LOCK:
            _cleanup_auth_maps()
            for k, existing in list(_ACTION_MFA_CHALLENGES.items()):
                if existing["sessionToken"] == sess["token"] and (now - existing["lastSentAt"]) < MFA_RESEND_COOLDOWN_SEC:
                    wait_sec = int(MFA_RESEND_COOLDOWN_SEC - (now - existing["lastSentAt"]) + 0.999)
                    _send_panel_json(handler, {
                        "error": f"Aguarde {wait_sec}s para solicitar um novo código no Telegram.",
                        "retryAfterSeconds": wait_sec,
                    }, 429)
                    return True
                if existing["sessionToken"] == sess["token"] and existing["actionType"] == action_type:
                    _ACTION_MFA_CHALLENGES.pop(k, None)

        challenge_tok = secrets.token_hex(24)
        code = str(secrets.randbelow(900000) + 100000)
        action_label = "Reativação Manual" if action_type == "manual_reactivation" else "Nova Venda Manual"
        detail_line = f"\nItem: {target_label}" if target_label else ""
        ok_tg, err_tg = _send_telegram_message(
            ctx["chat_id"],
            f"🔐 Autorização de Produto Manual — RevendaBot\n\nAção: {action_label}{detail_line}\nCódigo de confirmação: {code}\nVálido por 5 minutos.\nUsuário: {ctx['actor_username']}\nIP: {ip}",
        )
        if not ok_tg:
            _send_panel_error(handler, f"Falha ao enviar código no Telegram ({err_tg}). Verifique se você iniciou o bot (/start).", 502)
            return True

        with _SESSION_LOCK:
            _ACTION_MFA_CHALLENGES[challenge_tok] = {
                "sessionToken": sess["token"],
                "actionType": action_type,
                "username": ctx["actor_username"],
                "chatId": ctx["chat_id"],
                "ip": ip,
                "codeHash": _hash_mfa_code(challenge_tok, code),
                "expiresAt": now + 300,
                "lastSentAt": now,
                "attempts": 0,
            }

        _send_panel_json(handler, {
            "ok": True,
            "telegramRequired": True,
            "challengeToken": challenge_tok,
            "destinationHint": ctx["destination_hint"],
            "cooldownSeconds": MFA_RESEND_COOLDOWN_SEC,
            "expiresInSeconds": 300,
        })
        return True

    # ---------------- PANEL SNAPSHOT ----------------
    if method == "GET" and path == "/api/panel/data":
        sess = _get_session(handler)
        if not sess:
            _send_panel_error(handler, "Sessão não autenticada.", 401)
            return True
        from core import database as db

        telegram_ok = bool(BOT_TOKEN and BOT_TOKEN != "SEU_TOKEN_AQUI" and DEV_ID)
        settings = _get_all_settings()
        catalog = _catalog_list()
        sec_ctx = _resolve_operator_security_context(sess)
        action_security = {
            "telegramBotConfigured": bool(sec_ctx["telegram_bot_configured"]),
            "hasTelegramDestination": bool(sec_ctx["chat_id"]),
            "destinationHint": sec_ctx["destination_hint"],
        }

        if sess["role"] == "dev":
            revendas_raw = db.listar_revendas()
            revendas = [_serialize_revenda(r) for r in revendas_raw]
            stock, cookies = _get_cookie_stock_and_entries()
            _send_panel_json(handler, {
                "role": "dev",
                "isImpersonating": False,
                "currentUser": {"username": sess["username"], "role": "dev"},
                "devStats": _build_dev_stats(stock),
                "revendas": revendas,
                "compras": _serialize_compras(None, 300),
                "cookieStock": stock,
                "cookies": cookies,
                "notifications": _list_notifications(False),
                "tickets": _list_tickets(None),
                "catalog": catalog,
                "settings": settings,
                "telegramConfigured": telegram_ok,
                "actionSecurity": action_security,
            })
            return True

        rev_id = int(sess.get("revendaId") or 0)
        rev_raw = db.get_revenda_por_id(rev_id)
        if not rev_raw:
            _send_panel_error(handler, "Revenda não encontrada.", 404)
            return True

        simp = db.stats_revenda_simples(rev_id)
        top_enriched = [
            {
                "produto": t["produto"],
                "nome": get_nome_produto(t["produto"]),
                "total": int(t.get("total") or 0),
                "faturamento": 0.0,
            }
            for t in (simp.get("top_produtos") or [])
        ]
        grafico_enriched = [
            {"dia": g["dia"], "qtd": int(g.get("qtd") or 0), "faturamento": 0.0}
            for g in (simp.get("grafico") or [])
        ]

        _send_panel_json(handler, {
            "role": "reseller",
            "isImpersonating": bool(sess.get("impersonatingFromDev")),
            "currentUser": {
                "username": sess["username"],
                "role": "reseller",
                "revendaId": rev_id,
            },
            "revenda": _serialize_revenda(rev_raw),
            "periodoStats": {
                "hoje": {
                    "total": int((simp.get("hoje") or {}).get("total") or 0),
                    "ativas": int((simp.get("hoje") or {}).get("ativas") or 0),
                    "faturamento": float((simp.get("hoje") or {}).get("faturamento") or 0),
                },
                "semana": {
                    "total": int((simp.get("semana") or {}).get("total") or 0),
                    "ativas": int((simp.get("semana") or {}).get("ativas") or 0),
                    "faturamento": float((simp.get("semana") or {}).get("faturamento") or 0),
                },
                "mes": {
                    "total": int((simp.get("mes") or {}).get("total") or 0),
                    "ativas": int((simp.get("mes") or {}).get("ativas") or 0),
                    "faturamento": float((simp.get("mes") or {}).get("faturamento") or 0),
                },
                "total": {
                    "total": int((simp.get("total") or {}).get("total") or 0),
                    "ativas": int((simp.get("total") or {}).get("ativas") or 0),
                    "faturamento": float((simp.get("total") or {}).get("faturamento") or 0),
                },
                "grafico": grafico_enriched,
                "topProdutos": top_enriched,
            },
            "precos": _serialize_precos(rev_id),
            "compras": _serialize_compras(rev_id, 300, include_account=False),
            "acertos": db.listar_acertos(rev_id, 50),
            "pagamentosMensalidade": db.mens_listar_pagamentos(rev_id, 50),
            "notifications": _list_notifications(True),
            "tickets": _list_tickets(rev_id),
            "catalog": catalog,
            "settings": settings,
            "telegramConfigured": telegram_ok,
            "actionSecurity": action_security,
        })
        return True

    # ---------------- DEV ROUTES ----------------
    if path.startswith("/api/dev/"):
        sess = _get_session(handler)
        if not sess:
            _send_panel_error(handler, "Sessão não autenticada.", 401)
            return True
        if sess["role"] != "dev":
            _send_panel_error(handler, "Acesso restrito ao painel DEV.", 403)
            return True

        from core import database as db
        from core import mensalidade_manager, payment_manager, price_manager

        if method == "POST" and path == "/api/dev/revendas":
            b = _read_json_body(handler)
            slug = re.sub(r"[^a-z0-9_-]", "", str(b.get("slug") or "").lower().strip())
            nome = str(b.get("nome") or "").strip()
            username = str(b.get("username") or slug).strip()
            password = str(b.get("password") or "")
            if not slug or not nome or len(password) < 4:
                _send_panel_error(handler, "Informe slug válido, nome e senha (mín. 4 caracteres).")
                return True
            if db.get_revenda_por_slug(slug):
                _send_panel_error(handler, f"O slug '{slug}' já está em uso.")
                return True
            tg_id = int(b.get("telegramId") or 0)
            if tg_id <= 0:
                conn = _conn()
                try:
                    min_id = conn.execute("SELECT MIN(telegram_id) AS m FROM revendas").fetchone()["m"]
                    tg_id = min(int(min_id or 0), 0) - 1
                finally:
                    conn.close()
            creds = b.get("paymentCreds") if isinstance(b.get("paymentCreds"), dict) else {}
            mod = "stripe" if b.get("paymentModule") == "stripe" else "mistic"
            rev_id = db.criar_revenda(
                slug=slug,
                nome=nome,
                telegram_id=tg_id,
                telegram_username=str(b.get("telegramUsername") or ""),
                mistic_ci=creds.get("ci") if mod == "mistic" else None,
                mistic_cs=creds.get("cs") if mod == "mistic" else None,
                janela_reativacao=int(b.get("janelaReativacao") or 10),
                max_reativacoes=int(b.get("maxReativacoes") or 3),
                link_suporte=str(b.get("linkSuporte") or ""),
                link_grupo=str(b.get("linkGrupo") or ""),
            )
            if not rev_id:
                _send_panel_error(handler, "Não foi possível criar a revenda (slug ou Telegram ID duplicado).")
                return True
            db.set_payment_module(rev_id, mod)
            if creds:
                db.set_payment_creds(rev_id, creds)
            mensalidade_manager.set_valor(rev_id, float(b.get("mensalidadeValor") or 20))
            price_manager.aplicar_precos_padrao(rev_id)
            conn = _conn()
            try:
                conn.execute(
                    "UPDATE revendas SET panel_username = ?, panel_password_hash = ? WHERE id = ?",
                    (username, _hash_password(password), rev_id),
                )
                conn.commit()
            finally:
                conn.close()
            created = db.get_revenda_por_id(rev_id)
            _send_panel_json(handler, {"ok": True, "revenda": _serialize_revenda(created)})
            return True

        m_rev = re.fullmatch(r"/api/dev/revendas/(\d+)", path)
        if m_rev:
            rev_id = int(m_rev.group(1))
            if method == "PUT":
                b = _read_json_body(handler)
                campos: Dict[str, Any] = {}
                for json_k, db_k in [
                    ("nome", "nome"),
                    ("telegramId", "telegram_id"),
                    ("telegramUsername", "telegram_username"),
                    ("janelaReativacao", "janela_reativacao"),
                    ("maxReativacoes", "max_reativacoes"),
                    ("linkSuporte", "link_suporte"),
                    ("linkGrupo", "link_grupo"),
                    ("status", "status"),
                    ("mensalidadeValor", "mensalidade_valor"),
                ]:
                    if json_k in b and b[json_k] is not None:
                        campos[db_k] = b[json_k]
                if campos:
                    db.atualizar_revenda(rev_id, **campos)
                if b.get("paymentModule") in ("mistic", "stripe"):
                    db.set_payment_module(rev_id, b["paymentModule"])
                    payment_manager.invalidar_cache(rev_id)
                if isinstance(b.get("paymentCreds"), dict) and b["paymentCreds"]:
                    db.set_payment_creds(rev_id, b["paymentCreds"])
                    payment_manager.invalidar_cache(rev_id)
                if b.get("password"):
                    conn = _conn()
                    try:
                        conn.execute(
                            "UPDATE revendas SET panel_password_hash = ? WHERE id = ?",
                            (_hash_password(str(b["password"])), rev_id),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                db.add_log("editar_revenda", f"Revenda #{rev_id} atualizada via Painel", rev_id, None, _client_ip(handler))
                _send_panel_json(handler, {"ok": True, "revenda": _serialize_revenda(db.get_revenda_por_id(rev_id))})
                return True
            if method == "DELETE":
                db.deletar_revenda(rev_id)
                _send_panel_json(handler, {"ok": True})
                return True

        m_precos = re.fullmatch(r"/api/dev/revendas/(\d+)/precos", path)
        if m_precos:
            rev_id = int(m_precos.group(1))
            if method == "GET":
                _send_panel_json(handler, {"precos": _serialize_precos(rev_id)})
                return True
            if method == "POST":
                b = _read_json_body(handler)
                if b.get("reset"):
                    price_manager.resetar_precos_padrao(rev_id)
                else:
                    price_manager.set_preco_manual(rev_id, str(b.get("produto") or ""), float(b.get("custo") or 0), float(b.get("venda") or 0))
                _send_panel_json(handler, {"ok": True, "precos": _serialize_precos(rev_id)})
                return True

        m_mens = re.fullmatch(r"/api/dev/revendas/(\d+)/mensalidade/(iniciar|confirmar|renovar|valor|pagamentos)", path)
        if m_mens:
            rev_id = int(m_mens.group(1))
            action = m_mens.group(2)
            if action == "pagamentos" and method == "GET":
                _send_panel_json(handler, {
                    "pagamentos": db.mens_listar_pagamentos(rev_id, 50),
                    "acertos": db.listar_acertos(rev_id, 50),
                })
                return True
            if action == "iniciar" and method == "POST":
                res = mensalidade_manager.iniciar(rev_id)
                if not res.get("ok"):
                    _send_panel_error(handler, res.get("erro") or "Erro ao iniciar mensalidade.")
                    return True
                _send_panel_json(handler, {"ok": True, "vencimento": res.get("vencimento")})
                return True
            if action == "confirmar" and method == "POST":
                b = _read_json_body(handler)
                calc = mensalidade_manager.calcular_total_a_pagar(rev_id)
                valor = float(b["valor"]) if "valor" in b and b["valor"] is not None else float(calc.get("total") or 0)
                res = mensalidade_manager.confirmar_pagamento(
                    rev_id,
                    valor=valor,
                    tipo="manual",
                    observacao=str(b.get("observacao") or "Confirmado pelo DEV no painel web"),
                )
                if not res.get("ok"):
                    _send_panel_error(handler, res.get("erro") or "Erro ao confirmar.")
                    return True
                _notify_telegram_dev(f"✅ Mensalidade confirmada para revenda #{rev_id} (R$ {valor:.2f})")
                _send_panel_json(handler, {"ok": True, "vencimento": res.get("vencimento")})
                return True
            if action == "renovar" and method == "POST":
                b = _read_json_body(handler)
                res = mensalidade_manager.renovar(rev_id, int(b.get("dias") or 30))
                if not res.get("ok"):
                    _send_panel_error(handler, res.get("erro") or "Erro ao renovar.")
                    return True
                _send_panel_json(handler, {"ok": True, "vencimento": res.get("vencimento")})
                return True
            if action == "valor" and method == "POST":
                b = _read_json_body(handler)
                res = mensalidade_manager.set_valor(rev_id, float(b.get("valor") or 0))
                if not res.get("ok"):
                    _send_panel_error(handler, res.get("erro") or "Valor inválido.")
                    return True
                _send_panel_json(handler, {"ok": True})
                return True

        m_acerto = re.fullmatch(r"/api/dev/revendas/(\d+)/acerto/fechar", path)
        if m_acerto and method == "POST":
            rev_id = int(m_acerto.group(1))
            b = _read_json_body(handler)
            db.fechar_acerto(rev_id, observacao=str(b.get("observacao") or "Fechamento manual pelo DEV"))
            _send_panel_json(handler, {"ok": True})
            return True

        m_test = re.fullmatch(r"/api/dev/revendas/(\d+)/payment/test", path)
        if m_test and method == "POST":
            rev_id = int(m_test.group(1))
            cfg = db.get_payment_config(rev_id)
            res = payment_manager.testar_credenciais(cfg.get("creds") or {}, module=cfg.get("module") or "mistic")
            _send_panel_json(handler, {
                "success": bool(res.get("success") or res.get("ok")),
                "message": res.get("message") or res.get("msg") or "Credenciais válidas.",
                "error": res.get("error") or res.get("erro"),
            })
            return True

        if method == "POST" and path == "/api/dev/cookies/upload":
            from handlers import uploader

            files = _parse_multipart_files(handler)
            if not files:
                _send_panel_error(handler, "Nenhum arquivo enviado.")
                return True

            validos = 0
            invalidos = 0
            servicos_afetados = set()
            for fname, raw_bytes in files:
                if fname.lower().endswith(".zip"):
                    try:
                        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                            for member in zf.infolist():
                                if member.is_dir():
                                    continue
                                inner_name = Path(member.filename).name
                                if not inner_name or not inner_name.lower().endswith((".txt", ".json", ".lce")):
                                    continue
                                text = zf.read(member).decode("utf-8", "ignore")
                                r = uploader._process_single_file(text, inner_name)
                                validos += int(r.get("valid", 0))
                                invalidos += int(r.get("invalid", 0))
                                if r.get("servico"):
                                    servicos_afetados.add(r["servico"])
                    except Exception:
                        invalidos += 1
                else:
                    text = raw_bytes.decode("utf-8", "ignore")
                    r = uploader._process_single_file(text, fname)
                    validos += int(r.get("valid", 0))
                    invalidos += int(r.get("invalid", 0))
                    if r.get("servico"):
                        servicos_afetados.add(r["servico"])

            for srv in servicos_afetados:
                if srv and srv != "unknown":
                    uploader._scan_servico(srv)

            db.add_log(
                "upload_cookies",
                f"{len(files)} arquivo(s): {validos} válidos, {invalidos} inválidos",
                None,
                None,
                _client_ip(handler),
            )
            _send_panel_json(handler, {
                "ok": True,
                "validos": validos,
                "invalidos": invalidos,
                "totalProcessados": validos + invalidos,
            })
            return True

        if method == "POST" and path == "/api/dev/cookies/scan":
            from handlers import uploader

            for srv in ("netflix", "hbomax", "crunchyroll", "primevideo", "clarotv"):
                uploader._scan_servico(srv)
            stock, _ = _get_cookie_stock_and_entries()
            restantes = sum(s["validos"] for s in stock)
            _send_panel_json(handler, {"ok": True, "removidos": 0, "restantesValidos": restantes})
            return True

        m_cookie_del = re.fullmatch(r"/api/dev/cookies/(\d+)", path)
        if m_cookie_del and method == "DELETE":
            target_id = int(m_cookie_del.group(1))
            _, entries = _get_cookie_stock_and_entries()
            entry = next((e for e in entries if e["id"] == target_id), None)
            if entry:
                fname = Path(entry["arquivo_nome"]).name
                for pasta in (COOKIES_DIR, COOKIES_HBO_DIR, COOKIES_CR_DIR, COOKIES_PRIME_DIR, COOKIES_TV_DIR, COOKIES_INVALID_DIR):
                    cand = (pasta / fname).resolve()
                    if str(cand).startswith(str(pasta.resolve()) + os.sep) and cand.is_file():
                        cand.unlink()
            _send_panel_json(handler, {"ok": True})
            return True

        if method == "POST" and path == "/api/dev/limpar-pendentes":
            removidas = db.limpar_compras_pendentes(2)
            _send_panel_json(handler, {"ok": True, "removidas": int(removidas or 0)})
            return True

        if method == "GET" and path == "/api/dev/backup":
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            bkp_name = f"bot_backup_{stamp}.db"
            bkp_path = (DATA_DIR / bkp_name).resolve()
            if not str(bkp_path).startswith(str(DATA_DIR.resolve()) + os.sep):
                _send_panel_error(handler, "Caminho inválido.", 400)
                return True
            src = sqlite3.connect(str(DB_PATH))
            dst = sqlite3.connect(str(bkp_path))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            raw = bkp_path.read_bytes()
            bkp_path.unlink(missing_ok=True)
            handler.send_response(200)
            handler.send_header("Content-Type", "application/octet-stream")
            handler.send_header("Content-Disposition", f'attachment; filename="{bkp_name}"')
            handler.send_header("Content-Length", str(len(raw)))
            handler.send_header("Cache-Control", "no-store")
            handler.end_headers()
            handler.wfile.write(raw)
            return True

        if method == "GET" and path == "/api/dev/logs":
            search = (query.get("search") or [""])[0].strip().lower()
            acao = (query.get("acao") or [""])[0].strip()
            rev_filter = (query.get("revendaId") or [""])[0].strip()
            conn = _conn()
            try:
                sql = """
                    SELECT l.*, r.nome AS revenda_nome, r.slug AS revenda_slug
                    FROM logs l
                    LEFT JOIN revendas r ON r.id = l.revenda_id
                    WHERE 1=1
                """
                params: List[Any] = []
                if acao:
                    sql += " AND l.acao = ?"
                    params.append(acao)
                if rev_filter:
                    sql += " AND l.revenda_id = ?"
                    params.append(int(rev_filter))
                if search:
                    like = f"%{search}%"
                    sql += " AND (lower(l.acao) LIKE ? OR lower(COALESCE(l.detalhes, '')) LIKE ? OR lower(COALESCE(l.ip, '')) LIKE ?)"
                    params.extend([like, like, like])
                sql += " ORDER BY l.criado_em DESC LIMIT 200"
                rows = [
                    {
                        **dict(r),
                        "username": "",
                        "compra_uid": "",
                    }
                    for r in conn.execute(sql, params).fetchall()
                ]
                acts = [
                    r["acao"]
                    for r in conn.execute("SELECT DISTINCT acao FROM logs ORDER BY acao").fetchall()
                ]
            finally:
                conn.close()
            _send_panel_json(handler, {"logs": rows, "actions": acts})
            return True

        if method == "POST" and path == "/api/dev/notifications":
            b = _read_json_body(handler)
            title = str(b.get("title") or "").strip()
            msg = str(b.get("message") or "").strip()
            ntype = str(b.get("type") or "info")
            if not title or not msg:
                _send_panel_error(handler, "Título e mensagem são obrigatórios.")
                return True
            conn = _conn()
            try:
                cur = conn.execute(
                    "INSERT INTO panel_notifications (title, message, type, status, criado_em) VALUES (?, ?, ?, 'active', ?)",
                    (title, msg, ntype, _now_iso()),
                )
                conn.commit()
                nid = cur.lastrowid
            finally:
                conn.close()
            _send_panel_json(handler, {"ok": True, "id": nid})
            return True

        m_ntoggle = re.fullmatch(r"/api/dev/notifications/(\d+)/toggle", path)
        if m_ntoggle and method == "PUT":
            nid = int(m_ntoggle.group(1))
            conn = _conn()
            try:
                conn.execute(
                    "UPDATE panel_notifications SET status = CASE WHEN status = 'active' THEN 'hidden' ELSE 'active' END WHERE id = ?",
                    (nid,),
                )
                conn.commit()
            finally:
                conn.close()
            _send_panel_json(handler, {"ok": True})
            return True

        m_ndel = re.fullmatch(r"/api/dev/notifications/(\d+)", path)
        if m_ndel and method == "DELETE":
            nid = int(m_ndel.group(1))
            conn = _conn()
            try:
                conn.execute("DELETE FROM panel_notifications WHERE id = ?", (nid,))
                conn.commit()
            finally:
                conn.close()
            _send_panel_json(handler, {"ok": True})
            return True

        m_treply = re.fullmatch(r"/api/dev/tickets/(\d+)/reply", path)
        if m_treply and method == "POST":
            tid = int(m_treply.group(1))
            b = _read_json_body(handler)
            resposta = str(b.get("resposta") or "").strip()
            if not resposta:
                _send_panel_error(handler, "Digite a resposta ao revendedor.")
                return True
            conn = _conn()
            try:
                conn.execute(
                    "UPDATE panel_tickets SET resposta_dev = ?, status = 'respondido', respondido_em = ? WHERE id = ?",
                    (resposta, _now_iso(), tid),
                )
                conn.commit()
            finally:
                conn.close()
            _send_panel_json(handler, {"ok": True})
            return True

        if method == "POST" and path == "/api/dev/settings":
            b = _read_json_body(handler)
            if b.get("botPaymentModule") in ("mistic", "stripe"):
                _set_cfg("bot_payment_module", b["botPaymentModule"])
            if b.get("defaultPaymentModule") in ("mistic", "stripe"):
                _set_cfg("default_payment_module", b["defaultPaymentModule"])
            if "janelaReativacaoPadrao" in b:
                _set_cfg("janela_reativacao_padrao", str(max(1, int(b["janelaReativacaoPadrao"]))))
            if "maxReativacoesPadrao" in b:
                _set_cfg("max_reativacoes_padrao", str(max(1, int(b["maxReativacoesPadrao"]))))
            if "mensalidadeValorPadrao" in b:
                _set_cfg("mensalidade_valor_padrao", str(max(0, float(b["mensalidadeValorPadrao"]))))
            if "storefrontBaseUrl" in b:
                _set_cfg("storefront_base_url", str(b["storefrontBaseUrl"]).strip())
            _send_panel_json(handler, {"ok": True, "settings": _get_all_settings()})
            return True

    # ---------------- SHARED SALES / ACTIVATION ROUTES ----------------
    if path.startswith("/api/vendas"):
        sess = _get_session(handler)
        if not sess:
            _send_panel_error(handler, "Sessão não autenticada.", 401)
            return True

        from core import activation_manager, database as db, mensalidade_manager, payment_manager, price_manager
        from core.verificador_contas import verificar_conta_da_compra

        if method == "POST" and path == "/api/vendas/manual":
            b = _read_json_body(handler)
            rev_id = int(b.get("revendaId") or 0) if sess["role"] == "dev" else int(sess.get("revendaId") or 0)
            produto = str(b.get("produto") or "").strip().lower()
            codigo = str(b.get("codigoCliente") or "").strip().upper()
            if not rev_id or produto not in PRODUTOS:
                _send_panel_error(handler, "Revenda ou produto inválido.")
                return True

            rev = db.get_revenda_por_id(rev_id)
            if not rev:
                _send_panel_error(handler, "Revenda não encontrada.", 404)
                return True
            if rev.get("status") != "ativo":
                _send_panel_error(handler, "Revenda suspensa. Novas vendas bloqueadas.", 403)
                return True
            pode_vender = mensalidade_manager.pode_vender(rev_id)
            if not pode_vender.get("pode"):
                motivo = pode_vender.get("motivo") or "bloqueado"
                msg = (
                    "Mensalidade vencida. Regularize o pagamento para liberar novas vendas."
                    if motivo == "mensalidade_vencida"
                    else f"Vendas bloqueadas ({motivo})."
                )
                _send_panel_error(handler, msg, 403)
                return True

            if not _verify_manual_action_security(handler, sess, "manual_sale", b):
                return True

            preco = price_manager.get_preco_completo(rev_id, produto)
            uid = db.criar_compra(
                revenda_id=rev_id,
                produto=produto,
                valor_pago=preco["venda"],
                custo=preco["custo"],
                usuario_id=None,
                codigo_cliente=codigo,
            )
            if not uid:
                _send_panel_error(handler, "Erro ao registrar venda.", 500)
                return True
            db.marcar_compra_paga(uid, f"manual_{int(time.time())}")
            res = activation_manager.ativar(
                revenda_id=rev_id,
                usuario_id=0,
                produto=produto,
                codigo=codigo or None,
                compra_uid=uid,
            )
            if not res.get("success"):
                _send_panel_error(handler, res.get("error") or "Falha na ativação da conta.")
                return True
            db.add_log(
                "venda_ativada",
                f"Venda manual {get_nome_produto(produto)} | {uid} | {sess['username']}",
                rev_id,
                None,
                _client_ip(handler),
            )
            compra = next(
                (c for c in _serialize_compras(rev_id, 50, include_account=(sess["role"] == "dev")) if c["compra_uid"] == uid),
                None,
            )
            _send_panel_json(handler, {"ok": True, "compra": compra})
            return True

        m_v_action = re.fullmatch(r"/api/vendas/([^/]+)/(consultar|reativar|verificar-pix)", path)
        if m_v_action and method == "POST":
            uid = m_v_action.group(1)
            act = m_v_action.group(2)
            compra = db.get_compra(uid)
            if not compra:
                _send_panel_error(handler, "Compra não encontrada.", 404)
                return True
            if sess["role"] == "reseller" and int(compra["revenda_id"]) != int(sess.get("revendaId") or 0):
                _send_panel_error(handler, "Acesso negado.", 403)
                return True

            if act == "consultar":
                info = verificar_conta_da_compra(uid)
                pode = db.pode_reativar(uid)
                _send_panel_json(handler, {
                    "ok": True,
                    "check": {
                        "status": "online" if (info.get("ok") and info.get("ativa")) else "offline",
                        "mensagem": info.get("motivo") or ("Conta ativa" if info.get("ativa") else "Conta indisponível"),
                    },
                    "podeReativar": {"pode": bool(pode.get("pode")), "motivo": pode.get("motivo")},
                })
                return True

            if act == "reativar":
                if sess["role"] == "reseller":
                    rev = db.get_revenda_por_id(int(compra["revenda_id"]))
                    if not rev or rev.get("status") != "ativo":
                        _send_panel_error(handler, "Esta revenda está suspensa. Fale com o suporte DEV.", 403)
                        return True
                pode = db.pode_reativar(uid)
                if not pode.get("pode"):
                    _send_panel_error(handler, pode.get("motivo") or "Não é possível reativar esta venda.", 400)
                    return True

                b = _read_json_body(handler)
                if not _verify_manual_action_security(handler, sess, "manual_reactivation", b):
                    return True

                modo = "nova_conta" if b.get("modo") == "nova_conta" else "reenvio"
                novo_codigo = str(b.get("novoCodigo") or "").strip().upper() or None
                res = activation_manager.reativar(uid, modo=modo, novo_codigo=novo_codigo)
                if not res.get("success"):
                    _send_panel_error(handler, res.get("error") or "Erro ao reativar.")
                    return True
                db.add_log(
                    f"reativacao_{modo}",
                    f"Reativação manual {uid} ({modo}) | {sess['username']}",
                    compra["revenda_id"],
                    None,
                    _client_ip(handler),
                )
                updated = next((c for c in _serialize_compras(compra["revenda_id"], 50, include_account=(sess["role"] == "dev")) if c["compra_uid"] == uid), None)
                _send_panel_json(handler, {"ok": True, "compra": updated})
                return True

            if act == "verificar-pix":
                pay_id = compra.get("payment_id") or ""
                if not pay_id:
                    _send_panel_json(handler, {"ok": True, "status": compra.get("status_pagamento"), "message": "Sem TXID vinculado."})
                    return True
                check = payment_manager.verificar_pagamento(compra["revenda_id"], pay_id)
                _send_panel_json(handler, {"ok": True, **check})
                return True

        m_v_item = re.fullmatch(r"/api/vendas/([^/]+)", path)
        if m_v_item:
            uid = m_v_item.group(1)
            compra = db.get_compra(uid)
            if not compra:
                _send_panel_error(handler, "Compra não encontrada.", 404)
                return True
            if sess["role"] == "reseller" and int(compra["revenda_id"]) != int(sess.get("revendaId") or 0):
                _send_panel_error(handler, "Acesso negado.", 403)
                return True
            if method == "GET":
                is_dev_role = sess["role"] == "dev"
                item = next((c for c in _serialize_compras(compra["revenda_id"], 200, include_account=is_dev_role) if c["compra_uid"] == uid), None)
                if item:
                    reacs = db.listar_reativacoes(compra["id"])
                    if not is_dev_role:
                        reacs = [{**r, "conta_antiga": "", "conta_nova": ""} for r in reacs]
                    item["reativacoes"] = reacs
                pode = db.pode_reativar(uid)
                _send_panel_json(handler, {
                    "ok": True,
                    "compra": item,
                    "podeReativar": {"pode": bool(pode.get("pode")), "motivo": pode.get("motivo")},
                })
                return True
            if method == "DELETE":
                if compra.get("status_pagamento") == "paid" or compra.get("status_ativacao") == "ativa":
                    _send_panel_error(handler, "Somente pedidos pendentes/falhos podem ser excluídos.")
                    return True
                db.excluir_compra(uid, compra["revenda_id"])
                _send_panel_json(handler, {"ok": True})
                return True

    # ---------------- REVENDA ROUTES ----------------
    if path.startswith("/api/revenda/"):
        sess = _get_session(handler)
        if not sess:
            _send_panel_error(handler, "Sessão não autenticada.", 401)
            return True

        from core import database as db, mensalidade_manager, payment_manager, price_manager

        b = _read_json_body(handler)
        rev_id = int(b.get("revendaId") or 0) if sess["role"] == "dev" else int(sess.get("revendaId") or 0)
        if not rev_id:
            _send_panel_error(handler, "Revenda não identificada.")
            return True

        if method == "POST" and path == "/api/revenda/precos":
            if b.get("servico") and "percentual" in b:
                cnt = price_manager.ajustar_precos_por_servico(rev_id, str(b["servico"]), float(b["percentual"]))
                _send_panel_json(handler, {"ok": True, "count": cnt, "precos": _serialize_precos(rev_id)})
                return True
            prod = str(b.get("produto") or "")
            venda = float(b.get("venda") or 0)
            if not price_manager.validar_venda_maior_custo(rev_id, prod, venda):
                _send_panel_error(handler, "O preço de venda não pode ser menor que o custo.")
                return True
            price_manager.set_preco_venda(rev_id, prod, venda)
            _send_panel_json(handler, {"ok": True, "precos": _serialize_precos(rev_id)})
            return True

        if method == "POST" and path == "/api/revenda/config":
            campos: Dict[str, Any] = {}
            if "nome" in b and b["nome"] is not None:
                clean_nome = str(b["nome"]).strip()
                if len(clean_nome) < 2 or len(clean_nome) > 80:
                    _send_panel_error(handler, "O nome da revenda deve ter entre 2 e 80 caracteres.")
                    return True
                campos["nome"] = clean_nome

            if "janelaReativacao" in b and b["janelaReativacao"] is not None:
                try:
                    dias = int(b["janelaReativacao"])
                except (TypeError, ValueError):
                    dias = 0
                if dias < 1 or dias > 365:
                    _send_panel_error(handler, "Os dias de suporte/reativação devem estar entre 1 e 365.")
                    return True
                campos["janela_reativacao"] = dias

            if "maxReativacoes" in b and b["maxReativacoes"] is not None:
                try:
                    max_re = int(b["maxReativacoes"])
                except (TypeError, ValueError):
                    max_re = 0
                if max_re < 1 or max_re > 50:
                    _send_panel_error(handler, "O limite de reativações deve estar entre 1 e 50.")
                    return True
                campos["max_reativacoes"] = max_re

            def _clean_link(raw_val: Any, label: str) -> Optional[str]:
                val = str(raw_val or "").strip()
                if not val:
                    return ""
                if len(val) > 300:
                    _send_panel_error(handler, f"{label} excede o limite de 300 caracteres.")
                    return None
                low = val.lower()
                if low.startswith(("javascript:", "data:", "vbscript:")):
                    _send_panel_error(handler, f"{label} contém esquema de URL inválido.")
                    return None
                if not low.startswith(("http://", "https://")) and not val.startswith("@"):
                    _send_panel_error(handler, f"{label} deve começar com https://, http:// ou @.")
                    return None
                return val

            if "linkSuporte" in b:
                cleaned = _clean_link(b["linkSuporte"], "Link de suporte")
                if cleaned is None:
                    return True
                campos["link_suporte"] = cleaned

            if "linkGrupo" in b:
                cleaned = _clean_link(b["linkGrupo"], "Link do grupo")
                if cleaned is None:
                    return True
                campos["link_grupo"] = cleaned

            if campos:
                db.atualizar_revenda(rev_id, **campos)
                db.add_log(
                    "editar_config_revenda",
                    f"Configurações atualizadas (nome={campos.get('nome', '-')}, suporte={campos.get('janela_reativacao', '-')}d, maxReativ={campos.get('max_reativacoes', '-')})",
                    rev_id,
                    None,
                    _client_ip(handler),
                )
            _send_panel_json(handler, {"ok": True, "revenda": _serialize_revenda(db.get_revenda_por_id(rev_id))})
            return True

        if method == "POST" and path == "/api/revenda/payment":
            mod = "stripe" if b.get("paymentModule") == "stripe" else "mistic"
            raw_creds = b.get("paymentCreds")
            creds_to_save = None
            if isinstance(raw_creds, dict):
                if mod == "stripe":
                    sk = str(raw_creds.get("secret_key") or "").strip()
                    if sk:
                        if not sk.startswith("sk_"):
                            _send_panel_error(handler, "A Stripe Secret Key deve começar com sk_.")
                            return True
                        creds_to_save = {"secret_key": sk}
                else:
                    ci = str(raw_creds.get("ci") or "").strip()
                    cs = str(raw_creds.get("cs") or "").strip()
                    if ci or cs:
                        if not ci or not cs:
                            _send_panel_error(handler, "Informe tanto o Client ID (ci) quanto o Client Secret (cs) da MisticPay.")
                            return True
                        creds_to_save = {"ci": ci, "cs": cs}
            db.set_payment_module(rev_id, mod)
            if creds_to_save:
                db.set_payment_creds(rev_id, creds_to_save)
            payment_manager.invalidar_cache(rev_id)
            db.add_log(
                "editar_gateway_revenda",
                f"Gateway atualizado para {mod.upper()}" + (" (credenciais atualizadas)" if creds_to_save else ""),
                rev_id,
                None,
                _client_ip(handler),
            )
            _send_panel_json(handler, {"ok": True, "revenda": _serialize_revenda(db.get_revenda_por_id(rev_id))})
            return True

        if method == "POST" and path == "/api/revenda/payment/test":
            cfg = db.get_payment_config(rev_id)
            req_mod = b.get("paymentModule") if b.get("paymentModule") in ("mistic", "stripe") else (cfg.get("module") or "mistic")
            req_creds = b.get("paymentCreds") if isinstance(b.get("paymentCreds"), dict) else None
            has_req_creds = bool(req_creds and any(str(v or "").strip() for v in req_creds.values()))
            creds_to_test = req_creds if has_req_creds else (cfg.get("creds") or {})
            res = payment_manager.testar_credenciais(creds_to_test, module=req_mod)
            _send_panel_json(handler, {
                "success": bool(res.get("success") or res.get("ok")),
                "message": res.get("message") or res.get("msg") or "Credenciais válidas.",
                "error": res.get("error") or res.get("erro"),
            })
            return True

        if method == "POST" and path == "/api/revenda/mensalidade/pagar":
            calc = mensalidade_manager.calcular_total_a_pagar(rev_id)
            valor = float(calc.get("total") or 0)
            if valor <= 0:
                _send_panel_error(handler, "Não há valor pendente para cobrança.")
                return True
            rev = db.get_revenda_por_id(rev_id)
            pix = mensalidade_manager.criar_pix(rev_id, valor, f"Mensalidade + Acerto {rev['slug']}")
            if not pix.get("ok"):
                _send_panel_error(handler, pix.get("erro") or "Erro ao gerar cobrança PIX.", 502)
                return True
            _send_panel_json(handler, {
                "ok": True,
                "transactionId": pix["transaction_id"],
                "pixCode": pix["pix_code"],
                "qrCodeUrl": payment_manager.montar_url_qrcode(pix["pix_code"]),
                "valor": pix["valor"],
                "modo": _get_cfg("bot_payment_module", "mistic"),
            })
            return True

        if method == "POST" and path == "/api/revenda/mensalidade/confirmar":
            rev = db.get_revenda_por_id(rev_id)
            calc = mensalidade_manager.calcular_total_a_pagar(rev_id)
            valor = float(calc.get("total") or 0)
            txid = str(b.get("transactionId") or "manual")
            db.add_log("mensalidade_cliente_confirmou", f"Revenda {rev['slug']} informou R$ {valor:.2f} (TX: {txid})", rev_id, None, _client_ip(handler))
            _notify_telegram_dev(f"💰 Pagamento aguardando confirmação!\nRevenda: {rev['nome']} ({rev['slug']})\nValor: R$ {valor:.2f}\nTX: {txid}")
            _send_panel_json(handler, {"ok": True, "message": "Aviso enviado ao DEV. Assim que confirmado, sua mensalidade será renovada."})
            return True

        if method == "POST" and path == "/api/revenda/suporte":
            msg = str(b.get("mensagem") or "").strip()
            if len(msg) < 3:
                _send_panel_error(handler, "Escreva uma mensagem com ao menos 3 caracteres.")
                return True
            conn = _conn()
            try:
                cur = conn.execute(
                    "INSERT INTO panel_tickets (revenda_id, mensagem, criado_em) VALUES (?, ?, ?)",
                    (rev_id, msg, _now_iso()),
                )
                conn.commit()
                tid = cur.lastrowid
            finally:
                conn.close()
            rev = db.get_revenda_por_id(rev_id)
            _notify_telegram_dev(f"📩 Suporte de {rev['nome']} ({rev['slug']}):\n{msg}")
            _send_panel_json(handler, {"ok": True, "id": tid})
            return True

    # ---------------- PUBLIC STOREFRONT DO PAINEL ----------------
    if method == "GET" and path == "/api/public/revenda":
        from core import database as db
        slug = (query.get("slug") or [""])[0].strip().lower()
        rev = db.get_revenda_por_slug(slug)
        if not rev or rev.get("status") != "ativo":
            _send_panel_error(handler, "Revenda não encontrada ou inativa.", 404)
            return True
        _send_panel_json(handler, {
            "slug": rev["slug"],
            "nome": rev["nome"],
            "linkSuporte": rev.get("link_suporte") or "",
            "linkGrupo": rev.get("link_grupo") or "",
            "janelaReativacao": int(rev.get("janela_reativacao") or JANELA_REATIVACAO_DIAS_PADRAO),
            "maxReativacoes": int(rev.get("max_reativacoes") or MAX_REATIVACOES_POR_COMPRA),
            "produtos": _serialize_precos(rev["id"]),
        })
        return True

    if method == "POST" and path == "/api/public/comprar":
        from core import database as db, payment_manager, price_manager
        b = _read_json_body(handler)
        slug = str(b.get("slug") or "").strip().lower()
        produto = str(b.get("produto") or "").strip().lower()
        codigo = str(b.get("codigoCliente") or "").strip().upper()
        rev = db.get_revenda_por_slug(slug)
        if not rev or rev.get("status") != "ativo":
            _send_panel_error(handler, "Revenda não encontrada.", 404)
            return True
        if produto not in PRODUTOS:
            _send_panel_error(handler, "Produto inválido.")
            return True
        preco = price_manager.get_preco_completo(rev["id"], produto)
        uid = db.criar_compra(
            revenda_id=rev["id"],
            produto=produto,
            valor_pago=preco["venda"],
            custo=preco["custo"],
            usuario_id=None,
            codigo_cliente=codigo or None,
        )
        if not uid:
            _send_panel_error(handler, "Erro ao criar pedido.", 500)
            return True
        pix = payment_manager.criar_pagamento(
            revenda_id=rev["id"],
            valor=preco["venda"],
            descricao=f"{get_nome_produto(produto)} - {rev['slug']}",
            transaction_id=f"tx_{uid}",
        )
        if not pix.get("success"):
            _send_panel_error(handler, pix.get("error") or "Gateway PIX não configurado para esta revenda.", 502)
            return True
        db.atualizar_compra(uid, payment_id=pix["transaction_id"])
        _send_panel_json(handler, {
            "ok": True,
            "compraUid": uid,
            "valor": preco["venda"],
            "pixCode": pix["pix_code"],
            "qrCodeUrl": payment_manager.montar_url_qrcode(pix["pix_code"]),
        })
        return True

    if method == "POST" and path == "/api/webhook/activate":
        expected = (os.getenv("WEBHOOK_API_KEY") or "").strip()
        b = _read_json_body(handler)
        provided = str(b.get("api_key") or handler.headers.get("x-api-key") or "").strip()
        if not expected or not provided or not hmac.compare_digest(provided, expected):
            _send_panel_error(handler, "WEBHOOK_API_KEY inválida ou não configurada.", 401)
            return True
        from core import activation_manager, database as db, price_manager
        slug = str(b.get("slug") or "").strip().lower()
        produto = str(b.get("produto") or "hbo_br").strip().lower()
        codigo = str(b.get("codigoCliente") or "").strip().upper()
        rev = db.get_revenda_por_slug(slug)
        if not rev:
            _send_panel_error(handler, "Revenda não encontrada.", 404)
            return True
        if produto not in PRODUTOS:
            _send_panel_error(handler, "Produto inválido.")
            return True
        preco = price_manager.get_preco_completo(rev["id"], produto)
        uid = db.criar_compra(rev["id"], produto, preco["venda"], preco["custo"], None, codigo or None)
        db.marcar_compra_paga(uid, f"webhook_{int(time.time())}")
        res = activation_manager.ativar(rev["id"], 0, produto, codigo or None, uid)
        _send_panel_json(handler, {"ok": bool(res.get("success")), "compra_uid": uid, "resultado": res})
        return True

    # ---------------- SERVE STATIC REACT DASHBOARD ----------------
    # Não intercepta outras rotas /api/* desconhecidas para preservar 404 JSON original
    if path.startswith("/api/"):
        return False

    if method == "GET":
        return _serve_static_spa(handler, path)

    return False


def _serve_static_spa(handler, req_path: str) -> bool:
    if not PANEL_DIST_DIR.exists():
        msg = (
            "Painel ainda nao compilado em api/panel_dist/. "
            "Execute 'npm run build:python-api' para gerar os arquivos estaticos."
        ).encode("utf-8")
        handler.send_response(503)
        handler.send_header("Content-Type", "text/plain; charset=utf-8")
        handler.send_header("Content-Length", str(len(msg)))
        handler.end_headers()
        handler.wfile.write(msg)
        return True

    rel = req_path.lstrip("/")
    if not rel or rel == "panel":
        rel = "index.html"

    candidate = (PANEL_DIST_DIR / rel).resolve()
    base_prefix = str(PANEL_DIST_DIR) + os.sep
    if not (str(candidate).startswith(base_prefix) and candidate.is_file()):
        # SPA fallback para rotas de página (exceto arquivos com extensão ausente)
        if "." in Path(rel).name:
            return False
        candidate = (PANEL_DIST_DIR / "index.html").resolve()
        if not candidate.is_file():
            return False

    ctype, _ = mimetypes.guess_type(str(candidate))
    raw = candidate.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8" if (ctype or "").startswith("text/") or ctype == "application/javascript" else (ctype or "application/octet-stream"))
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    handler.wfile.write(raw)
    return True
