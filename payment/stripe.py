# payment/stripe.py
# ============================================================
# Módulo Stripe — implementa PaymentModule
# ============================================================
# Fluxo: PaymentIntent + PIX (single payment)
#
# 1. Cria PaymentIntent com currency=brl
#    (SEM payment_method_types — removido na API 2026-09-30.endive)
# 2. Confirma o PaymentIntent com payment_method_data[type]=pix
#    e return_url (obrigatório para confirmação server-side)
# 3. Stripe retorna next_action.pix_display_qr_code
# 4. Extrai QR code (data / image_url_png) e retorna no padrão
#    do sistema (pix_code, qr_code_url)
#
# Usa requests direto (sem SDK oficial) pra evitar dependência
# extra — mesmo padrão do módulo Mistic.
# ============================================================

import time
import requests
from typing import Any

from .base import PaymentModule, normalizar_status


STRIPE_API_BASE = "https://api.stripe.com/v1"

# URL de retorno padrão exigida pelo Stripe na confirmação server-side.
# Para PIX puro não há redirecionamento real, mas o campo é obrigatório.
# Pode ser sobrescrita via kwargs em criar_cobranca().
DEFAULT_RETURN_URL = "https://revendabot.local/pagamento/concluido"


class StripeModule(PaymentModule):

    name = "stripe"
    label = "Stripe"

    required_credentials = ["secret_key"]
    credential_labels = {
        "secret_key": "Secret Key (sk_... ou rk_...)",
    }

    # ============================================================
    # HELPERS INTERNOS
    # ============================================================

    def _auth(self, creds: dict) -> tuple:
        """Retorna (auth_tuple, headers) pra requests."""
        sk = creds.get("secret_key", "")
        return (sk, ""), {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "RevendaBot/1.0",
        }

    def _post(self, creds: dict, path: str, data: dict) -> dict:
        """POST form-urlencoded na API Stripe."""
        auth, headers = self._auth(creds)
        r = requests.post(
            f"{STRIPE_API_BASE}{path}",
            data=data,
            headers=headers,
            auth=auth,
            timeout=30,
        )
        if r.status_code not in (200, 201):
            return {
                "success": False,
                "error": "stripe_erro",
                "http_status": r.status_code,
                "detalhe": r.text[:300],
            }
        return {"success": True, "data": r.json()}

    def _get(self, creds: dict, path: str) -> dict:
        """GET na API Stripe."""
        auth, headers = self._auth(creds)
        r = requests.get(
            f"{STRIPE_API_BASE}{path}",
            headers=headers,
            auth=auth,
            timeout=30,
        )
        if r.status_code not in (200, 201):
            return {
                "success": False,
                "error": "stripe_erro",
                "http_status": r.status_code,
                "detalhe": r.text[:300],
            }
        return {"success": True, "data": r.json()}

    # ============================================================
    # CREDENCIAIS
    # ============================================================

    def validar_credenciais(self, creds: dict) -> dict:
        sk = (creds.get("secret_key") or "").strip()

        if not sk:
            return {"success": False, "error": "credenciais_vazias"}

        if not (sk.startswith("sk_") or sk.startswith("rk_")):
            return {
                "success": False,
                "error": "formato_invalido",
                "detalhe": "Secret Key deve começar com 'sk_' ou 'rk_'",
            }

        return {"success": True}

    def testar_credenciais(self, creds: dict) -> dict:
        """
        Consulta o endpoint /v1/balance — leitura simples que valida
        a chave sem criar nenhum objeto.
        """
        val = self.validar_credenciais(creds)
        if not val["success"]:
            return val

        try:
            result = self._get(creds, "/balance")

            if not result["success"]:
                if result.get("http_status") in (401, 403):
                    return {"success": False, "error": "credenciais_invalidas"}
                return {
                    "success": False,
                    "error": "stripe_erro",
                    "http_status": result.get("http_status"),
                    "detalhe": result.get("detalhe"),
                }

            data = result["data"]
            return {
                "success": True,
                "message": "Credenciais válidas",
                "raw": {"livemode": data.get("livemode")},
            }

        except requests.exceptions.Timeout:
            return {"success": False, "error": "stripe_timeout"}
        except requests.exceptions.ConnectionError:
            return {"success": False, "error": "stripe_offline"}
        except Exception as e:
            return {"success": False, "error": "excecao", "detalhe": str(e)[:200]}

    # ============================================================
    # CRIAR COBRANÇA (PIX)
    # ============================================================

    def criar_cobranca(
        self,
        creds: dict,
        valor: float,
        descricao: str,
        ref: str,
        payer_name: str = "Cliente",
        payer_document: str = "11111111111",
        expires_seconds: int = 3600,
        return_url: str = None,
        **kwargs: Any,
    ) -> dict:
        """
        Cria PaymentIntent PIX na Stripe.

        ⚠️ IMPORTANTE (API 2026-09-30.endive+):
        - `payment_method_types` foi REMOVIDO.
        - Confirmação server-side EXIGE `return_url`.
        """

        val = self.validar_credenciais(creds)
        if not val["success"]:
            return {"success": False, "error": "sem_credenciais"}

        if valor <= 0:
            return {"success": False, "error": "valor_invalido"}

        if not ref:
            ref = f"tx_{int(time.time() * 1000)}"

        # Stripe exige amount em centavos (int)
        amount_cents = int(round(float(valor) * 100))

        # ── 1. Criar PaymentIntent ──
        # ❌ NÃO enviamos payment_method_types[] (removido na API)
        data = {
            "amount": amount_cents,
            "currency": "brl",
            "description": descricao[:500],
            "metadata[ref]": ref,
            "payment_method_options[pix][expires_after_seconds]": expires_seconds,
        }

        try:
            result = self._post(creds, "/payment_intents", data)

            if not result["success"]:
                return {
                    "success": False,
                    "error": "stripe_erro",
                    "http_status": result.get("http_status"),
                    "detalhe": result.get("detalhe", ""),
                }

            pi = result["data"]
            pi_id = pi.get("id")
            client_secret = pi.get("client_secret")

            # ── 2. Confirmar o PaymentIntent com PIX ──
            # `return_url` é OBRIGATÓRIO na confirmação server-side
            # (Stripe pode redirecionar pra métodos que exigem redirect;
            #  para PIX puro normalmente não há redirect real)
            final_return_url = return_url or DEFAULT_RETURN_URL

            confirm_data = {
                "payment_method_data[type]": "pix",
                "payment_method_data[billing_details][name]": payer_name[:255],
                "payment_method_data[billing_details][email]": "cliente@revendabot.local",
                "return_url": final_return_url,
            }

            confirm = self._post(
                creds,
                f"/payment_intents/{pi_id}/confirm",
                confirm_data,
            )

            if not confirm["success"]:
                return {
                    "success": False,
                    "error": "stripe_confirm_erro",
                    "http_status": confirm.get("http_status"),
                    "detalhe": confirm.get("detalhe", ""),
                    "raw": pi,
                }

            pi_confirmed = confirm["data"]
            next_action = pi_confirmed.get("next_action") or {}
            pix_qr = next_action.get("pix_display_qr_code") or {}

            pix_code = pix_qr.get("data")  # copia-e-cola
            qr_png = pix_qr.get("image_url_png")
            qr_svg = pix_qr.get("image_url_svg")
            expires_at = pix_qr.get("expires_at")

            if not pix_code:
                return {
                    "success": False,
                    "error": "sem_pix_code",
                    "raw": pi_confirmed,
                }

            return {
                "success": True,
                "transaction_id": pi_id,          # payment_intent_id
                "pix_code": pix_code,
                "qr_code_url": qr_png or qr_svg,
                "valor": round(float(valor), 2),
                "client_secret": client_secret,
                "expires_at": expires_at,
                "raw": pi_confirmed,
            }

        except requests.exceptions.Timeout:
            return {"success": False, "error": "stripe_timeout"}
        except requests.exceptions.ConnectionError:
            return {"success": False, "error": "stripe_offline"}
        except Exception as e:
            return {
                "success": False,
                "error": "stripe_excecao",
                "detalhe": str(e)[:200],
            }

    # ============================================================
    # VERIFICAR PAGAMENTO
    # ============================================================

    def verificar_pagamento(self, creds: dict, transaction_id: str) -> dict:
        """
        Consulta o PaymentIntent na Stripe.

        transaction_id aqui é o payment_intent_id (pi_...).
        """

        val = self.validar_credenciais(creds)
        if not val["success"]:
            return {"success": False, "error": "sem_credenciais"}

        if not transaction_id or not str(transaction_id).startswith("pi_"):
            return {"success": False, "error": "tx_id_invalido"}

        try:
            result = self._get(creds, f"/payment_intents/{transaction_id}")

            if not result["success"]:
                return {
                    "success": False,
                    "error": "stripe_erro",
                    "http_status": result.get("http_status"),
                }

            pi = result["data"]
            stripe_status = pi.get("status", "")

            # Mapeamento Stripe → padrão interno
            if stripe_status == "succeeded":
                status = "paid"
            elif stripe_status in (
                "requires_payment_method",
                "requires_confirmation",
                "requires_action",
                "processing",
            ):
                status = "pending"
            elif stripe_status == "canceled":
                status = "canceled"
            else:
                status = "pending"

            return {
                "success": True,
                "status": status,
                "estado_raw": stripe_status,
                "raw": pi,
            }

        except requests.exceptions.Timeout:
            return {"success": False, "error": "stripe_timeout"}
        except requests.exceptions.ConnectionError:
            return {"success": False, "error": "stripe_offline"}
        except Exception as e:
            return {
                "success": False,
                "error": "stripe_excecao",
                "detalhe": str(e)[:200],
            }