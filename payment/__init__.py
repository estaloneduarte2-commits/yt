# payment/__init__.py
# ============================================================
# Factory e registro dos módulos de pagamento
# ============================================================
# O resto do sistema importa APENAS daqui:
#
#   from payment import get_module, listar_modulos
#
# Nunca importe Mistic/Stripe diretamente fora deste pacote.
# ============================================================

from .base import PaymentModule, normalizar_status, mascarar_credencial
from .mistic import MisticModule
from .stripe import StripeModule


# ============================================================
# REGISTRO
# ============================================================

_MODULES: dict[str, PaymentModule] = {
    "mistic": MisticModule(),
    "stripe": StripeModule(),
}

# Módulo padrão quando nada foi configurado na revenda
DEFAULT_MODULE = "mistic"


# ============================================================
# API PÚBLICA
# ============================================================

def get_module(name: str) -> PaymentModule:
    """
    Retorna a instância do módulo pelo nome.
    Fallback: módulo padrão (mistic) se o nome não existir.
    """
    if not name:
        return _MODULES[DEFAULT_MODULE]

    key = str(name).strip().lower()
    return _MODULES.get(key, _MODULES[DEFAULT_MODULE])


def existe_modulo(name: str) -> bool:
    """True se o módulo está registrado."""
    return bool(name) and str(name).strip().lower() in _MODULES


def listar_modulos() -> list[dict]:
    """
    Lista todos os módulos registrados.
    Usado pelo painel DEV para montar os botões.

    Retorna:
        [
          {
            "name": "mistic",
            "label": "MisticPay",
            "required_credentials": ["ci", "cs"],
            "credential_labels": {"ci": "...", "cs": "..."},
          },
          ...
        ]
    """
    return [
        {
            "name": m.name,
            "label": m.label,
            "required_credentials": list(m.required_credentials),
            "credential_labels": dict(m.credential_labels),
        }
        for m in _MODULES.values()
    ]


def nomes_modulos() -> list[str]:
    """Lista só os nomes internos (ex: ["mistic", "stripe"])."""
    return list(_MODULES.keys())


# ============================================================
# EXPORTS
# ============================================================

__all__ = [
    "PaymentModule",
    "get_module",
    "existe_modulo",
    "listar_modulos",
    "nomes_modulos",
    "normalizar_status",
    "mascarar_credencial",
    "DEFAULT_MODULE",
]