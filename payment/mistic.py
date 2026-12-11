# payment/mistic.py
# ============================================================
# Módulo MisticPay — implementa PaymentModule
# ============================================================
# Migração fiel do core/payment_manager.py atual.
# Mesmos endpoints, mesmos payloads, mesmas respostas.
# ============================================================

import time
import requests
from typing import Any

from config import MISTIC_BASE_URL

from .base import PaymentModule, normalizar_status


class MisticModule(PaymentModule):

    name = "mistic"
    label = "MisticPay"

    required_credentials = ["ci", "cs"]
    credential_labels = {
        "ci": "CI (Client ID)",
        "cs": "CS (Client Secret)",
    }

    # ============================================================
    # HELPERS INTERNOS
    # ============================================================

    def _headers(self, creds: dict) -> dict:
        return {
            "ci": creds.get("ci", ""),
            "cs": creds.get("cs", ""),
            "Content-Type": "application/json",
            "User-Agent": "RevendaBot/1.0",
        }

    # ============================================================
    # CREDENCIAIS
    # ============================================================

    def validar_credenciais(self, creds: dict) -> dict:
        ci = (creds.get("ci") or "").strip()
        cs = (creds.get("cs") or "").strip()

        if not ci or not cs:
            return {"success": False, "error": "credenciais_vazias"}

        return {"success": True}

    def testar_credenciais(self, creds: dict) -> dict:
        """
        Cria um pagamento fictício de R$ 0,01 para validar
        as credenciais contra a API real.
        """
        val = self.validar_credenciais(creds)
        if not val["success"]:
            return val

        headers = self._headers(creds)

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

            if r.status_code in (401, 403):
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
    # CRIAR COBRANÇA
    # ============================================================

    def criar_cobranca(
        self,
        creds: dict,
        valor: float,
        descricao: str,
        ref: str,
        payer_name: str = "Cliente",
        payer_document: str = "11111111111",
        **kwargs: Any,
    ) -> dict:

        val = self.validar_credenciais(creds)
        if not val["success"]:
            return {"success": False, "error": "sem_credenciais"}

        if valor <= 0:
            return {"success": False, "error": "valor_invalido"}

        if not ref:
            ref = f"tx_{int(time.time() * 1000)}"

        headers = self._headers(creds)

        payload = {
            "amount": round(float(valor), 2),
            "payerName": (payer_name or "Cliente")[:100],
            "payerDocument": payer_document,
            "transactionId": ref,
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

            # MisticPay retorna o código em campos diferentes
            pix_code = (
                tx.get("copyPaste")
                or tx.get("pixCode")
                or tx.get("qrcode")
                or tx.get("qrCode")
            )
            tx_id = tx.get("transactionId") or ref

            if not pix_code:
                return {
                    "success": False,
                    "error": "sem_pix_code",
                    "raw": data,
                }

            # QR Code (URL pública)
            from urllib.parse import quote
            qr_url = (
                f"https://api.qrserver.com/v1/create-qr-code/"
                f"?size=220x220&data={quote(pix_code)}"
            )

            return {
                "success": True,
                "transaction_id": tx_id,
                "pix_code": pix_code,
                "qr_code_url": qr_url,
                "valor": round(float(valor), 2),
                "raw": data,
            }

        except requests.exceptions.Timeout:
            return {"success": False, "error": "mistic_timeout"}
        except requests.exceptions.ConnectionError:
            return {"success": False, "error": "mistic_offline"}
        except Exception as e:
            return {
                "success": False,
                "error": "mistic_excecao",
                "detalhe": str(e)[:200],
            }

    # ============================================================
    # VERIFICAR PAGAMENTO
    # ============================================================

    def verificar_pagamento(self, creds: dict, transaction_id: str) -> dict:

        val = self.validar_credenciais(creds)
        if not val["success"]:
            return {"success": False, "error": "sem_credenciais"}

        if not transaction_id:
            return {"success": False, "error": "tx_id_invalido"}

        headers = self._headers(creds)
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

            # Mapeamento Mistic → padrão interno
            if estado == "COMPLETO":
                status = "paid"
            elif estado == "PENDENTE":
                status = "pending"
            elif estado in ("CANCELADO", "CANCELED"):
                status = "canceled"
            elif estado in ("FALHA", "FALHOU", "FAILED", "EXPIRADO", "EXPIRED"):
                status = "failed"
            else:
                status = "pending"

            return {
                "success": True,
                "status": status,
                "estado_raw": estado,
                "raw": data,
            }

        except requests.exceptions.Timeout:
            return {"success": False, "error": "mistic_timeout"}
        except requests.exceptions.ConnectionError:
            return {"success": False, "error": "mistic_offline"}
        except Exception as e:
            return {
                "success": False,
                "error": "mistic_excecao",
                "detalhe": str(e)[:200],
            }