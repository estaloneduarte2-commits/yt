# handlers/admin/config_dynamic.py
# ============================================================
# MOCK — Substitui o config_dynamic real
# ============================================================

def load_dynamic_config():
    return {
        "admin_ids": [],
        "netflix_prices": {
            "basic": 0.25,
            "standard": 0.50,
            "premium": 1.00,
            "premium_br": 2.00,
            "premium_en": 1.00,
            "premium_es": 1.00,
        },
    }


def get_netflix_prices():
    return {
        "basic": 0.25,
        "standard": 0.50,
        "premium": 1.00,
        "premium_br": 2.00,
        "premium_en": 1.00,
        "premium_es": 1.00,
    }


def get_admin_ids():
    return []


def save_dynamic_config(*args, **kwargs):
    return True