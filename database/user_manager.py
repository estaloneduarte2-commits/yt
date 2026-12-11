# database/user_manager.py
# ============================================================
# MOCK — Substitui o user_manager real
# ============================================================
# Os engines chamam um.get_user(), um.remove_balance(), etc.
# Aqui retornamos dados fictícios pra não quebrar.
# ============================================================

from threading import Lock


class _UserManagerMock:
    def __init__(self):
        self._lock = Lock()
        self._users = {}

    def get_user(self, user_id):
        """Retorna usuário fictício com saldo 'infinito'."""
        return {
            "id": user_id,
            "username": f"user_{user_id}",
            "first_name": f"User{user_id}",
            "balance": 9999.00,       # saldo alto (mock)
            "total_spent": 0.0,
        }

    def add_balance(self, user_id, valor):
        return True

    def remove_balance(self, user_id, valor):
        """Sempre retorna True (não debita de verdade)."""
        return True

    def save_users(self):
        return True

    def users(self):
        return {}

    def get_all_users(self):
        return []


# Instância global (o engine usa `um.get_user()`)
user_manager = _UserManagerMock()