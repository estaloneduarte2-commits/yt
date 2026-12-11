# handlers/netflix/integration.py
# ============================================================
# MOCK — Adapters pro cookie_engine do Netflix
# ============================================================

class _UserManagerAdapterMock:
    @staticmethod
    def get(user_id):
        return {
            "id": user_id,
            "username": f"user_{user_id}",
            "first_name": f"User{user_id}",
            "balance": 9999.00,
        }

    @staticmethod
    def add_balance(user_id, valor):
        return True

    @staticmethod
    def remove_balance(user_id, valor):
        return True

    @staticmethod
    def save():
        return True

    @staticmethod
    def users():
        return {}


class _AffiliateManagerAdapterMock:
    @staticmethod
    def get_referrer(user_id):
        return None

    @staticmethod
    def add_commission(*args, **kwargs):
        return True


UserManagerAdapter = _UserManagerAdapterMock()
AffiliateManagerAdapter = _AffiliateManagerAdapterMock()