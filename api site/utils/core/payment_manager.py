# core/payment_manager.py
# ============================================================
# Gerenciador de pagamentos (PagBank API v4 + fallback MisticPay)
# ============================================================
# - Suporta PagBank (Orders API /orders com PIX) como padrão
# - Mantém compatibilidade retroativa com MisticPay (transações antigas)
# - Cache de credenciais em memória
# - Criar pagamento PIX + extrair QR Code oficial
# - Verificar status do pagamento (GET /orders/{order_id})
#
# ⚠️ IMPORTANTE: os imports de "core.database" são feitos
#    DENTRO das funções que usam, pra evitar import circular.
# ============================================================

import time
import requests
from typing import Optional, Dict
from datetime import datetime, timedelta

from config import (
    MISTIC_BASE_URL,
    MISTIC_CI_FALLBACK,
    MISTIC_CS_FALLBACK,
    PAYMENT_GATEWAY_PADRAO,
    PAGBANK_ENV,
    PAGBANK_TOKEN_FALLBACK,
    PAGBANK_WEBHOOK_URL,
    PAGBANK_PIX_EXPIRACAO_MIN,
    get_pagbank_base_url,
)


# ============================================================
# CACHE DE CREDENCIAIS
# ============================================================

_CRED_CACHE: Dict[int, Dict] = {}
_CACHE_TTL = 300  # 5 minutos


def _get_credenciais(revenda_id: int) -> Optional[Dict]:
    """
    Retorna credenciais da revenda com cache.
    Prioridade:
      1. Se a revenda tiver pagbank_token (ou gateway=='pagbank' + PAGBANK_TOKEN_FALLBACK) -> PagBank
      2. Se a revenda tiver mistic_ci/mistic_cs (ou fallback global) -> MisticPay
    """
    from core import database as db

    agora = time.time()
    cached = _CRED_CACHE.get(revenda_id)
    if cached and (agora - cached["ts"]) < _CACHE_TTL:
        return cached["data"]

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return None

    gateway_rev = (revenda.get("gateway_pagamento") or PAYMENT_GATEWAY_PADRAO or "pagbank").strip().lower()
    pb_token = (revenda.get("pagbank_token") or "").strip() or PAGBANK_TOKEN_FALLBACK
    pb_env = (revenda.get("pagbank_env") or PAGBANK_ENV or "production").strip().lower()

    mistic_ci = (revenda.get("mistic_ci") or "").strip() or MISTIC_CI_FALLBACK
    mistic_cs = (revenda.get("mistic_cs") or "").strip() or MISTIC_CS_FALLBACK

    if gateway_rev == "pagbank" and pb_token:
        data = {
            "gateway": "pagbank",
            "token": pb_token,
            "env": pb_env,
            "base_url": get_pagbank_base_url(pb_env),
        }
    elif gateway_rev == "mistic" and mistic_ci and mistic_cs:
        data = {
            "gateway": "mistic",
            "ci": mistic_ci,
            "cs": mistic_cs,
        }
    elif pb_token:
        data = {
            "gateway": "pagbank",
            "token": pb_token,
            "env": pb_env,
            "base_url": get_pagbank_base_url(pb_env),
        }
    elif mistic_ci and mistic_cs:
        data = {
            "gateway": "mistic",
            "ci": mistic_ci,
            "cs": mistic_cs,
        }
    else:
        return None

    _CRED_CACHE[revenda_id] = {"data": data, "ts": agora}
    return data


def invalidar_cache(revenda_id: int = None):
    """Invalida cache de uma revenda ou de todas."""
    if revenda_id:
        _CRED_CACHE.pop(revenda_id, None)
    else:
        _CRED_CACHE.clear()


# ============================================================
# HELPERS PAGBANK
# ============================================================

def _validar_cpf(cpf: str) -> bool:
    """Valida dígitos verificadores de CPF (Mod-11)."""
    cpf = "".join(c for c in str(cpf) if c.isdigit())
    if len(cpf) != 11 or len(set(cpf)) == 1:
        return False
    for i in (9, 10):
        soma = sum(int(cpf[num]) * ((i + 1) - num) for num in range(i))
        digito = ((soma * 10) % 11) % 10
        if digito != int(cpf[i]):
            return False
    return True


def _sanitizar_cpf(documento: str) -> str:
    """
    A API de Pedidos do PagBank exige um CPF matematicamente válido
    em customer.tax_id. Se o CPF padrão for inválido (ex: 11111111111),
    utiliza um CPF válido de consumidor padrão.
    """
    digitos = "".join(c for c in str(documento or "") if c.isdigit())
    if _validar_cpf(digitos):
        return digitos
    return "52998224725"


def _expiracao_pix_iso(minutos: int = None) -> str:
    """Retorna data de expiração ISO-8601 no fuso -03:00 (Brasília)."""
    mins = minutos or PAGBANK_PIX_EXPIRACAO_MIN or 30
    exp = datetime.now() + timedelta(minutes=mins)
    return exp.strftime("%Y-%m-%dT%H:%M:%S-03:00")


def _headers_pagbank(token: str) -> Dict:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "RevendaBot/1.0",
    }


def _headers_mistic(ci: str, cs: str) -> Dict:
    return {
        "ci": ci,
        "cs": cs,
        "Content-Type": "application/json",
        "User-Agent": "RevendaBot/1.0",
    }


# ============================================================
# CRIAR PAGAMENTO (PAGBANK OU MISTICPAY)
# ============================================================

def criar_pagamento(
    revenda_id: int,
    valor: float,
    descricao: str,
    payer_name: str = "Cliente",
    payer_document: str = "52998224725",
    transaction_id: str = None,
    payer_email: str = "cliente@revendabot.com",
) -> Dict:
    """
    Cria um pagamento PIX no gateway configurado da revenda (PagBank ou MisticPay).

    Retorna:
        {
          "success": True,
          "transaction_id": "ORDE_...",
          "pix_code": "00020101...",
          "qr_url": "https://api.pagseguro.com/qrcode/.../png",
          "valor": 5.00,
          "gateway": "pagbank",
          "raw": {...}
        }
    """
    cred = _get_credenciais(revenda_id)
    if not cred:
        return {"success": False, "error": "sem_credenciais"}

    if valor <= 0:
        return {"success": False, "error": "valor_invalido"}

    if cred["gateway"] == "pagbank":
        return _criar_pagamento_pagbank(
            cred=cred,
            revenda_id=revenda_id,
            valor=valor,
            descricao=descricao,
            payer_name=payer_name,
            payer_document=payer_document,
            payer_email=payer_email,
            transaction_id=transaction_id,
        )

    return _criar_pagamento_mistic(
        cred=cred,
        revenda_id=revenda_id,
        valor=valor,
        descricao=descricao,
        payer_name=payer_name,
        payer_document=payer_document,
        transaction_id=transaction_id,
    )


def _criar_pagamento_pagbank(
    cred: Dict,
    revenda_id: int,
    valor: float,
    descricao: str,
    payer_name: str,
    payer_document: str,
    payer_email: str,
    transaction_id: str = None,
) -> Dict:
    valor_float = round(float(valor), 2)
    valor_centavos = int(round(valor_float * 100))
    if valor_centavos <= 0:
        return {"success": False, "error": "valor_invalido"}

    reference_id = transaction_id or f"tx_{revenda_id}_{int(time.time() * 1000)}"
    nome_limpo = (payer_name or "Cliente RevendaBot").strip()[:30]
    cpf_limpo = _sanitizar_cpf(payer_document)
    desc_limpa = (descricao or "Assinatura Digital").strip()[:100]

    payload = {
        "reference_id": reference_id[:64],
        "customer": {
            "name": nome_limpo,
            "email": payer_email or "cliente@revendabot.com",
            "tax_id": cpf_limpo,
            "phones": [
                {
                    "country": "55",
                    "area": "11",
                    "number": "999999999",
                    "type": "MOBILE",
                }
            ],
        },
        "items": [
            {
                "reference_id": "item_01",
                "name": desc_limpa,
                "quantity": 1,
                "unit_amount": valor_centavos,
            }
        ],
        "qr_codes": [
            {
                "amount": {"value": valor_centavos},
                "expiration_date": _expiracao_pix_iso(),
                "arrangements": ["PIX"],
            }
        ],
    }

    if PAGBANK_WEBHOOK_URL and PAGBANK_WEBHOOK_URL.startswith("http"):
        payload["notification_urls"] = [PAGBANK_WEBHOOK_URL]

    try:
        r = requests.post(
            f"{cred['base_url']}/orders",
            json=payload,
            headers=_headers_pagbank(cred["token"]),
            timeout=30,
        )

        if r.status_code in (401, 403):
            return {
                "success": False,
                "error": "pagbank_token_invalido",
                "http_status": r.status_code,
                "detalhe": r.text[:250],
            }

        if r.status_code not in (200, 201):
            return {
                "success": False,
                "error": "pagbank_erro",
                "http_status": r.status_code,
                "detalhe": r.text[:300],
            }

        data = r.json()
        order_id = data.get("id")
        qr_codes = data.get("qr_codes") or []
        qr = qr_codes[0] if qr_codes else {}
        pix_code = qr.get("text")

        qr_url = None
        for link in qr.get("links") or []:
            if link.get("rel") in ("QRCODE.PNG", "IMAGE"):
                qr_url = link.get("href")
                break

        if not order_id or not pix_code:
            return {
                "success": False,
                "error": "sem_pix_code",
                "raw": data,
            }

        return {
            "success": True,
            "transaction_id": order_id,
            "pix_code": pix_code,
            "qr_url": qr_url or montar_url_qrcode(pix_code),
            "valor": valor_float,
            "gateway": "pagbank",
            "raw": data,
        }

    except requests.exceptions.Timeout:
        return {"success": False, "error": "pagbank_timeout"}
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": "pagbank_offline"}
    except Exception as e:
        return {"success": False, "error": "pagbank_excecao", "detalhe": str(e)[:200]}


def _criar_pagamento_mistic(
    cred: Dict,
    revenda_id: int,
    valor: float,
    descricao: str,
    payer_name: str,
    payer_document: str,
    transaction_id: str = None,
) -> Dict:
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
            headers=_headers_mistic(cred["ci"], cred["cs"]),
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
        pix_code = (
            tx.get("copyPaste")
            or tx.get("pixCode")
            or tx.get("qrcode")
            or tx.get("qrCode")
        )
        tx_id = tx.get("transactionId") or transaction_id

        if not pix_code:
            return {"success": False, "error": "sem_pix_code", "raw": data}

        return {
            "success": True,
            "transaction_id": tx_id,
            "pix_code": pix_code,
            "qr_url": montar_url_qrcode(pix_code),
            "valor": round(float(valor), 2),
            "gateway": "mistic",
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
    Verifica status do pagamento (PagBank ou MisticPay).
    Roteamento automático pelo prefixo do transaction_id:
      - 'ORDE_...' -> consulta GET /orders/{order_id} no PagBank
      - outros     -> consulta MisticPay
    """
    if not transaction_id:
        return {"success": False, "error": "tx_id_invalido"}

    tx_str = str(transaction_id).strip()
    cred = _get_credenciais(revenda_id)
    if not cred:
        return {"success": False, "error": "sem_credenciais"}

    if tx_str.startswith("ORDE_"):
        return _verificar_pagamento_pagbank(revenda_id, cred, tx_str)

    return _verificar_pagamento_mistic(cred, tx_str)


def _verificar_pagamento_pagbank(revenda_id: int, cred: Dict, order_id: str) -> Dict:
    from core import database as db

    token = cred.get("token")
    base_url = cred.get("base_url")

    # Fallback se a revenda estiver em Mistic mas a transação específica for ORDE_
    if not token:
        revenda = db.get_revenda_por_id(revenda_id)
        token = (revenda.get("pagbank_token") if revenda else "") or PAGBANK_TOKEN_FALLBACK
        env = (revenda.get("pagbank_env") if revenda else "") or PAGBANK_ENV
        base_url = get_pagbank_base_url(env)

    if not token:
        return {"success": False, "error": "sem_credenciais_pagbank"}

    try:
        r = requests.get(
            f"{base_url}/orders/{order_id}",
            headers=_headers_pagbank(token),
            timeout=30,
        )

        if r.status_code in (401, 403):
            return {"success": False, "error": "pagbank_token_invalido", "http_status": r.status_code}

        if r.status_code not in (200, 201):
            return {"success": False, "error": "pagbank_erro", "http_status": r.status_code}

        data = r.json()
        charges = data.get("charges") or []

        for ch in charges:
            st = str(ch.get("status", "")).upper()
            if st == "PAID":
                return {
                    "success": True,
                    "status": "paid",
                    "estado_raw": "PAID",
                    "gateway": "pagbank",
                    "charge_id": ch.get("id"),
                    "paid_at": ch.get("paid_at"),
                }

        for ch in charges:
            st = str(ch.get("status", "")).upper()
            if st in ("CANCELED", "CANCELLED"):
                return {"success": True, "status": "canceled", "estado_raw": st, "gateway": "pagbank"}
            if st in ("DECLINED", "FAILED"):
                return {"success": True, "status": "failed", "estado_raw": st, "gateway": "pagbank"}

        # Sem cobrança paga ainda — checa se o QR Code já expirou
        qr_codes = data.get("qr_codes") or []
        if qr_codes:
            exp_str = qr_codes[0].get("expiration_date")
            if exp_str:
                try:
                    # Remove offset (-03:00) para comparar com datetime.now() local
                    exp_naive = datetime.fromisoformat(exp_str[:19])
                    if datetime.now() > exp_naive:
                        return {
                            "success": True,
                            "status": "failed",
                            "estado_raw": "EXPIRED",
                            "gateway": "pagbank",
                        }
                except Exception:
                    pass

        return {
            "success": True,
            "status": "pending",
            "estado_raw": "WAITING",
            "gateway": "pagbank",
        }

    except requests.exceptions.Timeout:
        return {"success": False, "error": "pagbank_timeout"}
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": "pagbank_offline"}
    except Exception as e:
        return {"success": False, "error": "pagbank_excecao", "detalhe": str(e)[:200]}


def _verificar_pagamento_mistic(cred: Dict, transaction_id: str) -> Dict:
    ci = cred.get("ci") or MISTIC_CI_FALLBACK
    cs = cred.get("cs") or MISTIC_CS_FALLBACK
    if not ci or not cs:
        return {"success": False, "error": "sem_credenciais_mistic"}

    payload = {"transactionId": str(transaction_id)}

    try:
        r = requests.post(
            f"{MISTIC_BASE_URL}/transactions/check",
            json=payload,
            headers=_headers_mistic(ci, cs),
            timeout=30,
        )

        if r.status_code not in (200, 201):
            return {"success": False, "error": "mistic_erro", "http_status": r.status_code}

        data = r.json()
        tx = data.get("transaction") or {}
        estado = str(tx.get("transactionState", "")).upper()

        if estado == "COMPLETO":
            return {"success": True, "status": "paid", "estado_raw": estado, "gateway": "mistic"}
        elif estado == "PENDENTE":
            return {"success": True, "status": "pending", "estado_raw": estado, "gateway": "mistic"}
        elif estado in ("CANCELADO", "CANCELED"):
            return {"success": True, "status": "canceled", "estado_raw": estado, "gateway": "mistic"}
        elif estado in ("FALHA", "FALHOU", "FAILED", "EXPIRADO", "EXPIRED"):
            return {"success": True, "status": "failed", "estado_raw": estado, "gateway": "mistic"}
        else:
            return {"success": True, "status": "unknown", "estado_raw": estado, "gateway": "mistic", "raw": data}

    except requests.exceptions.Timeout:
        return {"success": False, "error": "mistic_timeout"}
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": "mistic_offline"}
    except Exception as e:
        return {"success": False, "error": "mistic_excecao", "detalhe": str(e)[:200]}


# ============================================================
# TESTAR CREDENCIAIS
# ============================================================

def testar_credenciais_pagbank(token: str, env: str = "production") -> Dict:
    """
    Valida um Bearer Token do PagBank sem criar cobranças reais.
    Faz GET em um ID inexistente:
      - 401/403 -> token inválido
      - 404/200 -> token autenticado com sucesso
    """
    if not token or not str(token).strip():
        return {"success": False, "error": "token_vazio"}

    base_url = get_pagbank_base_url(env)
    try:
        r = requests.get(
            f"{base_url}/orders/ORDE_00000000-0000-0000-0000-000000000000",
            headers=_headers_pagbank(str(token).strip()),
            timeout=15,
        )
        if r.status_code in (401, 403):
            return {"success": False, "error": "credenciais_invalidas", "http_status": r.status_code}
        if r.status_code in (200, 404):
            return {"success": True, "message": f"Token PagBank ({env}) válido"}
        return {
            "success": False,
            "error": "pagbank_erro",
            "http_status": r.status_code,
            "detalhe": r.text[:200],
        }
    except requests.exceptions.Timeout:
        return {"success": False, "error": "pagbank_timeout"}
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": "pagbank_offline"}
    except Exception as e:
        return {"success": False, "error": "excecao", "detalhe": str(e)[:200]}


def testar_credenciais(ci: str, cs: str = "") -> Dict:
    """
    Mantém assinatura compatível: se cs vier vazio, testa como Token PagBank.
    Caso contrário, testa como credenciais MisticPay.
    """
    if ci and not cs:
        return testar_credenciais_pagbank(ci)

    if not ci or not cs:
        return {"success": False, "error": "credenciais_vazias"}

    headers = _headers_mistic(ci, cs)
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
    """Gera URL de QR Code (fallback quando não vem link PNG do gateway)."""
    from urllib.parse import quote
    return (
        f"https://api.qrserver.com/v1/create-qr-code/"
        f"?size={tamanho}x{tamanho}&data={quote(pix_code)}"
    )


def mascarar_credenciais(valor: str) -> str:
    """Mostra só o começo/fim do token ou client_id."""
    if not valor or len(valor) < 10:
        return "***"
    return f"{valor[:6]}...{valor[-4:]}"


def formatar_pix(pix_code: str, max_len: int = 60) -> str:
    """Formata código PIX pra exibição."""
    if len(pix_code) <= max_len:
        return pix_code
    return f"{pix_code[:max_len]}..."


# ============================================================
# STATUS DE UMA REVENDA
# ============================================================

def status_revenda(revenda_id: int) -> Dict:
    """Checa se a revenda tem credenciais configuradas e se respondem."""
    from core import database as db

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return {"ok": False, "motivo": "revenda_nao_encontrada"}

    cred = _get_credenciais(revenda_id)
    if not cred:
        return {
            "ok": False,
            "motivo": "sem_credenciais",
            "message": "Revenda não tem credenciais de pagamento configuradas.",
        }

    if cred["gateway"] == "pagbank":
        teste = testar_credenciais_pagbank(cred["token"], cred.get("env", "production"))
        return {
            "ok": teste["success"],
            "gateway": "pagbank",
            "env": cred.get("env", "production"),
            "token_mascarado": mascarar_credenciais(cred["token"]),
            "message": teste.get("message") or teste.get("error"),
        }

    teste = testar_credenciais(cred["ci"], cred["cs"])
    return {
        "ok": teste["success"],
        "gateway": "mistic",
        "ci_mascarado": mascarar_credenciais(cred["ci"]),
        "message": teste.get("message") or teste.get("error"),
    }
