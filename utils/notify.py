# utils/notify.py
# ============================================================
# MOCK — Substitui o notify real
# ============================================================

async def notify_link_generated(*args, **kwargs):
    """Não notifica ninguém (mock)."""
    return True


async def notify_admin(*args, **kwargs):
    return True


def send_notification(*args, **kwargs):
    return True