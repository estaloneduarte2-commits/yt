# handlers/uploader.py
# ============================================================
# Uploader de cookies via Telegram (só DEV)
# ============================================================
# - Recebe documentos (.txt, .json, .lce, .zip)
# - Detecta o serviço automaticamente
# - Converte JSON do Cookie Editor para formato chave=valor
# - 🆕 FORÇA extensão .txt para TODOS os arquivos salvos
# - Salva na pasta correta
# - Roda o scan imediatamente após o upload
# ============================================================

import os
import io
import re
import json
import time
import uuid
import zipfile
import logging
import threading
import importlib
from pathlib import Path
from collections import deque
from threading import Lock

from telegram import Update
from telegram.ext import ContextTypes

from config import (
    DEV_ID,
    COOKIES_DIR,
    COOKIES_HBO_DIR,
    COOKIES_CR_DIR,
    COOKIES_PRIME_DIR,
    COOKIES_TV_DIR,
    COOKIES_INVALID_DIR,
    EXTENSOES_PERMITIDAS,
)

logger = logging.getLogger(__name__)


# ============================================================
# FILA DE UPLOAD
# ============================================================

_upload_queue = deque()
_queue_lock = Lock()
_worker_running = False
_worker_lock = Lock()

_last_chat_id = None


# ============================================================
# HELPERS DE LOG
# ============================================================

def log_info(msg):
    logger.info(msg)
    print(msg, flush=True)


def log_warn(msg):
    logger.warning(msg)
    print(f"⚠️  {msg}", flush=True)


def log_error(msg):
    logger.error(msg)
    print(f"❌ {msg}", flush=True)


def log_divider():
    print("━" * 60, flush=True)


# ============================================================
# AUTORIZAÇÃO
# ============================================================

def is_dev(user_id: int) -> bool:
    return user_id == DEV_ID


# ============================================================
# CONVERSOR DE JSON DO COOKIE EDITOR
# ============================================================

def _converter_cookie_editor_json(content: str) -> str:
    """
    Se o conteúdo for JSON do Cookie Editor (array de objetos com name/value),
    converte para 'chave=valor;chave=valor;...'.
    Se não for JSON, retorna o conteúdo original.
    """
    content = content.strip()
    if not (content.startswith("[") or content.startswith("{")):
        return content

    try:
        data = json.loads(content)
    except Exception:
        return content

    pares = []

    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                nome = item.get("name")
                valor = item.get("value")
                if nome and valor is not None:
                    pares.append(f"{nome}={valor}")

    elif isinstance(data, dict):
        for k, v in data.items():
            if v is not None:
                pares.append(f"{k}={v}")

    if pares:
        return ";".join(pares)

    return content


# ============================================================
# DETECÇÃO DE SERVIÇO
# ============================================================

def detect_service(content: str, filename: str = "") -> str:
    content_lower = content.lower()
    fname_lower = filename.lower()

    # ============ PRIME VIDEO ============
    prime_strong_signals = [
        "at-main-av",
        "sess-at-main-av",
        "sst-main-av",
        "ubid-main-av",
        "x-main-av",
        "primevideo.com",
        "prime video",
    ]
    for sig in prime_strong_signals:
        if sig in content_lower:
            return "primevideo"

    weak_prime = ["at-main", "session-token", "ubid-main", "x-main", "sst-main"]
    has_weak_prime = any(sig in content_lower for sig in weak_prime)

    # ============ CLARO TV+ ============
    claro_strong_signals = [
        "avs_cookie",
        "avs_browser_id",
        "avs-client-user-session-id",
        "loginfo",
        "cookiesession1",
    ]
    for sig in claro_strong_signals:
        if sig in content_lower:
            return "clarotv"

    if "logininfo" in content_lower and "avs_" in content_lower:
        return "clarotv"

    # ============ HBO MAX ============
    if re.search(r'(?:^|\s)st[=\s]+[A-Za-z0-9_\-\.]{20,}', content, re.MULTILINE):
        if "netflix" not in content_lower and "crunchyroll" not in content_lower:
            return "hbomax"

    if "hbomax" in content_lower or "hbo max" in content_lower:
        return "hbomax"

    # ============ CRUNCHYROLL ============
    if re.search(r'etp_rt|etp_jwt|crunchyroll', content_lower):
        return "crunchyroll"

    if fname_lower.endswith(".lce"):
        return "crunchyroll"

    if "ajs_anonymous_id" in content_lower:
        return "crunchyroll"

    # ============ NETFLIX ============
    if re.search(r'NetflixId\s*=', content) or "nftoken" in content_lower:
        return "netflix"

    if "\t" in content:
        for line in content.split("\n"):
            parts = line.split("\t")
            if len(parts) >= 7:
                name = parts[5].strip()
                if name == "NetflixId":
                    return "netflix"
                if name == "st":
                    return "hbomax"
                if "etp" in name.lower() or "ajs" in name.lower():
                    return "crunchyroll"

    # ============ JSON ============
    try:
        data = json.loads(content)
        if isinstance(data, dict):
            if "etp_rt" in data or "rt_id" in data or "anonymous_id" in data:
                return "crunchyroll"
            if "NetflixId" in data:
                return "netflix"
            if "st" in data:
                return "hbomax"
    except Exception:
        pass

    if has_weak_prime:
        return "primevideo"

    return "unknown"


def _pasta_por_servico(servico: str) -> Path:
    return {
        "netflix":     COOKIES_DIR,
        "hbomax":      COOKIES_HBO_DIR,
        "crunchyroll": COOKIES_CR_DIR,
        "primevideo":  COOKIES_PRIME_DIR,
        "clarotv":     COOKIES_TV_DIR,
    }.get(servico, COOKIES_INVALID_DIR)


# ============================================================
# SCAN IMEDIATO POR SERVIÇO
# ============================================================

def _scan_servico(servico: str) -> dict:
    resultado = {"ok": False, "servico": servico, "msg": "serviço desconhecido", "antes": 0, "depois": 0}

    try:
        if servico == "hbomax":
            mod = importlib.import_module("handlers.hbomax.cookie_engine")
            rotator = mod.cookie_rotator
            antes = (len(rotator.cookies_global) + len(rotator.cookies_br)) if rotator else 0
            mod.scan_and_update_valid_cookies()
            rotator = mod.cookie_rotator
            depois = (len(rotator.cookies_global) + len(rotator.cookies_br)) if rotator else 0
            return {
                "ok": True, "servico": "HBO Max", "antes": antes, "depois": depois,
                "novas": depois - antes,
                "msg": f"🌍 {len(rotator.cookies_global) if rotator else 0} | 🇧🇷 {len(rotator.cookies_br) if rotator else 0}",
            }

        if servico == "crunchyroll":
            mod = importlib.import_module("handlers.crunchyroll.cookie_engine")
            rotator = mod.cookie_rotator
            antes = len(rotator.cookies) if rotator else 0
            mod.scan_and_update_valid_cookies()
            rotator = mod.cookie_rotator
            depois = len(rotator.cookies) if rotator else 0
            return {
                "ok": True, "servico": "Crunchyroll", "antes": antes, "depois": depois,
                "novas": depois - antes, "msg": f"Total: {depois} contas",
            }

        if servico == "netflix":
            mod = importlib.import_module("handlers.netflix.cookie_engine")
            rotator = mod.cookie_rotator
            antes = sum(len(rotator.cookies_cache.get(s, [])) for s in ['1', '2', '4', '4_br']) if rotator else 0
            mod.scan_and_update_valid_cookies()
            rotator = mod.cookie_rotator
            depois = sum(len(rotator.cookies_cache.get(s, [])) for s in ['1', '2', '4', '4_br']) if rotator else 0
            return {
                "ok": True, "servico": "Netflix", "antes": antes, "depois": depois,
                "novas": depois - antes,
                "msg": f"1t: {len(rotator.cookies_cache.get('1', []))} | 2t: {len(rotator.cookies_cache.get('2', []))} | 4t: {len(rotator.cookies_cache.get('4', []))} | 4t-PT: {len(rotator.cookies_cache.get('4_br', []))}" if rotator else "sem rotator",
            }

        if servico == "primevideo":
            mod = importlib.import_module("handlers.primevideo.cookie_engine")
            rotator = mod.prime_rotator
            antes = (len(rotator.cookies_global) + len(rotator.cookies_br)) if rotator else 0
            mod.scan_and_update_valid_cookies()
            rotator = mod.prime_rotator
            depois = (len(rotator.cookies_global) + len(rotator.cookies_br)) if rotator else 0
            return {
                "ok": True, "servico": "Prime Video", "antes": antes, "depois": depois,
                "novas": depois - antes,
                "msg": f"🌍 {len(rotator.cookies_global) if rotator else 0} | 🇧🇷 {len(rotator.cookies_br) if rotator else 0}",
            }

        if servico == "clarotv":
            mod = importlib.import_module("handlers.clarotv.cookie_engine")
            rotator = mod.cookie_rotator
            antes = (len(rotator.cookies_basico) + len(rotator.cookies_premiere)) if rotator else 0
            mod.scan_and_update_valid_cookies()
            rotator = mod.cookie_rotator
            depois = (len(rotator.cookies_basico) + len(rotator.cookies_premiere)) if rotator else 0
            return {
                "ok": True, "servico": "Claro TV+", "antes": antes, "depois": depois,
                "novas": depois - antes,
                "msg": f"Básico: {len(rotator.cookies_basico) if rotator else 0} | Premiere: {len(rotator.cookies_premiere) if rotator else 0}",
            }

    except ModuleNotFoundError as e:
        return {"ok": False, "servico": servico, "msg": f"módulo não encontrado: {e}"}
    except Exception as e:
        return {"ok": False, "servico": servico, "msg": f"erro: {str(e)[:100]}"}

    return resultado


# ============================================================
# PROCESSADOR — POR SERVIÇO (FORÇANDO .TXT)
# ============================================================

def _process_netflix(content: str, filename: str) -> dict:
    try:
        pasta = COOKIES_DIR
        pasta.mkdir(parents=True, exist_ok=True)
        nome_base = Path(filename).stem
        dest = pasta / f"{nome_base}.txt"
        with open(dest, "w", encoding="utf-8") as f:
            f.write(content)
        return {"valid": 1, "invalid": 0, "detalhes": [f"✅ Netflix: {dest.name}"], "servico": "netflix"}
    except Exception as e:
        return {"valid": 0, "invalid": 1, "detalhes": [f"❌ {filename}: {e}"], "servico": "netflix"}


def _process_hbomax(content: str, filename: str) -> dict:
    try:
        pasta = COOKIES_HBO_DIR
        pasta.mkdir(parents=True, exist_ok=True)
        nome_base = Path(filename).stem
        dest = pasta / f"{nome_base}.txt"
        with open(dest, "w", encoding="utf-8") as f:
            f.write(content)
        return {"valid": 1, "invalid": 0, "detalhes": [f"✅ HBO: {dest.name}"], "servico": "hbomax"}
    except Exception as e:
        return {"valid": 0, "invalid": 1, "detalhes": [f"❌ {filename}: {e}"], "servico": "hbomax"}


def _process_crunchyroll(content: str, filename: str) -> dict:
    try:
        pasta = COOKIES_CR_DIR
        pasta.mkdir(parents=True, exist_ok=True)
        nome_base = Path(filename).stem
        dest = pasta / f"{nome_base}.txt"
        with open(dest, "w", encoding="utf-8") as f:
            f.write(content)
        return {"valid": 1, "invalid": 0, "detalhes": [f"✅ Crunchyroll: {dest.name}"], "servico": "crunchyroll"}
    except Exception as e:
        return {"valid": 0, "invalid": 1, "detalhes": [f"❌ {filename}: {e}"], "servico": "crunchyroll"}


def _process_primevideo(content: str, filename: str) -> dict:
    try:
        pasta = COOKIES_PRIME_DIR
        pasta.mkdir(parents=True, exist_ok=True)
        nome_base = Path(filename).stem
        dest = pasta / f"{nome_base}.txt"
        with open(dest, "w", encoding="utf-8") as f:
            f.write(content)
        return {"valid": 1, "invalid": 0, "detalhes": [f"✅ Prime: {dest.name}"], "servico": "primevideo"}
    except Exception as e:
        return {"valid": 0, "invalid": 1, "detalhes": [f"❌ {filename}: {e}"], "servico": "primevideo"}


def _process_clarotv(content: str, filename: str) -> dict:
    try:
        pasta = COOKIES_TV_DIR
        pasta.mkdir(parents=True, exist_ok=True)
        nome_base = Path(filename).stem
        dest = pasta / f"{nome_base}.txt"
        with open(dest, "w", encoding="utf-8") as f:
            f.write(content)
        return {"valid": 1, "invalid": 0, "detalhes": [f"✅ Claro TV+: {dest.name}"], "servico": "clarotv"}
    except Exception as e:
        return {"valid": 0, "invalid": 1, "detalhes": [f"❌ {filename}: {e}"], "servico": "clarotv"}


def _process_single_file(content: str, filename: str) -> dict:
    """Processa 1 arquivo (converte JSON → string, detecta + salva)."""

    convertido = _converter_cookie_editor_json(content)
    if convertido != content:
        print(f"   ├─ 🔄 Convertido JSON (Cookie Editor) → formato chave=valor", flush=True)
        content = convertido

    servico = detect_service(content, filename)
    print(f"   ├─ Serviço detectado: {servico.upper()}", flush=True)

    if servico == "netflix":
        return _process_netflix(content, filename)
    elif servico == "hbomax":
        return _process_hbomax(content, filename)
    elif servico == "crunchyroll":
        return _process_crunchyroll(content, filename)
    elif servico == "primevideo":
        return _process_primevideo(content, filename)
    elif servico == "clarotv":
        return _process_clarotv(content, filename)
    else:
        try:
            inv = COOKIES_INVALID_DIR / f"{int(time.time())}_{filename}"
            with open(inv, "w", encoding="utf-8") as f:
                f.write(content)
        except Exception:
            pass
        print(f"   └─ ⚠️ Serviço desconhecido", flush=True)
        return {"valid": 0, "invalid": 1, "detalhes": [f"❌ {filename}: serviço desconhecido"], "servico": "unknown"}


def process_file_bytes(content_bytes: bytes, filename: str) -> dict:
    total = {"valid": 0, "invalid": 0, "detalhes": [], "servicos": set()}

    if filename.lower().endswith(".zip"):
        print(f"📦 [ZIP] Extraindo: {filename}", flush=True)
        try:
            zf = zipfile.ZipFile(io.BytesIO(content_bytes))
            entries = [
                e for e in zf.infolist()
                if not e.is_dir() and e.filename.lower().endswith((".txt", ".json", ".lce"))
            ]
            print(f"   ├─ {len(entries)} arquivos internos", flush=True)

            for i, entry in enumerate(entries, 1):
                inner_name = entry.filename.split("/")[-1]
                print(f"   ├─ [{i}/{len(entries)}] {inner_name}", flush=True)
                try:
                    data = zf.read(entry).decode("utf-8", errors="ignore")
                    res = _process_single_file(data, inner_name)
                    total["valid"] += res["valid"]
                    total["invalid"] += res["invalid"]
                    total["detalhes"].extend(res["detalhes"])
                    if res.get("servico") and res["servico"] != "unknown":
                        total["servicos"].add(res["servico"])
                except Exception as e:
                    total["invalid"] += 1
                    total["detalhes"].append(f"❌ {inner_name}: {e}")
            zf.close()
        except zipfile.BadZipFile:
            total["invalid"] += 1
            total["detalhes"].append(f"❌ ZIP corrompido: {filename}")
        return total

    print(f"📄 [FILE] {filename}", flush=True)
    try:
        content = content_bytes.decode("utf-8", errors="ignore")
        res = _process_single_file(content, filename)
        total["valid"] += res["valid"]
        total["invalid"] += res["invalid"]
        total["detalhes"].extend(res["detalhes"])
        if res.get("servico") and res["servico"] != "unknown":
            total["servicos"].add(res["servico"])
    except Exception as e:
        total["invalid"] += 1
        total["detalhes"].append(f"❌ {filename}: {e}")
    return total


# ============================================================
# WORKER
# ============================================================

def _worker_loop(bot=None):
    global _worker_running

    while True:
        with _queue_lock:
            if not _upload_queue:
                with _worker_lock:
                    _worker_running = False
                print("💤 [UPLOADER] Fila vazia, encerrando worker.", flush=True)
                return
            item = _upload_queue.popleft()

        filename = item["filename"]
        content_bytes = item["content_bytes"]
        chat_id = item.get("chat_id")

        log_divider()
        print(f"📥 [UPLOAD] Processando: {filename}", flush=True)
        print(f"   ├─ Tamanho: {len(content_bytes) / 1024:.1f} KB", flush=True)
        print(f"   ├─ Fila restante: {len(_upload_queue)}", flush=True)

        t0 = time.time()
        res = process_file_bytes(content_bytes, filename)
        elapsed_save = time.time() - t0

        log_divider()
        print(f"💾 SALVO: {filename}", flush=True)
        print(f"   ✅ Salvos: {res['valid']}", flush=True)
        print(f"   ❌ Falhas: {res['invalid']}", flush=True)
        print(f"   ⏱️  Tempo: {elapsed_save:.1f}s", flush=True)

        resultados_scan = {}

        for servico in res["servicos"]:
            print(f"\n🔍 Rodando scan IMEDIATO: {servico.upper()}", flush=True)
            t1 = time.time()
            resultado = _scan_servico(servico)
            elapsed_scan = time.time() - t1
            resultados_scan[servico] = resultado

            if resultado["ok"]:
                print(f"   ✅ Scan OK ({elapsed_scan:.1f}s)", flush=True)
                print(f"   ├─ Antes: {resultado.get('antes', 0)}", flush=True)
                print(f"   ├─ Depois: {resultado.get('depois', 0)}", flush=True)
                print(f"   ├─ Novas: +{resultado.get('novas', 0)}", flush=True)
                print(f"   └─ {resultado.get('msg', '')}", flush=True)
            else:
                print(f"   ❌ Scan falhou: {resultado.get('msg')}", flush=True)

        if chat_id and resultados_scan:
            try:
                texto = f"📤 *Upload concluído*\n\n"
                texto += f"📄 Arquivo: `{filename}`\n"
                texto += f"💾 Salvos: *{res['valid']}* | ❌ Falhas: *{res['invalid']}*\n\n"

                for servico, r in resultados_scan.items():
                    if r["ok"]:
                        novas = r.get("novas", 0)
                        emoji = "🟢" if novas > 0 else "⚪"
                        texto += f"{emoji} *{r['servico']}*\n"
                        texto += f"   Antes: {r.get('antes', 0)} → Depois: {r.get('depois', 0)}\n"
                        if novas > 0:
                            texto += f"   ✅ Novas: *+{novas}*\n"
                        texto += f"   {r.get('msg', '')}\n\n"
                    else:
                        texto += f"❌ *{servico}* — {r.get('msg')}\n\n"

                import asyncio
                from telegram import Bot

                async def enviar():
                    bot = Bot(token=os.getenv("BOT_TOKEN") or _get_token())
                    await bot.send_message(chat_id=chat_id, text=texto, parse_mode="Markdown")

                try:
                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    loop.run_until_complete(enviar())
                    loop.close()
                except Exception as e:
                    print(f"⚠️ Não enviei feedback: {e}", flush=True)

            except Exception as e:
                print(f"⚠️ Erro no feedback: {e}", flush=True)

        print(flush=True)


def _get_token():
    try:
        from config import BOT_TOKEN
        return BOT_TOKEN
    except Exception:
        return ""


def enqueue_file(content_bytes: bytes, filename: str, user_id: int, chat_id: int = None):
    global _worker_running

    with _queue_lock:
        _upload_queue.append({
            "content_bytes": content_bytes,
            "filename": filename,
            "user_id": user_id,
            "chat_id": chat_id,
        })

    with _worker_lock:
        if not _worker_running:
            _worker_running = True
            threading.Thread(target=_worker_loop, daemon=True).start()
            print(f"🚀 [UPLOADER] Worker iniciado (fila: {len(_upload_queue)})", flush=True)


# ============================================================
# HANDLER DO TELEGRAM
# ============================================================

async def handle_cookie_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or not update.message or not update.message.document:
        return

    if not is_dev(user.id):
        return

    doc = update.message.document
    filename = doc.file_name or f"upload_{uuid.uuid4().hex[:8]}.txt"

    if not filename.lower().endswith(EXTENSOES_PERMITIDAS):
        return

    try:
        tg_file = await context.bot.get_file(doc.file_id)
        content_bytes = bytes(await tg_file.download_as_bytearray())
    except Exception as e:
        log_error(f"Erro ao baixar {filename}: {e}")
        return

    enqueue_file(content_bytes, filename, user.id, chat_id=update.effective_chat.id)

    try:
        await update.message.reply_text(
            f"📥 Recebido: `{filename}`\n🔄 Salvando e validando...",
            parse_mode="Markdown",
        )
    except Exception:
        pass