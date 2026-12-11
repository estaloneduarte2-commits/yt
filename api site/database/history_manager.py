# database/history_manager.py
# ============================================================
# MOCK — Substitui o history_manager real
# ============================================================

class _HistoryManagerMock:
    def add_link(self, *args, **kwargs):
        return True

    def add_hbo_activation(self, *args, **kwargs):
        return True

    def add_cr_activation(self, *args, **kwargs):
        return True

    def add_claro_activation(self, *args, **kwargs):
        return True

    def get_history(self, *args, **kwargs):
        return []


history_manager = _HistoryManagerMock()