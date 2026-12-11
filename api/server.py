# api/server.py
# ============================================================
# API HTTP para o cPanel / Site
# ============================================================
# Melhorias aplicadas:
#   - GET /api/disponibilidade?produto=X&validar=1 (validação real ao vivo)
#   - GET /api/disponibilidade-todos com cache em memória (20s)
#   - POST /api/comprar valida o cookie ao vivo antes de gerar PIX
#   - POST /api/confirmar assíncrono (background thread + polling /api/status)
#   - GET /api/status retorna motivo/erro quando falha
# ============================================================

import sys
from pathlib import Path
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import json
import time
import socketserver
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from datetime import datetime
from urllib.parse import urlparse, parse_qs

from config import API_HOST, API_PORT, PRODUTOS, get_nome_produto
from api.panel_routes import handle_panel_request, init_panel_tables

_LOGIN_RATE_LOCK = threading.Lock()
_LOGIN_RATE_LIMITS: dict = {}
_LOGIN_RATE_WINDOW_SEC = 15 * 60
_LOGIN_RATE_LOCK_SEC = 10 * 60
_LOGIN_MAX_FAILURES = 5


def _site_login_rate_check(keys: list) -> tuple:
    now = time.time()
    max_retry = 0.0
    with _LOGIN_RATE_LOCK:
        for k in [
            rk for rk, rv in _LOGIN_RATE_LIMITS.items()
            if rv["locked_until"] < now and (now - rv["window_start"]) > _LOGIN_RATE_WINDOW_SEC
        ]:
            del _LOGIN_RATE_LIMITS[k]
        for key in keys:
            b = _LOGIN_RATE_LIMITS.get(key)
            if b and b["locked_until"] > now:
                max_retry = max(max_retry, b["locked_until"] - now)
    return (max_retry > 0, int(max_retry + 0.999) if max_retry > 0 else 0)


def _site_login_record_failure(keys: list) -> tuple:
    now = time.time()
    locked = False
    remaining = _LOGIN_MAX_FAILURES
    retry_sec = 0
    with _LOGIN_RATE_LOCK:
        for key in keys:
            ex = _LOGIN_RATE_LIMITS.get(key)
            if not ex or (ex["locked_until"] <= now and (now - ex["window_start"]) > _LOGIN_RATE_WINDOW_SEC):
                b = {"failures": 1, "window_start": now, "locked_until": 0.0}
            else:
                b = {"failures": ex["failures"] + 1, "window_start": ex["window_start"], "locked_until": ex["locked_until"]}
            if b["failures"] >= _LOGIN_MAX_FAILURES:
                b["locked_until"] = now + _LOGIN_RATE_LOCK_SEC
                locked = True
                retry_sec = max(retry_sec, _LOGIN_RATE_LOCK_SEC)
            remaining = min(remaining, max(0, _LOGIN_MAX_FAILURES - b["failures"]))
            _LOGIN_RATE_LIMITS[key] = b
    return locked, remaining, retry_sec


def _site_login_clear(keys: list) -> None:
    with _LOGIN_RATE_LOCK:
        for key in keys:
            _LOGIN_RATE_LIMITS.pop(key, None)


# ============================================================
# HELPERS DE ENCODING
# ============================================================
def _limpar_surrogates(obj):
    if isinstance(obj, str):
        try:
            return obj.encode("utf-8", "ignore").decode("utf-8")
        except Exception:
            return ""
    elif isinstance(obj, dict):
        return {k: _limpar_surrogates(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_limpar_surrogates(v) for v in obj]
    return obj


# ============================================================
# HELPERS HTTP
# ============================================================
def _json_ok(handler, dados: dict, http_code: int = 200):
    dados_limpos = _limpar_surrogates(dados)
    try:
        corpo = json.dumps(dados_limpos, ensure_ascii=False).encode("utf-8", "ignore")
    except Exception as e:
        print(f"❌ Erro ao gerar JSON: {e}", flush=True)
        corpo = json.dumps({"success": False, "error": "erro_encoding"}).encode("utf-8")

    handler.send_response(http_code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(corpo)))
    handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    handler.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
    handler.end_headers()
    handler.wfile.write(corpo)


def _json_erro(handler, mensagem: str, http_code: int = 400, **extra):
    dados = {"success": False, "error": mensagem}
    dados.update(extra)
    _json_ok(handler, dados, http_code)


def _ler_body(handler) -> dict:
    try:
        tamanho = int(handler.headers.get("Content-Length", 0))
        if tamanho == 0:
            return {}
        corpo = handler.rfile.read(tamanho).decode("utf-8")
        return json.loads(corpo)
    except Exception:
        return {}


def _get_token(handler) -> str:
    auth = handler.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    return ""


def _client_ip(handler) -> str:
    xff = handler.headers.get("X-Forwarded-For", "")
    if xff:
        return xff.split(",")[0].strip()
    return handler.client_address[0]


def _precisa_codigo(produto: str) -> bool:
    info = PRODUTOS.get(produto)
    if not info:
        return False
    return info["servico"] in ("hbo", "crunchyroll", "primevideo", "clarotv")


def _validar_codigo(produto: str, codigo: str) -> tuple:
    if not _precisa_codigo(produto):
        return True, "", None
    if not codigo or not str(codigo).strip():
        return False, "", "Código é obrigatório para este produto"
    codigo = str(codigo).strip().upper()
    codigo = codigo.replace(" ", "").replace("-", "").replace("_", "")
    if len(codigo) != 6:
        return False, "", "Código deve ter 6 caracteres"
    if not codigo.isalnum():
        return False, "", "Código deve ter apenas letras e números"
    return True, codigo, None


# ============================================================
# BLOQUEIO DE MENSALIDADE
# ============================================================
def _checar_mensalidade(revenda_id: int, handler) -> bool:
    try:
        from core import mensalidade_manager
        pode = mensalidade_manager.pode_vender(revenda_id)
        if pode.get("pode"):
            return True

        motivo = pode.get("motivo", "bloqueado")
        info = mensalidade_manager.get_info(revenda_id)

        if motivo == "mensalidade_vencida":
            total = mensalidade_manager.calcular_total_a_pagar(revenda_id)
            valor = total.get("total", 0) if total.get("ok") else 0
            _json_erro(
                handler,
                "mensalidade_vencida",
                403,
                msg="Sua mensalidade está vencida. Regularize no bot do Telegram.",
                vencimento=info.get("vencimento"),
                valor_devido=valor,
                valor_formatado=mensalidade_manager.formatar_moeda(valor),
            )
            return False

        _json_erro(handler, motivo, 403, msg="Vendas bloqueadas.")
        return False
    except Exception as e:
        print(f"⚠️ Erro ao checar mensalidade: {e}", flush=True)
        return True


# ============================================================
# NOTIFICAÇÃO TELEGRAM — REVENDA (ASSÍNCRONA)
# ============================================================
def _notificar_revenda(revenda_id: int, tipo: str, dados: dict):
    try:
        import urllib.request
        from config import BOT_TOKEN
        from core import database as db

        revenda = db.get_revenda_por_id(revenda_id)
        if not revenda or revenda.get("status") != "ativo":
            return

        chat_id = revenda.get("telegram_id")
        if not chat_id:
            return

        produto_nome = dados.get("produto_nome", "?")
        compra_uid = dados.get("compra_uid", "?")
        valor = dados.get("valor", 0)
        codigo = dados.get("codigo", "")
        pais = dados.get("pais", "")

        if tipo == "venda":
            linhas = [
                "🔔 *NOVA VENDA*",
                "",
                f"📦 Produto: *{produto_nome}*",
                f"💰 Valor: *R$ {valor:.2f}*".replace(".", ","),
                f"🆔 ID: `{compra_uid}`",
            ]
            if codigo:
                linhas.append(f"🔢 Código: `{codigo}`")
            if pais:
                linhas.append(f"🌍 País: {pais}")
            linhas.append("")
            linhas.append("✅ Ativação concluída com sucesso!")
        elif tipo == "reativacao":
            linhas = [
                "🔄 *REATIVAÇÃO*",
                "",
                f"📦 Produto: *{produto_nome}*",
                f"🆔 ID: `{compra_uid}`",
            ]
            if codigo:
                linhas.append(f"🔢 Novo código: `{codigo}`")
            if pais:
                linhas.append(f"🌍 País: {pais}")
            linhas.append("")
            linhas.append("✅ Conta reativada automaticamente pelo cliente")
        else:
            return

        texto = "\n".join(linhas)
        payload = json.dumps({
            "chat_id": chat_id,
            "text": texto,
            "parse_mode": "Markdown",
        }).encode("utf-8")

        req = urllib.request.Request(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            print(f"🔔 Notificação '{tipo}' enviada → revenda {revenda_id}", flush=True)

    except Exception as e:
        print(f"⚠️ Falha ao notificar revenda {revenda_id}: {e}", flush=True)


def _notificar_revenda_async(revenda_id: int, tipo: str, dados: dict):
    threading.Thread(
        target=_notificar_revenda,
        args=(revenda_id, tipo, dados),
        daemon=True,
    ).start()


# ============================================================
# PROCESSAMENTO EM BACKGROUND — ATIVAÇÃO DE COMPRA (/api/confirmar)
# ============================================================
def _processar_confirmacao_bg(compra_uid: str, client_ip: str = ""):
    from core import activation_manager
    from core import database as db

    compra = db.get_compra(compra_uid)
    if not compra:
        return

    print(f"🚀 [BG] Iniciando ativação da compra {compra_uid} ({compra['produto']})", flush=True)

    try:
        resultado = activation_manager.ativar(
            revenda_id=compra["revenda_id"],
            usuario_id=compra["usuario_id"],
            produto=compra["produto"],
            codigo=compra["codigo_cliente"],
            compra_uid=compra_uid,
        )
    except Exception as e:
        print(f"❌ [BG] Exceção na ativação {compra_uid}: {e}", flush=True)
        db.marcar_compra_falha(compra_uid, f"excecao: {str(e)[:80]}")
        db.add_log(
            acao="compra_falha",
            detalhes=f"{compra['produto']} | excecao: {str(e)[:60]}",
            revenda_id=compra["revenda_id"],
            usuario_id=compra["usuario_id"],
            ip=client_ip,
        )
        return

    if resultado.get("success"):
        print(f"✅ [BG] Compra {compra_uid} ativada ({resultado.get('tentativas', 1)} tent.)", flush=True)
        db.add_log(
            acao="compra_sucesso",
            detalhes=f"{compra['produto']} | {resultado.get('tentativas', 1)} tentativas",
            revenda_id=compra["revenda_id"],
            usuario_id=compra["usuario_id"],
            ip=client_ip,
        )
        _notificar_revenda_async(
            revenda_id=compra["revenda_id"],
            tipo="venda",
            dados={
                "produto_nome": get_nome_produto(compra["produto"]),
                "compra_uid": compra_uid,
                "valor": compra["valor_pago"],
                "codigo": compra["codigo_cliente"] or "",
                "pais": resultado.get("pais", "") or "",
            },
        )
    else:
        erro = resultado.get("error", "?")
        print(f"❌ [BG] Falha na compra {compra_uid}: {erro}", flush=True)
        db.add_log(
            acao="compra_falha",
            detalhes=f"{compra['produto']} | {erro}",
            revenda_id=compra["revenda_id"],
            usuario_id=compra["usuario_id"],
            ip=client_ip,
        )


# ============================================================
# PROCESSAMENTO EM BACKGROUND — REATIVAÇÃO (/api/suporte/auto)
# ============================================================
def _processar_reativacao_bg(uid: str, modo: str, novo_codigo: str, produto: str):
    from core import activation_manager
    from core import database as db

    print(f"   🔄 [BG] Iniciando reativação: modo={modo} codigo={novo_codigo}", flush=True)
    try:
        resultado = activation_manager.reativar(
            uid,
            modo=modo,
            novo_codigo=novo_codigo if modo == "nova_conta" else None,
        )

        if not resultado.get("success"):
            erro = resultado.get("error", "desconhecido")
            print(f"   ❌ [BG] Falha na reativação: {erro}", flush=True)
            db.atualizar_compra(uid, status_ativacao="falha")
            compra = db.get_compra(uid)
            if compra:
                db.add_log(
                    acao="suporte_auto_falha",
                    detalhes=f"{produto} | {uid} | {erro}",
                    revenda_id=compra["revenda_id"],
                    usuario_id=compra["usuario_id"],
                )
            return

        print(f"   ✅ [BG] Reativado com sucesso: {resultado.get('conta_usada')}", flush=True)
        dados_engine = resultado.get("dados_engine", {}) or {}
        compra = db.get_compra(uid)
        is_netflix = produto.startswith("netflix")

        if compra:
            db.add_log(
                acao="suporte_auto_reativado",
                detalhes=f"{produto} | {uid} | {modo} | {resultado.get('conta_usada')}",
                revenda_id=compra["revenda_id"],
                usuario_id=compra["usuario_id"],
            )
            _notificar_revenda_async(
                revenda_id=compra["revenda_id"],
                tipo="reativacao",
                dados={
                    "produto_nome": get_nome_produto(produto),
                    "compra_uid": uid,
                    "valor": 0,
                    "codigo": novo_codigo if not is_netflix else "",
                    "pais": resultado.get("pais", "") or dados_engine.get("country", "") or "",
                },
            )

    except Exception as e:
        print(f"   ❌ [BG] Exceção na reativação: {e}", flush=True)
        db.atualizar_compra(uid, status_ativacao="falha")


# ============================================================
# HANDLER
# ============================================================
class APIHandler(BaseHTTPRequestHandler):
    timeout = 300

    def log_message(self, fmt, *args):
        agora = datetime.now().strftime("%H:%M:%S")
        print(f"[API {agora}] {self.client_address[0]} → {fmt % args}", flush=True)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, x-api-key")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        rota = parsed.path
        query = parse_qs(parsed.query)

        try:
            if handle_panel_request(self, "GET", rota, query):
                return
            if rota == "/api/health":
                return self._health()
            if rota == "/api/revenda":
                return self._revenda(query)
            if rota == "/api/produtos":
                return self._produtos(query)
            if rota == "/api/disponibilidade":
                return self._disponibilidade(query)
            if rota == "/api/disponibilidade-todos":
                return self._disponibilidade_todos(query)
            if rota == "/api/minhas-contas":
                return self._minhas_contas()
            if rota == "/api/saldo":
                return self._saldo()
            if rota == "/api/compras":
                return self._compras()
            if rota == "/api/status":
                return self._status(query)
            if rota == "/api/pix_status":
                return self._pix_status(query)
            if rota == "/api/mensalidade/status":
                return self._mensalidade_status(query)
            return _json_erro(self, "rota_nao_encontrada", 404, rota=rota)
        except Exception as e:
            print(f"❌ Erro GET {rota}: {e}", flush=True)
            import traceback
            traceback.print_exc()
            return _json_erro(self, f"erro_interno: {str(e)[:100]}", 500)

    def do_POST(self):
        parsed = urlparse(self.path)
        rota = parsed.path
        query = parse_qs(parsed.query)

        try:
            if handle_panel_request(self, "POST", rota, query):
                return
            if rota == "/api/cadastro":
                return self._cadastro()
            if rota == "/api/login":
                return self._login()
            if rota == "/api/logout":
                return self._logout()
            if rota == "/api/comprar":
                return self._comprar()
            if rota == "/api/confirmar":
                return self._confirmar()
            if rota == "/api/suporte/auto":
                return self._suporte_auto()
            return _json_erro(self, "rota_nao_encontrada", 404, rota=rota)
        except Exception as e:
            print(f"❌ Erro POST {rota}: {e}", flush=True)
            import traceback
            traceback.print_exc()
            return _json_erro(self, f"erro_interno: {str(e)[:100]}", 500)

    def do_PUT(self):
        parsed = urlparse(self.path)
        rota = parsed.path
        query = parse_qs(parsed.query)

        try:
            if handle_panel_request(self, "PUT", rota, query):
                return
            return _json_erro(self, "rota_nao_encontrada", 404, rota=rota)
        except Exception as e:
            print(f"❌ Erro PUT {rota}: {e}", flush=True)
            import traceback
            traceback.print_exc()
            return _json_erro(self, f"erro_interno: {str(e)[:100]}", 500)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        rota = parsed.path
        query = parse_qs(parsed.query)

        try:
            if handle_panel_request(self, "DELETE", rota, query):
                return
            return _json_erro(self, "rota_nao_encontrada", 404, rota=rota)
        except Exception as e:
            print(f"❌ Erro DELETE {rota}: {e}", flush=True)
            import traceback
            traceback.print_exc()
            return _json_erro(self, f"erro_interno: {str(e)[:100]}", 500)

    # ============================================================
    # GET HANDLERS
    # ============================================================
    def _health(self):
        _json_ok(self, {
            "success": True,
            "status": "ok",
            "timestamp": datetime.now().isoformat(),
        })

    def _revenda(self, query):
        from core import database as db
        slug = (query.get("slug") or [""])[0].strip().lower()
        if not slug:
            return _json_erro(self, "slug_obrigatorio")
        revenda = db.get_revenda_por_slug(slug)
        if not revenda:
            return _json_erro(self, "revenda_nao_encontrada", 404)
        if revenda["status"] != "ativo":
            return _json_erro(self, "revenda_suspensa", 403)

        try:
            from core import mensalidade_manager
            info_mens = mensalidade_manager.get_info(revenda["id"])
            mens_info = {
                "status": info_mens.get("status"),
                "vencida": info_mens.get("vencida", False),
                "dias_restantes": info_mens.get("dias_restantes"),
            } if info_mens.get("ok") else None
        except Exception:
            mens_info = None

        _json_ok(self, {
            "success": True,
            "revenda": {
                "slug": revenda["slug"],
                "nome": revenda["nome"],
                "status": revenda["status"],
                "link_suporte": revenda.get("link_suporte"),
                "link_grupo": revenda.get("link_grupo"),
                "mensalidade": mens_info,
            },
        })

    def _produtos(self, query):
        from core import database as db
        from core import price_manager
        slug = (query.get("slug") or [""])[0].strip().lower()
        if not slug:
            return _json_erro(self, "slug_obrigatorio")
        revenda = db.get_revenda_por_slug(slug)
        if not revenda:
            return _json_erro(self, "revenda_nao_encontrada", 404)
        if revenda["status"] != "ativo":
            return _json_erro(self, "revenda_suspensa", 403)

        grupos = price_manager.listar_precos_por_servico(revenda["id"])
        produtos_lista = []
        for servico, itens in grupos.items():
            for item in itens:
                produtos_lista.append({
                    "id": item["produto"],
                    "nome": item["nome"],
                    "servico": servico,
                    "preco": item["venda"],
                    "preco_formatado": f"R$ {item['venda']:.2f}".replace(".", ","),
                })

        _json_ok(self, {
            "success": True,
            "revenda": {"slug": revenda["slug"], "nome": revenda["nome"]},
            "produtos": produtos_lista,
        })

    def _disponibilidade(self, query):
        from core import activation_manager
        import re as _re

        produto = (query.get("produto") or [""])[0].strip().lower()
        validar_raw = (query.get("validar") or ["0"])[0].strip().lower()
        validar_real = validar_raw in ("1", "true", "sim", "yes")

        if not produto:
            return _json_erro(self, "produto_obrigatorio")
        if produto not in PRODUTOS:
            return _json_erro(self, "produto_invalido", 400)

        try:
            disp = activation_manager.verificar_disponibilidade(produto, validar_real=validar_real)
        except Exception as e:
            print(f"❌ Erro ao verificar disponibilidade: {e}", flush=True)
            return _json_erro(self, f"erro_interno: {str(e)[:80]}", 500)

        msg = disp.get("mensagem", "") or ""
        qtd = disp.get("quantidade")
        if qtd is None:
            qtd = 0
            m = _re.search(r"(\d+)\s+contas?", msg)
            if m:
                qtd = int(m.group(1))

        _json_ok(self, {
            "success": True,
            "produto": produto,
            "produto_nome": get_nome_produto(produto),
            "disponivel": bool(disp.get("disponivel", False)),
            "quantidade": int(qtd),
            "mensagem": msg,
            "motivo": disp.get("motivo", ""),
            "validado": bool(disp.get("validado", False)),
        })

    def _disponibilidade_todos(self, query=None):
        from core import activation_manager
        forcar = False
        if query:
            f_raw = (query.get("forcar") or ["0"])[0].strip().lower()
            forcar = f_raw in ("1", "true", "sim")
        try:
            resultado = activation_manager.verificar_disponibilidade_todos(forcar=forcar)
            _json_ok(self, {
                "success": True,
                "produtos": resultado,
            })
        except Exception as e:
            print(f"❌ Erro disponibilidade-todos: {e}", flush=True)
            return _json_erro(self, f"erro_interno: {str(e)[:80]}", 500)

    def _minhas_contas(self):
        from core import database as db
        token = _get_token(self)
        sessao = db.validar_sessao(token)
        if not sessao:
            return _json_erro(self, "nao_autorizado", 401)
        try:
            compras = db.listar_compras_usuario(sessao["usuario_id"], limite=100)
            compras_filtradas = []
            for c in compras:
                pay_id = c.get("payment_id") or ""
                status_pag = c.get("status_pagamento")
                if pay_id.startswith("reac_") or pay_id.startswith("manual_"):
                    continue
                if status_pag != "paid":
                    continue
                compras_filtradas.append(c)

            lista = []
            for c in compras_filtradas:
                try:
                    uid = c["compra_uid"]
                    pode = db.pode_reativar(uid)
                    exp_raw = c.get("data_expiracao_re")
                    dias_restantes = None
                    if exp_raw:
                        try:
                            exp_dt = datetime.fromisoformat(exp_raw)
                            diff = (exp_dt - datetime.now()).days
                            dias_restantes = max(0, diff)
                        except Exception:
                            pass
                    resultado_json = {}
                    if c.get("resultado_json"):
                        try:
                            resultado_json = json.loads(c["resultado_json"])
                        except Exception:
                            pass
                    item = {
                        "uid": uid,
                        "produto": c["produto"],
                        "produto_nome": get_nome_produto(c["produto"]),
                        "valor": c["valor_pago"],
                        "valor_formatado": f"R$ {c['valor_pago']:.2f}".replace(".", ","),
                        "status_pagamento": c["status_pagamento"],
                        "status_ativacao": c["status_ativacao"],
                        "codigo": c["codigo_cliente"],
                        "pais": c["pais"],
                        "criado_em": c["criado_em"],
                        "ativado_em": c.get("ativado_em"),
                        "dias_garantia": dias_restantes,
                        "pode_reativar": pode.get("pode", False),
                        "reativacoes_restantes": pode.get("restantes", 0),
                        "phone_link": resultado_json.get("phone_link"),
                        "tv_link": resultado_json.get("tv_link"),
                        "expires": resultado_json.get("expires"),
                    }
                    lista.append(item)
                except Exception as e:
                    print(f"⚠️ Erro processando compra {c.get('compra_uid')}: {e}", flush=True)
                    continue
            _json_ok(self, {"success": True, "compras": lista, "total": len(lista)})
        except Exception as e:
            print(f"❌ Erro _minhas_contas: {e}", flush=True)
            _json_erro(self, "erro_interno", 500)

    def _saldo(self):
        from core import database as db
        token = _get_token(self)
        sessao = db.validar_sessao(token)
        if not sessao:
            return _json_erro(self, "nao_autorizado", 401)
        user = db.get_usuario(sessao["usuario_id"])
        if not user:
            return _json_erro(self, "usuario_nao_encontrado", 404)
        compras = db.listar_compras_usuario(user["id"], limite=20)
        compras_formatadas = []
        for c in compras:
            pay_id = c.get("payment_id") or ""
            status_pag = c.get("status_pagamento")
            if pay_id.startswith("reac_") or pay_id.startswith("manual_"):
                continue
            if status_pag != "paid":
                continue
            compras_formatadas.append({
                "uid": c["compra_uid"],
                "produto": c["produto"],
                "produto_nome": get_nome_produto(c["produto"]),
                "valor": c["valor_pago"],
                "valor_formatado": f"R$ {c['valor_pago']:.2f}".replace(".", ","),
                "status_pagamento": c["status_pagamento"],
                "status_ativacao": c["status_ativacao"],
                "codigo": c["codigo_cliente"],
                "pais": c["pais"],
                "criado_em": c["criado_em"],
                "pode_reativar": db.pode_reativar(c["compra_uid"]).get("pode", False),
            })
        _json_ok(self, {
            "success": True,
            "usuario": {
                "id": user["id"],
                "username": user["username"],
                "saldo": user["saldo"],
                "saldo_formatado": f"R$ {user['saldo']:.2f}".replace(".", ","),
            },
            "compras": compras_formatadas,
        })

    def _compras(self):
        from core import database as db
        token = _get_token(self)
        sessao = db.validar_sessao(token)
        if not sessao:
            return _json_erro(self, "nao_autorizado", 401)
        compras = db.listar_compras_usuario(sessao["usuario_id"], limite=50)
        lista = []
        for c in compras:
            pay_id = c.get("payment_id") or ""
            status_pag = c.get("status_pagamento")
            if pay_id.startswith("reac_") or pay_id.startswith("manual_"):
                continue
            if status_pag != "paid":
                continue
            lista.append({
                "uid": c["compra_uid"],
                "produto": c["produto"],
                "produto_nome": get_nome_produto(c["produto"]),
                "valor": c["valor_pago"],
                "valor_formatado": f"R$ {c['valor_pago']:.2f}".replace(".", ","),
                "status_pagamento": c["status_pagamento"],
                "status_ativacao": c["status_ativacao"],
                "codigo": c["codigo_cliente"],
                "pais": c["pais"],
                "criado_em": c["criado_em"],
                "pode_reativar": db.pode_reativar(c["compra_uid"]).get("pode", False),
            })
        _json_ok(self, {"success": True, "compras": lista})

    def _status(self, query):
        from core import database as db
        uid = (query.get("uid") or [""])[0].strip()
        if not uid:
            return _json_erro(self, "uid_obrigatorio")
        compra = db.get_compra(uid)
        if not compra:
            return _json_erro(self, "compra_nao_encontrada", 404)

        resultado_json = {}
        if compra.get("resultado_json"):
            try:
                resultado_json = json.loads(compra["resultado_json"])
            except Exception:
                pass

        _json_ok(self, {
            "success": True,
            "compra": {
                "uid": compra["compra_uid"],
                "produto": compra["produto"],
                "produto_nome": get_nome_produto(compra["produto"]),
                "status_pagamento": compra["status_pagamento"],
                "status_ativacao": compra["status_ativacao"],
                "codigo": compra["codigo_cliente"],
                "pais": compra["pais"],
                "valor": compra["valor_pago"],
                "phone_link": resultado_json.get("phone_link"),
                "tv_link": resultado_json.get("tv_link"),
                "expires": resultado_json.get("expires"),
                "perfil": resultado_json.get("perfil"),
                "motivo": resultado_json.get("motivo") or resultado_json.get("erro"),
            },
        })

    def _pix_status(self, query):
        from core import database as db
        from core import payment_manager
        uid = (query.get("uid") or [""])[0].strip()
        if not uid:
            return _json_erro(self, "uid_obrigatorio")
        compra = db.get_compra(uid)
        if not compra:
            return _json_erro(self, "compra_nao_encontrada", 404)
        if not compra["payment_id"]:
            return _json_erro(self, "sem_payment_id")

        check = payment_manager.verificar_pagamento(
            compra["revenda_id"],
            compra["payment_id"],
        )
        _json_ok(self, {
            "success": True,
            "status": check.get("status", "unknown"),
            "raw": check.get("estado_raw", ""),
        })

    def _mensalidade_status(self, query):
        from core import database as db
        from core import mensalidade_manager

        slug = (query.get("slug") or [""])[0].strip().lower()
        if not slug:
            return _json_erro(self, "slug_obrigatorio")
        revenda = db.get_revenda_por_slug(slug)
        if not revenda:
            return _json_erro(self, "revenda_nao_encontrada", 404)

        info = mensalidade_manager.get_info(revenda["id"])
        if not info.get("ok"):
            return _json_erro(self, "erro_obter_mensalidade", 500)

        total = mensalidade_manager.calcular_total_a_pagar(revenda["id"])
        pode = mensalidade_manager.pode_vender(revenda["id"])

        _json_ok(self, {
            "success": True,
            "slug": slug,
            "status": info.get("status"),
            "vencida": info.get("vencida", False),
            "vencimento": info.get("vencimento"),
            "dias_restantes": info.get("dias_restantes"),
            "valor_mensalidade": info.get("valor", 0),
            "total_a_pagar": total.get("total", 0) if total.get("ok") else 0,
            "pode_vender": pode.get("pode", False),
            "motivo_bloqueio": pode.get("motivo") if not pode.get("pode") else None,
        })

    # ============================================================
    # POST HANDLERS
    # ============================================================
    def _cadastro(self):
        from core import database as db
        dados = _ler_body(self)
        slug = (dados.get("slug") or "").strip().lower()
        username = (dados.get("username") or "").strip()
        senha = dados.get("senha") or ""
        email = (dados.get("email") or "").strip() or None

        if not slug or not username or not senha:
            return _json_erro(self, "campos_obrigatorios: slug, username, senha")
        if len(username) < 3 or len(username) > 30:
            return _json_erro(self, "username_invalido", 400, msg="Username deve ter 3-30 caracteres")
        if len(senha) < 4:
            return _json_erro(self, "senha_curta", 400, msg="Senha deve ter no mínimo 4 caracteres")

        revenda = db.get_revenda_por_slug(slug)
        if not revenda:
            return _json_erro(self, "revenda_nao_encontrada", 404)
        if revenda["status"] != "ativo":
            return _json_erro(self, "revenda_suspensa", 403)

        uid = db.criar_usuario(
            username=username, senha=senha,
            revenda_id=revenda["id"], email=email,
        )
        if not uid:
            return _json_erro(self, "username_em_uso", 400, msg="Esse username já existe nesta revenda")

        token = db.criar_sessao(uid)
        db.add_log(acao="cadastro_site", detalhes=f"{username} em {slug}",
                   revenda_id=revenda["id"], usuario_id=uid, ip=_client_ip(self))

        _json_ok(self, {
            "success": True,
            "token": token,
            "usuario": {"id": uid, "username": username, "saldo": 0.0},
            "revenda": {"slug": revenda["slug"], "nome": revenda["nome"]},
        })

    def _login(self):
        from core import database as db
        ip = _client_ip(self)
        dados = _ler_body(self)
        slug = (dados.get("slug") or "").strip().lower()
        username = (dados.get("username") or "").strip()
        senha = dados.get("senha") or ""

        if not slug or not username or not senha:
            return _json_erro(self, "campos_obrigatorios: slug, username, senha")

        rate_keys = [f"site:ip:{ip}", f"site:user:{ip}:{slug}:{username.lower()}"]
        blocked, retry_sec = _site_login_rate_check(rate_keys)
        if blocked:
            mins = max(1, (retry_sec + 59) // 60)
            return _json_erro(
                self,
                "muitas_tentativas",
                429,
                msg=f"Muitas tentativas inválidas. Aguarde cerca de {mins} min e tente novamente.",
                retry_after=retry_sec,
            )

        revenda = db.get_revenda_por_slug(slug)
        if not revenda:
            return _json_erro(self, "revenda_nao_encontrada", 404)
        if revenda["status"] != "ativo":
            return _json_erro(self, "revenda_suspensa", 403)

        user = db.autenticar_usuario(username, senha, revenda_id=revenda["id"])
        if not user:
            locked, remaining, lock_sec = _site_login_record_failure(rate_keys)
            if locked:
                db.add_log(acao="login_site_bloqueado", detalhes=f"{username} em {slug}", revenda_id=revenda["id"], ip=ip)
                mins = max(1, (lock_sec + 59) // 60)
                return _json_erro(
                    self,
                    "muitas_tentativas",
                    429,
                    msg=f"Muitas tentativas inválidas. Acesso bloqueado temporariamente por {mins} min.",
                    retry_after=lock_sec,
                )
            return _json_erro(
                self,
                "credenciais_invalidas",
                401,
                msg=f"Usuário ou senha incorretos. Restam {remaining} tentativa(s).",
            )

        _site_login_clear(rate_keys)
        token = db.criar_sessao(user["id"])
        _json_ok(self, {
            "success": True,
            "token": token,
            "usuario": {
                "id": user["id"],
                "username": user["username"],
                "saldo": user["saldo"],
                "saldo_formatado": f"R$ {user['saldo']:.2f}".replace(".", ","),
            },
            "revenda": {"slug": revenda["slug"], "nome": revenda["nome"]},
        })

    def _logout(self):
        from core import database as db
        token = _get_token(self)
        if token:
            db.deletar_sessao(token)
        _json_ok(self, {"success": True})

    def _comprar(self):
        from core import database as db
        from core import price_manager
        from core import payment_manager
        from core import activation_manager

        token = _get_token(self)
        sessao = db.validar_sessao(token)
        if not sessao:
            return _json_erro(self, "nao_autorizado", 401)

        dados = _ler_body(self)
        produto = (dados.get("produto") or "").strip().lower()

        if not produto:
            return _json_erro(self, "produto_obrigatorio")
        if produto not in PRODUTOS:
            return _json_erro(self, "produto_invalido", 400, produtos=list(PRODUTOS.keys()))

        user = db.get_usuario(sessao["usuario_id"])
        if not user:
            return _json_erro(self, "usuario_nao_encontrado", 404)

        revenda = db.get_revenda_por_id(user["revenda_id"])
        if not revenda or revenda["status"] != "ativo":
            return _json_erro(self, "revenda_inativa", 403)

        if not _checar_mensalidade(revenda["id"], self):
            return

        print(f"🔍 Validando conta ao vivo antes de gerar PIX: {produto}", flush=True)
        disp = activation_manager.verificar_disponibilidade(produto, validar_real=True)
        if not disp["disponivel"]:
            print(f"⚠️ Produto indisponível após validação: {disp.get('motivo')}", flush=True)
            return _json_erro(
                self, "produto_indisponivel", 503,
                msg=disp.get("mensagem", "Sem contas ativas no momento"),
                motivo=disp.get("motivo", "sem_contas"),
            )
        print(f"✅ Conta validada e disponível: {disp.get('mensagem')}", flush=True)

        preco = price_manager.get_preco_completo(revenda["id"], produto)
        valor = preco["venda"]
        custo = preco["custo"]

        if valor <= 0:
            return _json_erro(self, "preco_invalido")

        compra_uid = db.criar_compra(
            revenda_id=revenda["id"],
            produto=produto,
            valor_pago=valor,
            custo=custo,
            usuario_id=user["id"],
            codigo_cliente=None,
        )
        if not compra_uid:
            return _json_erro(self, "erro_criar_compra", 500)

        pix = payment_manager.criar_pagamento(
            revenda_id=revenda["id"],
            valor=valor,
            descricao=f"{get_nome_produto(produto)} - {compra_uid}",
            transaction_id=f"tx_{compra_uid}",
        )
        if not pix["success"]:
            db.marcar_compra_falha(compra_uid, f"pix: {pix.get('error')}")
            return _json_erro(
                self, "erro_pix", 502,
                detalhe=pix.get("error"),
                msg="Não foi possível gerar o PIX. Tente novamente.",
            )

        db.atualizar_compra(compra_uid, payment_id=pix["transaction_id"])
        qr_url = payment_manager.montar_url_qrcode(pix["pix_code"])

        _json_ok(self, {
            "success": True,
            "compra_uid": compra_uid,
            "produto": produto,
            "produto_nome": get_nome_produto(produto),
            "valor": valor,
            "valor_formatado": f"R$ {valor:.2f}".replace(".", ","),
            "pix_code": pix["pix_code"],
            "qr_url": qr_url,
            "precisa_codigo": _precisa_codigo(produto),
        })

    def _confirmar(self):
        from core import database as db
        from core import payment_manager

        token = _get_token(self)
        sessao = db.validar_sessao(token)
        if not sessao:
            return _json_erro(self, "nao_autorizado", 401)

        dados = _ler_body(self)
        compra_uid = (dados.get("compra_uid") or "").strip()
        codigo = (dados.get("codigo") or "").strip()

        if not compra_uid:
            return _json_erro(self, "compra_uid_obrigatorio")

        compra = db.get_compra(compra_uid)
        if not compra:
            return _json_erro(self, "compra_nao_encontrada", 404)
        if compra["usuario_id"] != sessao["usuario_id"]:
            return _json_erro(self, "compra_de_outro_usuario", 403)

        if compra["status_ativacao"] == "ativa":
            resultado_json = {}
            try:
                if compra.get("resultado_json"):
                    resultado_json = json.loads(compra["resultado_json"])
            except Exception:
                pass
            resposta = {
                "success": True,
                "ja_ativado": True,
                "message": "Essa compra já foi ativada.",
                "compra_uid": compra_uid,
                "produto": compra["produto"],
                "produto_nome": get_nome_produto(compra["produto"]),
                "codigo": compra["codigo_cliente"],
                "pais": compra["pais"],
                "conta_usada": compra["conta_usada"],
            }
            if compra["produto"].startswith("netflix"):
                resposta["phone_link"] = resultado_json.get("phone_link")
                resposta["tv_link"] = resultado_json.get("tv_link")
                resposta["expires"] = resultado_json.get("expires")
                resposta["perfil"] = resultado_json.get("perfil")
            return _json_ok(self, resposta)

        if compra["status_ativacao"] == "processando":
            return _json_erro(
                self, "ativacao_em_andamento", 409,
                msg="Essa compra já está sendo ativada. Aguarde.",
                status="processando",
                compra_uid=compra_uid,
            )

        ok, codigo_limpo, msg_erro = _validar_codigo(compra["produto"], codigo)
        if not ok:
            return _json_erro(self, "codigo_invalido", 400, msg=msg_erro)

        if codigo_limpo:
            db.atualizar_compra(compra_uid, codigo_cliente=codigo_limpo)
            compra["codigo_cliente"] = codigo_limpo

        if not compra["payment_id"]:
            return _json_erro(
                self, "sem_payment_id", 400,
                msg="Compra não tem ID de pagamento. Gere um novo PIX.",
            )

        check = payment_manager.verificar_pagamento(
            compra["revenda_id"],
            compra["payment_id"],
        )
        if not check.get("success"):
            return _json_erro(self, "erro_consultar_pix", 502, detalhe=check.get("error"))

        status_pix = check.get("status")
        if status_pix == "pending":
            return _json_erro(
                self, "pagamento_pendente", 402,
                msg="Pagamento ainda não confirmado. Aguarde 1-2 minutos.",
            )
        if status_pix == "failed":
            return _json_erro(self, "pagamento_falhou", 402, msg="Pagamento não foi concluído.")
        if status_pix == "canceled":
            return _json_erro(self, "pagamento_cancelado", 402)
        if status_pix != "paid":
            return _json_erro(self, "pagamento_nao_confirmado", 402)

        compra_fresca = db.get_compra(compra_uid)
        if not compra_fresca:
            return _json_erro(self, "compra_nao_encontrada", 404)

        if compra_fresca["status_ativacao"] in ("ativa", "processando"):
            if compra_fresca["status_ativacao"] == "ativa":
                return _json_ok(self, {
                    "success": True,
                    "ja_ativado": True,
                    "message": "Essa compra já foi ativada.",
                    "produto_nome": get_nome_produto(compra_fresca["produto"]),
                    "codigo": compra_fresca["codigo_cliente"],
                    "pais": compra_fresca["pais"],
                })
            return _json_erro(
                self, "ativacao_em_andamento", 409,
                msg="Essa compra já está sendo ativada.",
                status="processando",
                compra_uid=compra_uid,
            )

        # Marca como paga + processando e dispara ativação assíncrona em background
        db.atualizar_compra(compra_uid, status_ativacao="processando")
        db.marcar_compra_paga(compra_uid, compra["payment_id"])
        print(f"🔒 Compra {compra_uid} → PROCESSANDO (async)", flush=True)

        ip_cliente = _client_ip(self)
        threading.Thread(
            target=_processar_confirmacao_bg,
            args=(compra_uid, ip_cliente),
            daemon=True,
        ).start()

        return _json_ok(self, {
            "success": True,
            "status": "processando",
            "compra_uid": compra_uid,
            "produto": compra["produto"],
            "produto_nome": get_nome_produto(compra["produto"]),
            "codigo": compra["codigo_cliente"],
            "msg": "Pagamento confirmado! Ativando sua assinatura em segundo plano...",
        })

    # ============================================================
    # SUPORTE AUTOMÁTICO
    # ============================================================
    def _suporte_auto(self):
        from core import database as db

        dados = _ler_body(self)
        uid = (dados.get("uid") or "").strip()
        codigo = (dados.get("codigo") or "").strip()

        if not uid:
            return _json_erro(self, "uid_obrigatorio")

        compra = db.get_compra(uid)
        if not compra:
            return _json_erro(self, "compra_nao_encontrada", 404)

        produto = compra["produto"]
        produto_nome = get_nome_produto(produto)
        is_netflix = produto.startswith("netflix")

        print(f"🔧 Suporte auto: uid={uid} produto={produto}", flush=True)

        if compra["status_ativacao"] == "processando":
            return _json_erro(
                self, "ativacao_em_andamento", 409,
                msg="Sua conta já está sendo processada. Aguarde 1 minuto e atualize a página.",
            )

        conta_online = False
        check_info = {}
        try:
            from core.verificador_contas import verificar_conta_da_compra
            check_info = verificar_conta_da_compra(uid)
            conta_online = bool(check_info.get("ok") and check_info.get("ativa"))
            print(f"   Conta online: {conta_online} | {check_info.get('motivo', '')}", flush=True)
        except Exception as e:
            print(f"   ⚠️ Erro verificando: {e}", flush=True)
            check_info = {"motivo": f"erro_verificar: {str(e)[:80]}"}

        if conta_online:
            db.add_log(
                acao="suporte_auto_online",
                detalhes=f"{produto} | {uid}",
                revenda_id=compra["revenda_id"],
                usuario_id=compra["usuario_id"],
                ip=_client_ip(self),
            )
            return _json_ok(self, {
                "success": True,
                "status": "online",
                "produto": produto,
                "produto_nome": produto_nome,
                "conta": check_info.get("conta") or compra.get("conta_usada") or "",
                "email": check_info.get("email") or compra.get("email_conta") or "",
                "pais": check_info.get("pais") or compra.get("pais") or "",
                "plan": check_info.get("plan") or "",
            })

        pode = db.pode_reativar(uid)
        if not pode.get("pode"):
            return _json_erro(
                self, "sem_reativacoes", 403,
                status="sem_reativacoes",
                produto=produto,
                produto_nome=produto_nome,
                motivo=pode.get("motivo", "Você já usou todas as reativações."),
                restantes=pode.get("restantes", 0),
            )

        is_falha_paga = pode.get("is_falha_paga", False)

        if is_falha_paga or not is_netflix:
            if not is_netflix:
                if not codigo:
                    return _json_erro(self, "codigo_obrigatorio", 400, msg="Digite o código da TV pra ativar.")
                ok, codigo_limpo, msg_erro = _validar_codigo(produto, codigo)
                if not ok:
                    return _json_erro(self, "codigo_invalido", 400, msg=msg_erro)
                modo = "nova_conta"
                novo_codigo = codigo_limpo
            else:
                modo = "reenvio"
                novo_codigo = ""
        else:
            modo = "reenvio"
            novo_codigo = ""

        db.atualizar_compra(uid, status_ativacao="processando")
        print(f"   🚀 [BG] Enviando para background: modo={modo} codigo={novo_codigo}", flush=True)

        threading.Thread(
            target=_processar_reativacao_bg,
            args=(uid, modo, novo_codigo, produto),
            daemon=True,
        ).start()

        return _json_ok(self, {
            "success": True,
            "status": "processando",
            "produto": produto,
            "produto_nome": produto_nome,
            "msg": "Reativação iniciada! Aguarde cerca de 1 minuto e atualize a página.",
        })


# ============================================================
# SERVIDOR THREAD-SAFE
# ============================================================
class ThreadedHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


# ============================================================
# START
# ============================================================
def start_api_server():
    try:
        init_panel_tables()
    except Exception as e:
        print(f"⚠️ Aviso init_panel_tables: {e}", flush=True)
    print()
    print("=" * 64)
    print("  🌐 API HTTP — RevendaBot")
    print("=" * 64)
    print(f"  Host : {API_HOST}")
    print(f"  Porta: {API_PORT}")
    print(f"  URL  : http://{API_HOST}:{API_PORT}")
    print()

    servidor = ThreadedHTTPServer((API_HOST, API_PORT), APIHandler)
    print("✅ API rodando!\n", flush=True)

    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\n🛑 API encerrada.")
        servidor.shutdown()


def start_api_server_thread():
    def _run():
        try:
            start_api_server()
        except Exception as e:
            print(f"❌ Erro na API: {e}", flush=True)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t


if __name__ == "__main__":
    start_api_server()