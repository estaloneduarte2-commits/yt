# core/migrations_payment.py
# ============================================================
# Migração do sistema de pagamento descentralizado
# ============================================================
# IDEMPOTENTE — pode rodar quantas vezes quiser.
#
# O que faz:
#   1. Adiciona coluna revendas.payment_module     (TEXT, default 'mistic')
#   2. Adiciona coluna revendas.payment_creds_json (TEXT, nullable)
#   3. Copia mistic_ci/mistic_cs → payment_creds_json
#      (só nas revendas que ainda não têm payment_creds_json)
#   4. Garante índice em payment_module (facilita filtros do painel)
#
# NÃO altera nada das colunas antigas (mistic_ci/mistic_cs continuam
# lá como fallback legado).
# ============================================================

import json
from datetime import datetime

from config import DB_PATH


def _conn():
    """Conexão SQLite direta (evita import circular com core.database)."""
    import sqlite3
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _coluna_existe(conn, tabela: str, coluna: str) -> bool:
    """Verifica se uma coluna já existe na tabela."""
    try:
        rows = conn.execute(f"PRAGMA table_info({tabela})").fetchall()
        return any(r["name"] == coluna for r in rows)
    except Exception:
        return False


def _adicionar_coluna(conn, tabela: str, coluna: str, definicao: str) -> bool:
    """
    Adiciona coluna se não existir.
    Retorna True se adicionou, False se já existia.
    """
    if _coluna_existe(conn, tabela, coluna):
        return False

    try:
        conn.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {definicao}")
        conn.commit()
        return True
    except Exception as e:
        # SQLite não suporta IF NOT EXISTS em ADD COLUMN em versões antigas
        if "duplicate column" in str(e).lower():
            return False
        raise


def _migrar_credenciais_legado(conn) -> int:
    """
    Copia mistic_ci/mistic_cs → payment_creds_json
    para revendas que:
      - têm payment_creds_json NULL/vazio
      - têm mistic_ci e mistic_cs preenchidos
      - payment_module = 'mistic' (ou NULL)

    Retorna o número de revendas migradas.
    """
    try:
        rows = conn.execute(
            """
            SELECT id, mistic_ci, mistic_cs
            FROM revendas
            WHERE (payment_creds_json IS NULL OR payment_creds_json = '')
              AND mistic_ci IS NOT NULL
              AND mistic_cs IS NOT NULL
              AND (payment_module IS NULL OR payment_module = 'mistic')
            """
        ).fetchall()
    except Exception:
        return 0

    if not rows:
        return 0

    migradas = 0
    for r in rows:
        creds = {"ci": r["mistic_ci"], "cs": r["mistic_cs"]}
        try:
            conn.execute(
                """
                UPDATE revendas
                SET payment_module = 'mistic',
                    payment_creds_json = ?
                WHERE id = ?
                """,
                (json.dumps(creds, ensure_ascii=False), r["id"]),
            )
            migradas += 1
        except Exception as e:
            print(f"⚠️ Falha ao migrar revenda {r['id']}: {e}", flush=True)

    if migradas > 0:
        conn.commit()

    return migradas


def _criar_indice(conn) -> bool:
    """Cria índice em payment_module (se não existir)."""
    try:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_revendas_payment_module "
            "ON revendas(payment_module)"
        )
        conn.commit()
        return True
    except Exception:
        return False


# ============================================================
# FUNÇÃO PRINCIPAL
# ============================================================

def rodar_migracoes_payment() -> dict:
    """
    Roda todas as migrações do sistema de pagamento.
    Retorna: {"ok": bool, "erro": str|None, "detalhes": {...}}
    """
    resultado = {
        "ok": False,
        "erro": None,
        "detalhes": {
            "coluna_payment_module": None,
            "coluna_payment_creds_json": None,
            "credenciais_migradas": 0,
            "indice_criado": False,
        },
    }

    conn = None
    try:
        conn = _conn()

        # 1) Coluna payment_module
        add1 = _adicionar_coluna(
            conn, "revendas", "payment_module", "TEXT DEFAULT 'mistic'"
        )
        resultado["detalhes"]["coluna_payment_module"] = (
            "criada" if add1 else "ja_existia"
        )

        # 2) Coluna payment_creds_json
        add2 = _adicionar_coluna(
            conn, "revendas", "payment_creds_json", "TEXT"
        )
        resultado["detalhes"]["coluna_payment_creds_json"] = (
            "criada" if add2 else "ja_existia"
        )

        # 3) Preencher payment_module = 'mistic' onde NULL
        try:
            conn.execute(
                "UPDATE revendas SET payment_module = 'mistic' "
                "WHERE payment_module IS NULL OR payment_module = ''"
            )
            conn.commit()
        except Exception:
            pass

        # 4) Migrar credenciais legado
        resultado["detalhes"]["credenciais_migradas"] = _migrar_credenciais_legado(conn)

        # 5) Índice
        resultado["detalhes"]["indice_criado"] = _criar_indice(conn)

        # 6) Log
        try:
            conn.execute(
                """
                INSERT INTO logs (acao, detalhes, criado_em)
                VALUES (?, ?, ?)
                """,
                (
                    "migracao_payment",
                    json.dumps(resultado["detalhes"], ensure_ascii=False),
                    datetime.now().isoformat(),
                ),
            )
            conn.commit()
        except Exception:
            # Se tabela logs não existir ou schema diferente, ignora
            pass

        resultado["ok"] = True
        return resultado

    except Exception as e:
        resultado["erro"] = str(e)
        return resultado

    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


# ============================================================
# CLI (opcional — testar manualmente)
# ============================================================

if __name__ == "__main__":
    print("🗄️ Rodando migração de payment...")
    r = rodar_migracoes_payment()
    if r["ok"]:
        print("✅ Migração OK")
        for k, v in r["detalhes"].items():
            print(f"   • {k}: {v}")
    else:
        print(f"❌ Erro: {r['erro']}")