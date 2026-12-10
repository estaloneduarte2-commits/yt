# core/payment_manager.py
# ============================================================
# Gerenciador de pagamentos MisticPay por revenda
# ============================================================
# - Cada revenda tem suas credenciais (CI/CS)
# - Cache de credenciais em memória
# - Criar pagamento PIX
# - Verificar status do pagamento
#
# ⚠️ IMPORTANTE: os imports de "core.database" são feitos
#    DENTRO das funções que usam, pra evitar import circular.
# ============================================================

import time
import requests
from typing import Optional, Dict, Tuple
from datetime import datetime

from config import MISTIC_BASE_URL, MISTIC_CI_FALLBACK, MISTIC_CS_FALLBACK


# ============================================================
# CACHE DE CREDENCIAIS
# ============================================================

_CRED_CACHE: Dict[int, Dict] = {}
_CACHE_TTL = 300  # 5 minutos


def _get_credenciais(revenda_id: int) -> Optional[Dict]:
    """
    Retorna {ci, cs} da revenda com cache.
    Fallback: usa as credenciais globais do config.
    """
    # ⬇️ IMPORT DENTRO DA FUNÇÃO (evita circular)
    from core import database as db

    agora = time.time()

    # Cache válido?
    cached = _CRED_CACHE.get(revenda_id)
    if cached and (agora - cached["ts"]) < _CACHE_TTL:
        return {"ci": cached["ci"], "cs": cached["cs"]}

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return None

    ci = revenda.get("mistic_ci") or MISTIC_CI_FALLBACK
    cs = revenda.get("mistic_cs") or MISTIC_CS_FALLBACK

    if not ci or not cs:
        return None

    _CRED_CACHE[revenda_id] = {"ci": ci, "cs": cs, "ts": agora}
    return {"ci": ci, "cs": cs}


def invalidar_cache(revenda_id: int = None):
    """Invalida cache de uma revenda ou de todas."""
    if revenda_id:
        _CRED_CACHE.pop(revenda_id, None)
    else:
        _CRED_CACHE.clear()


# ============================================================
# HEADERS
# ============================================================

def _headers(revenda_id: int) -> Optional[Dict]:
    cred = _get_credenciais(revenda_id)
    if not cred:
        return None
    return {
        "ci": cred["ci"],
        "cs": cred["cs"],
        "Content-Type": "application/json",
        "User-Agent": "RevendaBot/1.0",
    }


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
    Cria um pagamento PIX na MisticPay da revenda.

    Retorna:
        {
          "success": True,
          "transaction_id": "...",
          "pix_code": "00020126...",
          "valor": 5.00,
          "raw": {...}
        }
        ou
        {
          "success": False,
          "error": "sem_credenciais" | "mistic_offline" | "mistic_erro"
        }
    """
    headers = _headers(revenda_id)
    if not headers:
        return {"success": False, "error": "sem_credenciais"}

    if valor <= 0:
        return {"success": False, "error": "valor_invalido"}

    # Gera transaction_id se não vier
    if not transaction_id:
        transaction_id = f"tx_{revenda_id}_{int(time.time() * 1000)}"

    payload = {
        "amount": round(float(valor), 2),
        "payerName": payer_name[:100],
        "payerDocument": payer_document,
        "transactionId": transaction_id,
        "description": descricao[:140],
    }

    try:
        r = requests.post(
            f"{MISTIC_BASE_URL}/transactions/create",
            json=payload,
            headers=headers,
            timeout=30,
        )

        if r.status_code not in (200, 201):
            return {
                "success": False,
                "error": "mistic_erro",
                "http_status": r.status_code,
                "detalhe": r.text[:200],
            }

        data = r.json()
        tx = data.get("data") or {}

        # MisticPay pode retornar o código em campos diferentes
        pix_code = (
            tx.get("copyPaste")
            or tx.get("pixCode")
            or tx.get("qrcode")
            or tx.get("qrCode")
        )
        tx_id = tx.get("transactionId") or transaction_id

        if not pix_code:
            return {
                "success": False,
                "error": "sem_pix_code",
                "raw": data,
            }

        return {
            "success": True,
            "transaction_id": tx_id,
            "pix_code": pix_code,
            "valor": round(float(valor), 2),
            "raw": data,
        }

    except requests.exceptions.Timeout:
        return {"success": False, "error": "mistic_timeout"}
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": "mistic_offline"}
    except Exception as e:
        return {"success": False, "error": "mistic_excecao", "detalhe": str(e)[:200]}


# ============================================================
# VERIFICAR PAGAMENTO
# ============================================================

def verificar_pagamento(revenda_id: int, transaction_id: str) -> Dict:
    """
    Verifica status do pagamento na MisticPay da revenda.

    Retorna:
        {
          "success": True,
          "status": "paid" | "pending" | "failed" | "canceled",
          "raw": "..."
        }
        ou
        {
          "success": False,
          "error": "..."
        }
    """
    headers = _headers(revenda_id)
    if not headers:
        return {"success": False, "error": "sem_credenciais"}

    if not transaction_id:
        return {"success": False, "error": "tx_id_invalido"}

    payload = {"transactionId": str(transaction_id)}

    try:
        r = requests.post(
            f"{MISTIC_BASE_URL}/transactions/check",
            json=payload,
            headers=headers,
            timeout=30,
        )

        if r.status_code not in (200, 201):
            return {
                "success": False,
                "error": "mistic_erro",
                "http_status": r.status_code,
            }

        data = r.json()
        tx = data.get("transaction") or {}
        estado = str(tx.get("transactionState", "")).upper()

        if estado == "COMPLETO":
            return {"success": True, "status": "paid", "estado_raw": estado}
        elif estado == "PENDENTE":
            return {"success": True, "status": "pending", "estado_raw": estado}
        elif estado in ("CANCELADO", "CANCELED"):
            return {"success": True, "status": "canceled", "estado_raw": estado}
        elif estado in ("FALHA", "FALHOU", "FAILED", "EXPIRADO", "EXPIRED"):
            return {"success": True, "status": "failed", "estado_raw": estado}
        else:
            return {
                "success": True,
                "status": "unknown",
                "estado_raw": estado,
                "raw": data,
            }

    except requests.exceptions.Timeout:
        return {"success": False, "error": "mistic_timeout"}
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": "mistic_offline"}
    except Exception as e:
        return {"success": False, "error": "mistic_excecao", "detalhe": str(e)[:200]}


# ============================================================
# TESTAR CREDENCIAIS
# ============================================================

def testar_credenciais(ci: str, cs: str) -> Dict:
    """
    Testa credenciais antes de salvar (usado no cadastro de revenda).
    Cria um pagamento fictício de R$ 0,01 e verifica se responde.
    """
    if not ci or not cs:
        return {"success": False, "error": "credenciais_vazias"}

    headers = {
        "ci": ci,
        "cs": cs,
        "Content-Type": "application/json",
        "User-Agent": "RevendaBot/1.0",
    }

    payload = {
        "amount": 0.01,
        "payerName": "Teste",
        "payerDocument": "11111111111",
        "transactionId": f"test_{int(time.time())}",
        "description": "Teste de credenciais",
    }

    try:
        r = requests.post(
            f"{MISTIC_BASE_URL}/transactions/create",
            json=payload,
            headers=headers,
            timeout=15,
        )

        if r.status_code in (200, 201):
            return {"success": True, "message": "Credenciais válidas"}
        elif r.status_code in (401, 403):
            return {"success": False, "error": "credenciais_invalidas"}
        else:
            return {
                "success": False,
                "error": "mistic_erro",
                "http_status": r.status_code,
                "detalhe": r.text[:200],
            }

    except requests.exceptions.Timeout:
        return {"success": False, "error": "mistic_timeout"}
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": "mistic_offline"}
    except Exception as e:
        return {"success": False, "error": "excecao", "detalhe": str(e)[:200]}


# ============================================================
# HELPERS
# ============================================================

def montar_url_qrcode(pix_code: str, tamanho: int = 220) -> str:
    """Gera URL de QR Code (serviço público)."""
    from urllib.parse import quote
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
    if len(pix_code) <= max_len:
        return pix_code
    return f"{pix_code[:max_len]}..."


# ============================================================
# STATUS DE UMA REVENDA
# ============================================================

def status_revenda(revenda_id: int) -> Dict:
    """
    Checa se a revenda tem credenciais configuradas e se respondem.
    """
    # ⬇️ IMPORT DENTRO DA FUNÇÃO (evita circular)
    from core import database as db

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return {"ok": False, "motivo": "revenda_nao_encontrada"}

    ci = revenda.get("mistic_ci")
    cs = revenda.get("mistic_cs")

    if not ci or not cs:
        return {
            "ok": False,
            "motivo": "sem_credenciais",
            "message": "Revenda não tem credenciais MisticPay configuradas.",
        }

    teste = testar_credenciais(ci, cs)
    return {
        "ok": teste["success"],
        "ci_mascarado": mascarar_credenciais(ci),
        "message": teste.get("message") or teste.get("error"),
    }