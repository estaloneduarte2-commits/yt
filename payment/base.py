# payment/base.py
# ============================================================
# Interface comum dos módulos de pagamento
# ============================================================
# Toda a comunicação é feita via chave "success" (compatível
# com o payment_manager.py atual). Assim nenhum chamador
# existente precisa mudar.
# ============================================================

from abc import ABC, abstractmethod
from typing import Any


class PaymentModule(ABC):
    """
    Contrato que todo módulo de pagamento deve seguir.
    O resto do sistema só conhece esta interface.
    """

    # Identificador interno (usado no banco): "mistic", "stripe"
    name: str = ""

    # Nome amigável exibido no painel DEV
    label: str = ""

    # Chaves de credencial que o DEV preenche por revenda
    # Ex: ["ci", "cs"]  ou  ["secret_key", "public_key"]
    required_credentials: list[str] = []

    # Rótulo amigável de cada credencial (exibido no painel)
    credential_labels: dict[str, str] = {}

    # ============================================================
    # CREDENCIAIS
    # ============================================================

    @abstractmethod
    def validar_credenciais(self, creds: dict) -> dict:
        """
        Valida o FORMATO das credenciais (sem chamar API externa).

        Retorna: {"success": True}
              ou {"success": False, "error": "mensagem"}
        """
        ...

    @abstractmethod
    def testar_credenciais(self, creds: dict) -> dict:
        """
        Testa as credenciais contra a API real do provedor.

        Retorna: {"success": True, "message": "..."}
              ou {"success": False, "error": "..."}
        """
        ...

    # ============================================================
    # COBRANÇA
    # ============================================================

    @abstractmethod
    def criar_cobranca(
        self,
        creds: dict,
        valor: float,
        descricao: str,
        ref: str,
        **kwargs: Any,
    ) -> dict:
        """
        Cria uma cobrança PIX.

        Retorna (sucesso):
            {
              "success": True,
              "transaction_id": "...",
              "pix_code": "...",          # copia-e-cola
              "qr_code_url": "...",       # opcional (imagem)
              "valor": 5.00,
              "raw": {...},
            }

        Retorna (falha):
            {"success": False, "error": "codigo_erro", "detalhe": "..."}
        """
        ...

    @abstractmethod
    def verificar_pagamento(self, creds: dict, transaction_id: str) -> dict:
        """
        Consulta o status de uma cobrança.

        Retorna (sucesso):
            {
              "success": True,
              "status": "pending" | "paid" | "failed" | "canceled",
              "estado_raw": "...",
              "raw": {...},
            }

        Retorna (falha):
            {"success": False, "error": "codigo_erro"}
        """
        ...


# ============================================================
# HELPERS COMPARTILHADOS
# ============================================================

def normalizar_status(status_raw: str) -> str:
    """
    Converte status brutos de diferentes provedores para o padrão
    interno do sistema: paid | pending | failed | canceled
    """
    s = (status_raw or "").strip().lower()

    if s in (
        "paid", "approved", "succeeded", "completed",
        "confirmed", "pago", "completo",
    ):
        return "paid"

    if s in (
        "pending", "waiting", "processing",
        "aguardando", "pendente", "requires_action",
        "requires_payment_method", "requires_confirmation",
    ):
        return "pending"

    if s in (
        "failed", "refused", "recusado", "falhou",
        "falha", "canceled_by_customer",
    ):
        return "failed"

    if s in ("expired", "expirado", "canceled", "cancelled"):
        return "canceled"

    return "pending"


def mascarar_credencial(valor: str) -> str:
    """Mostra só começo/fim de uma credencial."""
    if not valor or len(valor) < 10:
        return "***"
    return f"{valor[:6]}...{valor[-4:]}"