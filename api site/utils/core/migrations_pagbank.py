# core/migrations_pagbank.py
# ============================================================
# Migração idempotente para suporte ao PagBank no SQLite
# ============================================================

import sqlite3
from typing import Optional, Dict

from config import DB_PATH


def _get_colunas(conn: sqlite3.Connection, tabela: str) -> set:
    rows = conn.execute(f"PRAGMA table_info({tabela})").fetchall()
    return {row[1] for row in rows}


def rodar_migracoes() -> Dict:
    """
    Executa alterações de schema de forma segura e idempotente.
    Pode rodar em toda inicialização do bot sem efeitos colaterais.
    """
    try:
        conn = sqlite3.connect(str(DB_PATH), timeout=30)
        conn.row_factory = sqlite3.Row

        colunas_rev = _get_colunas(conn, "revendas")

        if "gateway_pagamento" not in colunas_rev:
            conn.execute("ALTER TABLE revendas ADD COLUMN gateway_pagamento TEXT DEFAULT 'pagbank'")
        if "pagbank_token" not in colunas_rev:
            conn.execute("ALTER TABLE revendas ADD COLUMN pagbank_token TEXT")
        if "pagbank_env" not in colunas_rev:
            conn.execute("ALTER TABLE revendas ADD COLUMN pagbank_env TEXT DEFAULT 'production'")

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_compras_payment_id ON compras(payment_id)"
        )

        conn.commit()
        conn.close()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "erro": str(e)}


def get_compra_por_payment_id(payment_id: str) -> Optional[Dict]:
    """Busca uma compra pelo ID do pedido PagBank (ORDE_...) ou transaction_id."""
    if not payment_id:
        return None
    try:
        conn = sqlite3.connect(str(DB_PATH), timeout=30)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM compras WHERE payment_id = ? ORDER BY id DESC LIMIT 1",
            (str(payment_id).strip(),),
        ).fetchone()
        conn.close()
        return dict(row) if row else None
    except Exception:
        return None


def set_revenda_pagbank(
    revenda_id: int,
    token: str,
    env: str = "production",
    gateway: str = "pagbank",
) -> bool:
    """Atualiza token PagBank e ambiente de uma revenda diretamente no SQLite."""
    try:
        env_clean = "sandbox" if str(env).strip().lower() == "sandbox" else "production"
        gw_clean = "mistic" if str(gateway).strip().lower() == "mistic" else "pagbank"
        conn = sqlite3.connect(str(DB_PATH), timeout=30)
        conn.execute(
            """
            UPDATE revendas
               SET pagbank_token = ?,
                   pagbank_env = ?,
                   gateway_pagamento = ?
             WHERE id = ?
            """,
            (str(token).strip(), env_clean, gw_clean, int(revenda_id)),
        )
        conn.commit()
        conn.close()
        from core import payment_manager
        payment_manager.invalidar_cache(revenda_id)
        return True
    except Exception:
        return False
