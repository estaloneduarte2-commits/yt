# database/affiliate_manager.py
# ============================================================
# MOCK — Substitui o affiliate_manager real
# ============================================================

class _AffiliateManagerMock:
    def get_referrer(self, user_id):
        return None

    def add_commission(self, *args, **kwargs):
        return True

    def get_balance(self, *args, **kwargs):
        return 0.0


affiliate_manager = _AffiliateManagerMock()