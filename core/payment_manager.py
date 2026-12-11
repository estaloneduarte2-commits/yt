# core/payment_manager.py
# ============================================================
# Wrapper de pagamentos — despacha pro módulo configurado
# ============================================================
# ⚠️ ESTE ARQUIVO SUBSTITUI O ATUAL.
#
# A API pública é IDÊNTICA à versão anterior:
#   criar_pagamento(revenda_id, valor, descricao, ...)
#   verificar_pagamento(revenda_id, transaction_id)
#   testar_credenciais(ci, cs)          <- mantida por compat
#   invalidar_cache(revenda_id)
#   montar_url_qrcode(pix_code)
#   mascarar_credenciais(ci)
#   formatar_pix(pix_code)
#   status_revenda(revenda_id)
#
# Assim nada em api/server.py, handlers/revenda_handlers.py
# ou handlers/dev_handlers.py precisa mudar.
#
# A diferença: internamente, resolve o MÓDULO da revenda
# (mistic/stripe) e delega pra ele.
#
# ⚠️ Imports de core.database são feitos DENTRO das funções
#    pra evitar import circular.
# ============================================================

import json
import time
from typing import Optional, Dict
from urllib.parse import quote

from config import MISTIC_CI_FALLBACK, MISTIC_CS_FALLBACK

from payment import get_module, DEFAULT_MODULE


# ============================================================
# CACHE DE CONFIGURAÇÃO (módulo + credenciais)
# ============================================================

_CONFIG_CACHE: Dict[int, Dict] = {}
_CACHE_TTL = 300  # 5 minutos


def _resolver_config(revenda_id: int) -> Optional[Dict]:
    """
    Retorna {"module": <PaymentModule>, "module_name": str, "creds": dict}
    pra revenda. Fallback legado: se não tem payment_creds_json, usa
    mistic_ci/mistic_cs da tabela (ou os fallbacks globais do config).
    """
    from core import database as db

    agora = time.time()
    cached = _CONFIG_CACHE.get(revenda_id)
    if cached and (agora - cached["ts"]) < _CACHE_TTL:
        return cached["cfg"]

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return None

    # 1) Módulo escolhido (default = mistic se coluna não existe/está nula)
    module_name = (revenda.get("payment_module") or DEFAULT_MODULE).strip().lower()
    module = get_module(module_name)

    # 2) Credenciais
    creds = {}
    raw_json = revenda.get("payment_creds_json")
    if raw_json:
        try:
            creds = json.loads(raw_json) or {}
        except (json.JSONDecodeError, TypeError):
            creds = {}

    # 3) Fallback legado (revendas antigas sem payment_creds_json)
    if not creds and module_name == "mistic":
        ci = revenda.get("mistic_ci") or MISTIC_CI_FALLBACK
        cs = revenda.get("mistic_cs") or MISTIC_CS_FALLBACK
        if ci and cs:
            creds = {"ci": ci, "cs": cs}

    cfg = {
        "module": module,
        "module_name": module_name,
        "creds": creds,
    }
    _CONFIG_CACHE[revenda_id] = {"cfg": cfg, "ts": agora}
    return cfg


def invalidar_cache(revenda_id: int = None):
    """Invalida cache de uma revenda ou de todas."""
    if revenda_id:
        _CONFIG_CACHE.pop(revenda_id, None)
    else:
        _CONFIG_CACHE.clear()


# ============================================================
# CRIAR PAGAMENTO
# ============================================================

def criar_pagamento(
    revenda_id: int,
    valor: float,
    descricao: str,
    payer_name: str = "Cliente",
    payer_document: str = "11111111111",
    transaction_id: str = None,
) -> Dict:
    """
    Cria um pagamento PIX no módulo configurado da revenda.

    Retorno (mesma assinatura de antes):
        {"success": True, "transaction_id", "pix_code", "valor", "raw"}
        ou
        {"success": False, "error": "..."}
    """
    cfg = _resolver_config(revenda_id)
    if not cfg:
        return {"success": False, "error": "sem_credenciais"}

    module = cfg["module"]
    creds = cfg["creds"]

    if not creds:
        return {"success": False, "error": "sem_credenciais"}

    if not transaction_id:
        transaction_id = f"tx_{revenda_id}_{int(time.time() * 1000)}"

    return module.criar_cobranca(
        creds=creds,
        valor=valor,
        descricao=descricao,
        ref=transaction_id,
        payer_name=payer_name,
        payer_document=payer_document,
    )


# ============================================================
# VERIFICAR PAGAMENTO
# ============================================================

def verificar_pagamento(revenda_id: int, transaction_id: str) -> Dict:
    """
    Consulta o status no módulo configurado.

    Retorno:
        {"success": True, "status": "paid"|"pending"|"failed"|"canceled"}
        ou
        {"success": False, "error": "..."}
    """
    cfg = _resolver_config(revenda_id)
    if not cfg:
        return {"success": False, "error": "sem_credenciais"}

    module = cfg["module"]
    creds = cfg["creds"]

    if not creds:
        return {"success": False, "error": "sem_credenciais"}

    return module.verificar_pagamento(creds, transaction_id)


# ============================================================
# TESTAR CREDENCIAIS
# ============================================================
# Mantida compatível com a assinatura antiga:
#   testar_credenciais(ci, cs)
# Mas aceita também um dict:
#   testar_credenciais({"ci": "...", "cs": "..."}, module="stripe")

def testar_credenciais(ci_or_creds, cs: str = None, module: str = "mistic") -> Dict:
    if isinstance(ci_or_creds, dict):
        creds = ci_or_creds
        module_name = module
    else:
        creds = {"ci": ci_or_creds, "cs": cs or ""}
        module_name = module

    mod = get_module(module_name)
    return mod.testar_credenciais(creds)


# ============================================================
# HELPERS DE UI (mantidos idênticos)
# ============================================================

def montar_url_qrcode(pix_code: str, tamanho: int = 220) -> str:
    """Gera URL de QR Code (serviço público)."""
    return (
        f"https://api.qrserver.com/v1/create-qr-code/"
        f"?size={tamanho}x{tamanho}&data={quote(pix_code)}"
    )


def mascarar_credenciais(ci: str) -> str:
    """Mostra só o começo/fim das credenciais."""
    if not ci or len(ci) < 10:
        return "***"
    return f"{ci[:6]}...{ci[-4:]}"


def formatar_pix(pix_code: str, max_len: int = 60) -> str:
    """Formata código PIX pra exibição."""
    if not pix_code:
        return ""
    if len(pix_code) <= max_len:
        return pix_code
    return f"{pix_code[:max_len]}..."


# ============================================================
# STATUS DE UMA REVENDA
# ============================================================

def status_revenda(revenda_id: int) -> Dict:
    """
    Checa se a revenda tem credenciais configuradas e se respondem.
    Funciona pra qualquer módulo.
    """
    from core import database as db

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return {"ok": False, "motivo": "revenda_nao_encontrada"}

    cfg = _resolver_config(revenda_id)
    if not cfg or not cfg["creds"]:
        return {
            "ok": False,
            "motivo": "sem_credenciais",
            "message": "Revenda não tem credenciais de pagamento configuradas.",
        }

    module = cfg["module"]
    creds = cfg["creds"]

    teste = module.testar_credenciais(creds)
    return {
        "ok": teste.get("success", False),
        "module": cfg["module_name"],
        "module_label": module.label,
        "ci_mascarado": mascarar_credenciais(
            creds.get("ci") or creds.get("secret_key") or ""
        ),
        "message": teste.get("message") or teste.get("error"),
    }