# core/migrations_mensalidade.py
# ============================================================
# Migração automática do sistema de MENSALIDADE
# ============================================================
# Roda 1x no startup. É IDEMPOTENTE (pode rodar várias vezes).
#
# O que faz:
#   1. Adiciona colunas em `revendas` (se não existirem)
#   2. Cria tabelas `pagamentos_mensalidade` e `cobrancas`
#   3. Migra revendas antigas → status = 'aguardando_ativacao'
#
# ⚠️ NÃO altera nada em revendas que já têm status definido
# ============================================================

import sqlite3
from datetime import datetime

from config import DB_PATH


# ============================================================
# CONSTANTES
# ============================================================

MENSALIDADE_PADRAO = 20.00
STATUS_AGUARDANDO = "aguardando_ativacao"


# ============================================================
# HELPERS
# ============================================================

def _conn():
    conn = sqlite3.connect(str(DB_PATH), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _agora() -> str:
    return datetime.now().isoformat()


# ============================================================
# STEP 1: ADICIONAR COLUNAS EM `revendas`
# ============================================================

def _adicionar_colunas_revendas(conn) -> int:
    """
    Adiciona as colunas de mensalidade em `revendas`.
    SQLite não tem "ADD COLUMN IF NOT EXISTS", então
    tentamos e ignoramos erro se já existir.
    """
    colunas = [
        ("mensalidade_valor", f"REAL DEFAULT {MENSALIDADE_PADRAO}"),
        ("mensalidade_vencimento", "TEXT"),
        ("mensalidade_status", f"TEXT DEFAULT '{STATUS_AGUARDANDO}'"),
        ("mensalidade_ativada_em", "TEXT"),
    ]

    adicionadas = 0

    for nome, tipo in colunas:
        try:
            conn.execute(f"ALTER TABLE revendas ADD COLUMN {nome} {tipo}")
            adicionadas += 1
            print(f"   ✅ Coluna criada: revendas.{nome}", flush=True)
        except sqlite3.OperationalError as e:
            if "duplicate column" in str(e).lower():
                pass  # já existe
            else:
                print(f"   ⚠️ Erro ao criar coluna {nome}: {e}", flush=True)

    return adicionadas


# ============================================================
# STEP 2: CRIAR TABELAS NOVAS
# ============================================================

def _criar_tabela_pagamentos(conn):
    """Histórico de pagamentos de mensalidade."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS pagamentos_mensalidade (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            revenda_id          INTEGER NOT NULL,
            valor               REAL NOT NULL,
            tipo                TEXT NOT NULL,
            observacao          TEXT,
            comprovante_txid    TEXT,
            criado_em           TEXT NOT NULL,
            FOREIGN KEY (revenda_id) REFERENCES revendas(id) ON DELETE CASCADE
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_pag_mens_rev ON pagamentos_mensalidade(revenda_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_pag_mens_data ON pagamentos_mensalidade(criado_em)"
    )
    print("   ✅ Tabela criada: pagamentos_mensalidade", flush=True)


def _criar_tabela_cobrancas(conn):
    """Cobranças PIX geradas (pendentes/confirmadas)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS cobrancas (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            revenda_id          INTEGER NOT NULL,
            valor               REAL NOT NULL,
            transaction_id      TEXT UNIQUE NOT NULL,
            pix_code            TEXT,
            status              TEXT DEFAULT 'pending',
            criado_em           TEXT NOT NULL,
            pago_em             TEXT,
            FOREIGN KEY (revenda_id) REFERENCES revendas(id) ON DELETE CASCADE
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cobr_rev ON cobrancas(revenda_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cobr_status ON cobrancas(status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cobr_tx ON cobrancas(transaction_id)"
    )
    print("   ✅ Tabela criada: cobrancas", flush=True)


# ============================================================
# STEP 3: MIGRAR REVENDAS ANTIGAS
# ============================================================

def _migrar_revendas(conn) -> dict:
    """
    Coloca todas as revendas sem status definido em 'aguardando_ativacao'.
    Revendas com status 'em_dia' ou 'vencida' NÃO são tocadas.
    """
    agora = _agora()

    row = conn.execute("""
        SELECT COUNT(*) AS n FROM revendas
        WHERE mensalidade_status IS NULL
           OR mensalidade_status NOT IN ('em_dia', 'vencida', 'aguardando_ativacao')
    """).fetchone()
    pendentes = row["n"] if row else 0

    if pendentes == 0:
        return {"migradas": 0, "ja_migradas": True}

    conn.execute("""
        UPDATE revendas
        SET mensalidade_status = ?,
            mensalidade_valor = COALESCE(mensalidade_valor, ?)
        WHERE mensalidade_status IS NULL
           OR mensalidade_status NOT IN ('em_dia', 'vencida', 'aguardando_ativacao')
    """, (STATUS_AGUARDANDO, MENSALIDADE_PADRAO))

    # Registra log de auditoria
    revendas_migradas = conn.execute("""
        SELECT id, slug FROM revendas
        WHERE mensalidade_status = ?
    """, (STATUS_AGUARDANDO,)).fetchall()

    for r in revendas_migradas:
        try:
            conn.execute("""
                INSERT INTO logs (revenda_id, acao, detalhes, criado_em)
                VALUES (?, 'migracao_mensalidade', ?, ?)
            """, (
                r["id"],
                f"Revenda migrada para {STATUS_AGUARDANDO}. Aguardando DEV iniciar.",
                agora,
            ))
        except Exception:
            pass  # se logs não existir, ignora

    print(f"   ✅ {pendentes} revenda(s) migrada(s) → {STATUS_AGUARDANDO}", flush=True)
    return {"migradas": pendentes, "ja_migradas": False}


# ============================================================
# RUNNER PRINCIPAL
# ============================================================

def rodar_migracoes() -> dict:
    """
    Roda todas as migrações. Retorna dict com resultado.
    É seguro chamar múltiplas vezes.
    """
    print()
    print("=" * 60)
    print("  🗄️  MIGRAÇÃO — Sistema de Mensalidade")
    print("=" * 60)

    resultado = {
        "ok": False,
        "colunas_adicionadas": 0,
        "tabelas_criadas": [],
        "revendas_migradas": 0,
        "erro": None,
    }

    conn = None
    try:
        conn = _conn()

        # STEP 1: colunas em revendas
        print("📌 Step 1/3: Colunas em `revendas`...", flush=True)
        cols = _adicionar_colunas_revendas(conn)
        resultado["colunas_adicionadas"] = cols
        if cols == 0:
            print("   ℹ️  Todas as colunas já existiam", flush=True)

        # STEP 2: novas tabelas
        print("📌 Step 2/3: Tabelas novas...", flush=True)
        _criar_tabela_pagamentos(conn)
        resultado["tabelas_criadas"].append("pagamentos_mensalidade")
        _criar_tabela_cobrancas(conn)
        resultado["tabelas_criadas"].append("cobrancas")

        # STEP 3: migrar revendas
        print("📌 Step 3/3: Migrando revendas antigas...", flush=True)
        mig = _migrar_revendas(conn)
        resultado["revendas_migradas"] = mig.get("migradas", 0)
        if mig.get("ja_migradas"):
            print("   ℹ️  Nenhuma revenda pendente de migração", flush=True)

        conn.commit()
        resultado["ok"] = True

        print()
        print(f"✅ Migração concluída: {cols} coluna(s), 2 tabela(s), {resultado['revendas_migradas']} revenda(s)")
        print("=" * 60)
        print()

    except Exception as e:
        resultado["erro"] = str(e)
        print(f"❌ Erro na migração: {e}", flush=True)
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
    finally:
        if conn:
            conn.close()

    return resultado


# ============================================================
# EXECUÇÃO DIRETA (pra testar)
# ============================================================

if __name__ == "__main__":
    r = rodar_migracoes()
    print(f"\nResultado: {r}")