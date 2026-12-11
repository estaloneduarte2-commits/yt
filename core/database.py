# core/database.py
# ============================================================
# Banco de dados SQLite — Revendas, Usuários, Compras, Logs, Acertos
# ============================================================

import sqlite3
import json
import secrets
import hashlib
import threading
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any

from config import DB_PATH, DATA_DIR, JANELA_REATIVACAO_DIAS_PADRAO, MAX_REATIVACOES_POR_COMPRA


# ============================================================
# CONEXÃO THREAD-SAFE
# ============================================================

_LOCK = threading.RLock()


def _conn() -> sqlite3.Connection:
    """Cria uma conexão nova. Use sempre com 'with'."""
    conn = sqlite3.connect(str(DB_PATH), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


# ============================================================
# INICIALIZAÇÃO — CRIA TABELAS
# ============================================================

def init_db():
    """Cria todas as tabelas se não existirem."""
    with _LOCK:
        conn = _conn()
        try:
            cur = conn.cursor()

            # ─── REVENDAS ───
            cur.execute("""
                CREATE TABLE IF NOT EXISTS revendas (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug                TEXT UNIQUE NOT NULL,
                    nome                TEXT NOT NULL,
                    telegram_id         INTEGER UNIQUE NOT NULL,
                    telegram_username   TEXT,
                    mistic_ci           TEXT,
                    mistic_cs           TEXT,
                    janela_reativacao   INTEGER DEFAULT 10,
                    max_reativacoes     INTEGER DEFAULT 3,
                    link_suporte        TEXT,
                    link_grupo          TEXT,
                    status              TEXT DEFAULT 'ativo',
                    criado_em           TEXT NOT NULL,
                    atualizado_em       TEXT
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_revendas_slug ON revendas(slug)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_revendas_tg ON revendas(telegram_id)")

            # ─── MIGRAÇÃO: colunas de acerto ───
            for col_sql in [
                "ALTER TABLE revendas ADD COLUMN ultimo_acerto_em TEXT",
                "ALTER TABLE revendas ADD COLUMN total_devido REAL DEFAULT 0",
                "ALTER TABLE revendas ADD COLUMN total_pago REAL DEFAULT 0",
            ]:
                try:
                    cur.execute(col_sql)
                except Exception:
                    pass  # já existe

            # ─── PREÇOS POR REVENDA ───
            cur.execute("""
                CREATE TABLE IF NOT EXISTS precos (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    revenda_id          INTEGER NOT NULL,
                    produto             TEXT NOT NULL,
                    custo               REAL NOT NULL,
                    venda               REAL NOT NULL,
                    atualizado_em       TEXT NOT NULL,
                    UNIQUE(revenda_id, produto),
                    FOREIGN KEY (revenda_id) REFERENCES revendas(id) ON DELETE CASCADE
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_precos_rev ON precos(revenda_id)")

            # ─── USUÁRIOS (CLIENTES FINAIS) ───
            cur.execute("""
                CREATE TABLE IF NOT EXISTS usuarios (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    username            TEXT UNIQUE NOT NULL,
                    senha_hash          TEXT NOT NULL,
                    email               TEXT,
                    telegram_id         INTEGER,
                    revenda_id          INTEGER NOT NULL,
                    saldo               REAL DEFAULT 0,
                    status              TEXT DEFAULT 'ativo',
                    criado_em           TEXT NOT NULL,
                    ultimo_login        TEXT,
                    FOREIGN KEY (revenda_id) REFERENCES revendas(id) ON DELETE CASCADE
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_usuarios_username ON usuarios(username)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_usuarios_rev ON usuarios(revenda_id)")

            # ─── COMPRAS ───
            cur.execute("""
                CREATE TABLE IF NOT EXISTS compras (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    compra_uid          TEXT UNIQUE NOT NULL,
                    revenda_id          INTEGER NOT NULL,
                    usuario_id          INTEGER,
                    produto             TEXT NOT NULL,
                    codigo_cliente      TEXT,
                    valor_pago          REAL NOT NULL,
                    custo               REAL NOT NULL,
                    margem              REAL NOT NULL,
                    payment_id          TEXT,
                    status_pagamento    TEXT DEFAULT 'pending',
                    status_ativacao     TEXT DEFAULT 'pendente',
                    conta_usada         TEXT,
                    email_conta         TEXT,
                    pais                TEXT,
                    tentativas          INTEGER DEFAULT 0,
                    reativacoes_count   INTEGER DEFAULT 0,
                    data_expiracao_re   TEXT,
                    resultado_json      TEXT,
                    criado_em           TEXT NOT NULL,
                    pago_em             TEXT,
                    ativado_em          TEXT,
                    FOREIGN KEY (revenda_id) REFERENCES revendas(id) ON DELETE CASCADE,
                    FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE SET NULL
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_compras_rev ON compras(revenda_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_compras_uid ON compras(compra_uid)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_compras_user ON compras(usuario_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_compras_status ON compras(status_ativacao)")

            # ─── REATIVAÇÕES (histórico) ───
            cur.execute("""
                CREATE TABLE IF NOT EXISTS reativacoes (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    compra_id           INTEGER NOT NULL,
                    tipo                TEXT NOT NULL,
                    codigo_antigo       TEXT,
                    codigo_novo         TEXT,
                    conta_antiga        TEXT,
                    conta_nova          TEXT,
                    criado_em           TEXT NOT NULL,
                    FOREIGN KEY (compra_id) REFERENCES compras(id) ON DELETE CASCADE
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_reac_compra ON reativacoes(compra_id)")

            # ─── LOGS DE AÇÕES ───
            cur.execute("""
                CREATE TABLE IF NOT EXISTS logs (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    revenda_id          INTEGER,
                    usuario_id          INTEGER,
                    acao                TEXT NOT NULL,
                    detalhes            TEXT,
                    ip                  TEXT,
                    criado_em           TEXT NOT NULL
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_logs_rev ON logs(revenda_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_logs_data ON logs(criado_em)")

            # ─── SESSÕES DE CLIENTES (login no site) ───
            cur.execute("""
                CREATE TABLE IF NOT EXISTS sessoes (
                    token               TEXT PRIMARY KEY,
                    usuario_id          INTEGER NOT NULL,
                    criado_em           TEXT NOT NULL,
                    expira_em           TEXT NOT NULL,
                    ip                  TEXT,
                    FOREIGN KEY (usuario_id) REFERENCES usuarios(id) ON DELETE CASCADE
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_sessoes_user ON sessoes(usuario_id)")

            # ─── ACERTOS (fechamento de conta com a revenda) ───
            cur.execute("""
                CREATE TABLE IF NOT EXISTS acertos (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    revenda_id          INTEGER NOT NULL,
                    valor_total         REAL NOT NULL,
                    custo_total         REAL NOT NULL,
                    qtd_ativacoes       INTEGER NOT NULL,
                    qtd_reativacoes     INTEGER NOT NULL,
                    periodo_inicio      TEXT,
                    periodo_fim         TEXT NOT NULL,
                    observacao          TEXT,
                    criado_em           TEXT NOT NULL,
                    FOREIGN KEY (revenda_id) REFERENCES revendas(id) ON DELETE CASCADE
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_acertos_rev ON acertos(revenda_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_acertos_data ON acertos(criado_em)")

            # ─── 🆕 MENSALIDADE: PAGAMENTOS ───
            cur.execute("""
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
            cur.execute("CREATE INDEX IF NOT EXISTS idx_pag_mens_rev ON pagamentos_mensalidade(revenda_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_pag_mens_data ON pagamentos_mensalidade(criado_em)")

            # ─── 🆕 MENSALIDADE: COBRANÇAS PIX ───
            cur.execute("""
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
            cur.execute("CREATE INDEX IF NOT EXISTS idx_cobr_rev ON cobrancas(revenda_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_cobr_status ON cobrancas(status)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_cobr_tx ON cobrancas(transaction_id)")

            # ─── 🆕 MENSALIDADE: colunas em revendas ───
            for col_sql in [
                "ALTER TABLE revendas ADD COLUMN mensalidade_valor REAL DEFAULT 20.0",
                "ALTER TABLE revendas ADD COLUMN mensalidade_vencimento TEXT",
                "ALTER TABLE revendas ADD COLUMN mensalidade_status TEXT DEFAULT 'aguardando_ativacao'",
                "ALTER TABLE revendas ADD COLUMN mensalidade_ativada_em TEXT",
            ]:
                try:
                    cur.execute(col_sql)
                except Exception:
                    pass  # já existe

            # ─── 🆕 PAYMENT: colunas em revendas ───
            for col_sql in [
                "ALTER TABLE revendas ADD COLUMN payment_module TEXT DEFAULT 'mistic'",
                "ALTER TABLE revendas ADD COLUMN payment_creds_json TEXT",
            ]:
                try:
                    cur.execute(col_sql)
                except Exception:
                    pass  # já existe

            conn.commit()
            print("✅ Banco de dados inicializado.")

        except Exception as e:
            print(f"❌ Erro ao inicializar DB: {e}")
            raise
        finally:
            conn.close()


# ============================================================
# HELPERS
# ============================================================

def _agora() -> str:
    return datetime.now().isoformat()


def _hash_senha(senha: str) -> str:
    """Hash simples com SHA256 + salt."""
    salt = "revendabot_salt_v1"
    return hashlib.sha256(f"{salt}{senha}".encode()).hexdigest()


def verificar_senha(senha: str, hash_armazenado: str) -> bool:
    return _hash_senha(senha) == hash_armazenado


def gerar_token_sessao() -> str:
    return secrets.token_urlsafe(32)


def gerar_compra_uid() -> str:
    return "c" + secrets.token_hex(6)


# ============================================================
# REVENDAS
# ============================================================

def criar_revenda(
    slug: str,
    nome: str,
    telegram_id: int,
    telegram_username: str = None,
    mistic_ci: str = None,
    mistic_cs: str = None,
    janela_reativacao: int = JANELA_REATIVACAO_DIAS_PADRAO,
    max_reativacoes: int = MAX_REATIVACOES_POR_COMPRA,
    link_suporte: str = None,
    link_grupo: str = None,
) -> Optional[int]:
    """Cria revenda. Retorna ID ou None se slug/tg_id já existe."""
    with _LOCK:
        conn = _conn()
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO revendas (
                    slug, nome, telegram_id, telegram_username,
                    mistic_ci, mistic_cs, janela_reativacao, max_reativacoes,
                    link_suporte, link_grupo,
                    status, criado_em,
                    mensalidade_valor, mensalidade_status,
                    payment_module
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ativo', ?, 20.0, 'em_dia', 'mistic')
            """, (
                slug.lower().strip(), nome.strip(), telegram_id,
                telegram_username, mistic_ci, mistic_cs,
                janela_reativacao, max_reativacoes,
                link_suporte, link_grupo,
                _agora()
            ))
            conn.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError:
            return None
        finally:
            conn.close()


def get_revenda_por_id(revenda_id: int) -> Optional[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute(
                "SELECT * FROM revendas WHERE id = ?", (revenda_id,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def get_revenda_por_slug(slug: str) -> Optional[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute(
                "SELECT * FROM revendas WHERE slug = ?", (slug.lower().strip(),)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def get_revenda_por_telegram(telegram_id: int) -> Optional[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute(
                "SELECT * FROM revendas WHERE telegram_id = ?", (telegram_id,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def listar_revendas(status: str = None) -> List[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            if status:
                rows = conn.execute(
                    "SELECT * FROM revendas WHERE status = ? ORDER BY criado_em DESC",
                    (status,)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM revendas ORDER BY criado_em DESC"
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def atualizar_revenda(revenda_id: int, **campos) -> bool:
    """Atualiza campos específicos."""
    if not campos:
        return False

    campos["atualizado_em"] = _agora()
    set_clause = ", ".join(f"{k} = ?" for k in campos.keys())
    valores = list(campos.values()) + [revenda_id]

    with _LOCK:
        conn = _conn()
        try:
            conn.execute(
                f"UPDATE revendas SET {set_clause} WHERE id = ?",
                valores
            )
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            conn.close()


def deletar_revenda(revenda_id: int) -> bool:
    with _LOCK:
        conn = _conn()
        try:
            conn.execute("DELETE FROM revendas WHERE id = ?", (revenda_id,))
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            conn.close()


def slug_disponivel(slug: str) -> bool:
    return get_revenda_por_slug(slug) is None


# ============================================================
# PREÇOS POR REVENDA
# ============================================================

def set_preco(revenda_id: int, produto: str, custo: float, venda: float) -> bool:
    """Insere ou atualiza preço."""
    with _LOCK:
        conn = _conn()
        try:
            conn.execute("""
                INSERT INTO precos (revenda_id, produto, custo, venda, atualizado_em)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(revenda_id, produto) DO UPDATE SET
                    custo = excluded.custo,
                    venda = excluded.venda,
                    atualizado_em = excluded.atualizado_em
            """, (revenda_id, produto, float(custo), float(venda), _agora()))
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            conn.close()


def get_preco(revenda_id: int, produto: str) -> Optional[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute("""
                SELECT custo, venda FROM precos
                WHERE revenda_id = ? AND produto = ?
            """, (revenda_id, produto)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def listar_precos_revenda(revenda_id: int) -> List[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            rows = conn.execute("""
                SELECT produto, custo, venda FROM precos
                WHERE revenda_id = ?
                ORDER BY produto
            """, (revenda_id,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# ============================================================
# USUÁRIOS (CLIENTES)
# ============================================================

def criar_usuario(
    username: str,
    senha: str,
    revenda_id: int,
    email: str = None,
    telegram_id: int = None,
) -> Optional[int]:
    with _LOCK:
        conn = _conn()
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO usuarios (
                    username, senha_hash, email, telegram_id,
                    revenda_id, saldo, status, criado_em
                ) VALUES (?, ?, ?, ?, ?, 0, 'ativo', ?)
            """, (
                username.lower().strip(), _hash_senha(senha),
                email, telegram_id, revenda_id, _agora()
            ))
            conn.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError:
            return None
        finally:
            conn.close()


def get_usuario_por_username(username: str) -> Optional[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute(
                "SELECT * FROM usuarios WHERE username = ?",
                (username.lower().strip(),)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def get_usuario(usuario_id: int) -> Optional[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute(
                "SELECT * FROM usuarios WHERE id = ?", (usuario_id,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def login_usuario(username: str, senha: str) -> Optional[Dict]:
    """Retorna dados do usuário se login OK, senão None."""
    user = get_usuario_por_username(username)
    if not user:
        return None
    if user["status"] != "ativo":
        return None
    if not verificar_senha(senha, user["senha_hash"]):
        return None

    with _LOCK:
        conn = _conn()
        try:
            conn.execute(
                "UPDATE usuarios SET ultimo_login = ? WHERE id = ?",
                (_agora(), user["id"])
            )
            conn.commit()
        finally:
            conn.close()

    return user


def add_saldo(usuario_id: int, valor: float) -> bool:
    with _LOCK:
        conn = _conn()
        try:
            conn.execute(
                "UPDATE usuarios SET saldo = saldo + ? WHERE id = ?",
                (float(valor), usuario_id)
            )
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            conn.close()


def remove_saldo(usuario_id: int, valor: float) -> bool:
    """Remove saldo só se tiver suficiente."""
    with _LOCK:
        conn = _conn()
        try:
            cur = conn.cursor()
            cur.execute(
                "UPDATE usuarios SET saldo = saldo - ? WHERE id = ? AND saldo >= ?",
                (float(valor), usuario_id, float(valor))
            )
            conn.commit()
            return cur.rowcount > 0
        except Exception:
            return False
        finally:
            conn.close()


# ============================================================
# SESSÕES (login via API)
# ============================================================

def criar_sessao(usuario_id: int, dias: int = 7, ip: str = None) -> str:
    token = gerar_token_sessao()
    agora = datetime.now()
    expira = agora + timedelta(days=dias)

    with _LOCK:
        conn = _conn()
        try:
            conn.execute("""
                INSERT INTO sessoes (token, usuario_id, criado_em, expira_em, ip)
                VALUES (?, ?, ?, ?, ?)
            """, (token, usuario_id, agora.isoformat(), expira.isoformat(), ip))
            conn.commit()
            return token
        finally:
            conn.close()


def validar_sessao(token: str) -> Optional[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute("""
                SELECT s.*, u.username, u.revenda_id, u.saldo
                FROM sessoes s
                JOIN usuarios u ON u.id = s.usuario_id
                WHERE s.token = ?
            """, (token,)).fetchone()

            if not row:
                return None

            sessao = dict(row)
            if datetime.fromisoformat(sessao["expira_em"]) < datetime.now():
                conn.execute("DELETE FROM sessoes WHERE token = ?", (token,))
                conn.commit()
                return None

            return sessao
        finally:
            conn.close()


def deletar_sessao(token: str) -> bool:
    with _LOCK:
        conn = _conn()
        try:
            conn.execute("DELETE FROM sessoes WHERE token = ?", (token,))
            conn.commit()
            return True
        finally:
            conn.close()


# ============================================================
# COMPRAS
# ============================================================

def criar_compra(
    revenda_id: int,
    produto: str,
    valor_pago: float,
    custo: float,
    usuario_id: int = None,
    codigo_cliente: str = None,
    payment_id: str = None,
) -> Optional[str]:
    """Cria uma compra. Retorna o compra_uid."""
    compra_uid = gerar_compra_uid()
    margem = float(valor_pago) - float(custo)

    with _LOCK:
        conn = _conn()
        try:
            conn.execute("""
                INSERT INTO compras (
                    compra_uid, revenda_id, usuario_id, produto, codigo_cliente,
                    valor_pago, custo, margem, payment_id,
                    status_pagamento, status_ativacao, criado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 'pendente', ?)
            """, (
                compra_uid, revenda_id, usuario_id, produto, codigo_cliente,
                float(valor_pago), float(custo), margem, payment_id, _agora()
            ))
            conn.commit()
            return compra_uid
        except Exception as e:
            print(f"❌ Erro ao criar compra: {e}")
            return None
        finally:
            conn.close()


def get_compra(compra_uid: str) -> Optional[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute(
                "SELECT * FROM compras WHERE compra_uid = ?", (compra_uid,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def get_compra_por_id(compra_id: int) -> Optional[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute(
                "SELECT * FROM compras WHERE id = ?", (compra_id,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def atualizar_compra(compra_uid: str, **campos) -> bool:
    if not campos:
        return False

    set_clause = ", ".join(f"{k} = ?" for k in campos.keys())
    valores = list(campos.values()) + [compra_uid]

    with _LOCK:
        conn = _conn()
        try:
            conn.execute(
                f"UPDATE compras SET {set_clause} WHERE compra_uid = ?",
                valores
            )
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            conn.close()


def marcar_compra_paga(compra_uid: str, payment_id: str = None) -> bool:
    campos = {
        "status_pagamento": "paid",
        "pago_em": _agora(),
    }
    if payment_id:
        campos["payment_id"] = payment_id
    return atualizar_compra(compra_uid, **campos)


def marcar_compra_ativada(
    compra_uid: str,
    codigo_cliente: str,
    conta_usada: str,
    email_conta: str,
    pais: str,
    resultado: dict,
    tentativas: int,
) -> bool:
    """Marca compra como ativada e define janela de reativação."""
    compra = get_compra(compra_uid)
    if not compra:
        return False

    revenda = get_revenda_por_id(compra["revenda_id"])
    dias = revenda.get("janela_reativacao", JANELA_REATIVACAO_DIAS_PADRAO) if revenda else JANELA_REATIVACAO_DIAS_PADRAO

    expira = (datetime.now() + timedelta(days=dias)).isoformat()

    return atualizar_compra(
        compra_uid,
        status_ativacao="ativa",
        codigo_cliente=codigo_cliente,
        conta_usada=conta_usada,
        email_conta=email_conta,
        pais=pais,
        resultado_json=json.dumps(resultado, ensure_ascii=False),
        tentativas=tentativas,
        ativado_em=_agora(),
        data_expiracao_re=expira,
    )


def marcar_compra_falha(compra_uid: str, motivo: str) -> bool:
    return atualizar_compra(
        compra_uid,
        status_ativacao="falha",
        resultado_json=json.dumps({"erro": motivo}, ensure_ascii=False),
    )


# ============================================================
# LISTAGEM DE COMPRAS — FILTRANDO REATIVAÇÕES
# ============================================================

def listar_compras_revenda(
    revenda_id: int,
    limite: int = 50,
    offset: int = 0,
    incluir_reativacoes: bool = False,
) -> List[Dict]:
    """
    Lista compras da revenda.

    Por padrão, NÃO inclui compras de reativação
    (payment_id começando com 'reac_').
    """
    with _LOCK:
        conn = _conn()
        try:
            if incluir_reativacoes:
                query = """
                    SELECT c.*, u.username
                    FROM compras c
                    LEFT JOIN usuarios u ON u.id = c.usuario_id
                    WHERE c.revenda_id = ?
                    ORDER BY c.criado_em DESC
                    LIMIT ? OFFSET ?
                """
            else:
                query = """
                    SELECT c.*, u.username
                    FROM compras c
                    LEFT JOIN usuarios u ON u.id = c.usuario_id
                    WHERE c.revenda_id = ?
                      AND (c.payment_id IS NULL OR c.payment_id NOT LIKE 'reac_%')
                    ORDER BY c.criado_em DESC
                    LIMIT ? OFFSET ?
                """

            rows = conn.execute(query, (revenda_id, limite, offset)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def listar_compras_usuario(usuario_id: int, limite: int = 50) -> List[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            rows = conn.execute("""
                SELECT * FROM compras
                WHERE usuario_id = ?
                ORDER BY criado_em DESC
                LIMIT ?
            """, (usuario_id, limite)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def contar_compras_revenda(
    revenda_id: int,
    incluir_reativacoes: bool = False,
) -> Dict:
    """
    Retorna contagem de compras por status.

    Por padrão, NÃO conta as compras de reativação.
    """
    with _LOCK:
        conn = _conn()
        try:
            if incluir_reativacoes:
                filtro = "revenda_id = ?"
                params = (revenda_id,)
            else:
                filtro = "revenda_id = ? AND (payment_id IS NULL OR payment_id NOT LIKE 'reac_%')"
                params = (revenda_id,)

            row = conn.execute(f"""
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN status_ativacao = 'ativa' THEN 1 ELSE 0 END) AS ativas,
                    SUM(CASE WHEN status_ativacao = 'falha' THEN 1 ELSE 0 END) AS falhas,
                    SUM(CASE WHEN status_ativacao = 'pendente' THEN 1 ELSE 0 END) AS pendentes,
                    SUM(CASE WHEN status_pagamento = 'paid' THEN valor_pago ELSE 0 END) AS faturamento,
                    SUM(CASE WHEN status_pagamento = 'paid' THEN margem ELSE 0 END) AS margem_total
                FROM compras
                WHERE {filtro}
            """, params).fetchone()
            return dict(row) if row else {}
        finally:
            conn.close()


def contar_compras_por_produto(revenda_id: int) -> List[Dict]:
    """
    Retorna contagem e faturamento por produto.
    (inclui reativações — pra estatística do acerto)
    """
    with _LOCK:
        conn = _conn()
        try:
            rows = conn.execute("""
                SELECT
                    produto,
                    COUNT(*) AS total,
                    SUM(CASE WHEN status_ativacao = 'ativa' THEN 1 ELSE 0 END) AS ativas,
                    SUM(CASE WHEN status_pagamento = 'paid' THEN valor_pago ELSE 0 END) AS faturamento,
                    SUM(CASE WHEN status_pagamento = 'paid' THEN margem ELSE 0 END) AS margem
                FROM compras
                WHERE revenda_id = ?
                GROUP BY produto
                ORDER BY total DESC
            """, (revenda_id,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# ============================================================
# REATIVAÇÕES
# ============================================================

def registrar_reativacao(
    compra_id: int,
    tipo: str,
    codigo_antigo: str = None,
    codigo_novo: str = None,
    conta_antiga: str = None,
    conta_nova: str = None,
) -> bool:
    """tipo: 'reenvio' | 'nova_conta'"""
    with _LOCK:
        conn = _conn()
        try:
            conn.execute("""
                INSERT INTO reativacoes (
                    compra_id, tipo, codigo_antigo, codigo_novo,
                    conta_antiga, conta_nova, criado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                compra_id, tipo, codigo_antigo, codigo_novo,
                conta_antiga, conta_nova, _agora()
            ))

            conn.execute("""
                UPDATE compras
                SET reativacoes_count = reativacoes_count + 1
                WHERE id = ?
            """, (compra_id,))

            conn.commit()
            return True
        except Exception:
            return False
        finally:
            conn.close()


def listar_reativacoes(compra_id: int) -> List[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            rows = conn.execute("""
                SELECT * FROM reativacoes
                WHERE compra_id = ?
                ORDER BY criado_em DESC
            """, (compra_id,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# ============================================================
# POde_reativar — PERMITE COMPRA EM FALHA/PROCESSANDO SE FOI PAGA
# ============================================================

def pode_reativar(compra_uid: str) -> Dict:
    """
    Verifica se uma compra pode ser reativada.

    Permite reativar quando:
      - status_ativacao = 'ativa' (conta caiu, dentro da garantia)
      - status_ativacao = 'falha' E pagamento = 'paid' (cliente pagou mas não ativou)
      - status_ativacao = 'processando' E pagamento = 'paid' (travou no meio)
      - status_ativacao = 'pendente' E pagamento = 'paid' (nunca ativou)

    Retorna {"pode": bool, "motivo": str, "restantes": int, "is_falha_paga": bool}
    """
    compra = get_compra(compra_uid)
    if not compra:
        return {"pode": False, "motivo": "Compra não encontrada", "is_falha_paga": False}

    is_paga = compra["status_pagamento"] == "paid"
    status = compra["status_ativacao"]

    # COMPRA PAGA MAS NÃO ATIVADA → deixa ativar pelo suporte
    if is_paga and status in ("falha", "processando", "pendente"):
        return {
            "pode": True,
            "motivo": "Aguardando ativação",
            "restantes": 1,
            "modo": "nova_conta",
            "is_falha_paga": True,
        }

    # Compra não ativa → bloqueia
    if status != "ativa":
        return {
            "pode": False,
            "motivo": "Compra não está ativa",
            "is_falha_paga": False,
        }

    # Verifica expiração da garantia
    if compra["data_expiracao_re"]:
        expira = datetime.fromisoformat(compra["data_expiracao_re"])
        if datetime.now() > expira:
            return {
                "pode": False,
                "motivo": f"Janela de reativação expirou em {expira.strftime('%d/%m/%Y')}",
                "is_falha_paga": False,
            }

    # Verifica limite de reativações
    revenda = get_revenda_por_id(compra["revenda_id"])
    limite = revenda.get("max_reativacoes", MAX_REATIVACOES_POR_COMPRA) if revenda else MAX_REATIVACOES_POR_COMPRA

    if compra["reativacoes_count"] >= limite:
        return {
            "pode": False,
            "motivo": f"Limite de {limite} reativações atingido",
            "is_falha_paga": False,
        }

    return {
        "pode": True,
        "restantes": limite - compra["reativacoes_count"],
        "modo": "reenvio",
        "is_falha_paga": False,
    }


# ============================================================
# LOGS
# ============================================================

def add_log(
    acao: str,
    detalhes: str = None,
    revenda_id: int = None,
    usuario_id: int = None,
    ip: str = None,
):
    with _LOCK:
        conn = _conn()
        try:
            conn.execute("""
                INSERT INTO logs (revenda_id, usuario_id, acao, detalhes, ip, criado_em)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (revenda_id, usuario_id, acao, detalhes, ip, _agora()))
            conn.commit()
        except Exception:
            pass
        finally:
            conn.close()


def listar_logs(revenda_id: int = None, limite: int = 100) -> List[Dict]:
    with _LOCK:
        conn = _conn()
        try:
            if revenda_id:
                rows = conn.execute("""
                    SELECT * FROM logs
                    WHERE revenda_id = ?
                    ORDER BY criado_em DESC
                    LIMIT ?
                """, (revenda_id, limite)).fetchall()
            else:
                rows = conn.execute("""
                    SELECT * FROM logs
                    ORDER BY criado_em DESC
                    LIMIT ?
                """, (limite,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# ============================================================
# ESTATÍSTICAS GLOBAIS (DEV)
# ============================================================

def stats_globais() -> Dict:
    with _LOCK:
        conn = _conn()
        try:
            total_revendas = conn.execute(
                "SELECT COUNT(*) AS n FROM revendas"
            ).fetchone()["n"]

            revendas_ativas = conn.execute(
                "SELECT COUNT(*) AS n FROM revendas WHERE status = 'ativo'"
            ).fetchone()["n"]

            total_usuarios = conn.execute(
                "SELECT COUNT(*) AS n FROM usuarios"
            ).fetchone()["n"]

            row = conn.execute("""
                SELECT
                    COUNT(*) AS total_compras,
                    SUM(CASE WHEN status_pagamento = 'paid' THEN valor_pago ELSE 0 END) AS faturamento_total,
                    SUM(CASE WHEN status_pagamento = 'paid' THEN custo ELSE 0 END) AS custo_total,
                    SUM(CASE WHEN status_pagamento = 'paid' THEN margem ELSE 0 END) AS margem_total
                FROM compras
            """).fetchone()

            return {
                "total_revendas": total_revendas,
                "revendas_ativas": revendas_ativas,
                "total_usuarios": total_usuarios,
                "total_compras": row["total_compras"] or 0,
                "faturamento_total": row["faturamento_total"] or 0,
                "custo_total": row["custo_total"] or 0,
                "margem_total": row["margem_total"] or 0,
            }
        finally:
            conn.close()


# ============================================================
# ESTATÍSTICAS POR REVENDA (DEV)
# ============================================================

def stats_revenda_detalhado(revenda_id: int) -> Dict:
    """
    Retorna estatísticas completas de uma revenda específica:
    ativações, reativações, faturamento, custo, margem, taxa de sucesso.
    """
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute("""
                SELECT
                    COUNT(*) AS total_compras,
                    SUM(CASE WHEN status_pagamento = 'paid' THEN 1 ELSE 0 END) AS pagas,
                    SUM(CASE WHEN status_ativacao = 'ativa' THEN 1 ELSE 0 END) AS ativadas,
                    SUM(CASE WHEN status_ativacao = 'falha' THEN 1 ELSE 0 END) AS falhas,
                    SUM(CASE WHEN status_ativacao = 'pendente' THEN 1 ELSE 0 END) AS pendentes,
                    SUM(CASE WHEN status_ativacao = 'processando' THEN 1 ELSE 0 END) AS processando,
                    SUM(reativacoes_count) AS total_reativacoes,
                    SUM(CASE WHEN status_pagamento = 'paid' THEN valor_pago ELSE 0 END) AS faturamento,
                    SUM(CASE WHEN status_pagamento = 'paid' THEN custo ELSE 0 END) AS custo_total,
                    SUM(CASE WHEN status_pagamento = 'paid' THEN margem ELSE 0 END) AS margem_total
                FROM compras
                WHERE revenda_id = ?
            """, (revenda_id,)).fetchone()

            stats = dict(row) if row else {}

            reac_row = conn.execute("""
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN tipo = 'reenvio' THEN 1 ELSE 0 END) AS reenvios,
                    SUM(CASE WHEN tipo = 'nova_conta' THEN 1 ELSE 0 END) AS novas_contas
                FROM reativacoes r
                JOIN compras c ON c.id = r.compra_id
                WHERE c.revenda_id = ?
            """, (revenda_id,)).fetchone()

            stats["reac_total"] = (reac_row["total"] or 0) if reac_row else 0
            stats["reac_reenvios"] = (reac_row["reenvios"] or 0) if reac_row else 0
            stats["reac_novas_contas"] = (reac_row["novas_contas"] or 0) if reac_row else 0

            auto_row = conn.execute("""
                SELECT
                    SUM(CASE WHEN acao = 'suporte_auto_online' THEN 1 ELSE 0 END) AS auto_online,
                    SUM(CASE WHEN acao = 'suporte_auto_reativado' THEN 1 ELSE 0 END) AS auto_reativado,
                    SUM(CASE WHEN acao = 'suporte_auto_falha' THEN 1 ELSE 0 END) AS auto_falha
                FROM logs
                WHERE revenda_id = ?
            """, (revenda_id,)).fetchone()

            stats["auto_online"] = (auto_row["auto_online"] or 0) if auto_row else 0
            stats["auto_reativado"] = (auto_row["auto_reativado"] or 0) if auto_row else 0
            stats["auto_falha"] = (auto_row["auto_falha"] or 0) if auto_row else 0

            por_produto = conn.execute("""
                SELECT
                    produto,
                    COUNT(*) AS total,
                    SUM(CASE WHEN status_ativacao = 'ativa' THEN 1 ELSE 0 END) AS ativas,
                    SUM(CASE WHEN status_ativacao = 'falha' THEN 1 ELSE 0 END) AS falhas,
                    SUM(CASE WHEN status_pagamento = 'paid' THEN valor_pago ELSE 0 END) AS faturamento,
                    SUM(CASE WHEN status_pagamento = 'paid' THEN margem ELSE 0 END) AS margem
                FROM compras
                WHERE revenda_id = ?
                GROUP BY produto
                ORDER BY total DESC
            """, (revenda_id,)).fetchall()

            stats["por_produto"] = [dict(r) for r in por_produto]

            return stats

        finally:
            conn.close()


def stats_todas_revendas() -> List[Dict]:
    """Retorna stats resumidas de todas as revendas."""
    with _LOCK:
        conn = _conn()
        try:
            rows = conn.execute("""
                SELECT
                    r.id,
                    r.slug,
                    r.nome,
                    r.status,
                    COUNT(c.id) AS total_compras,
                    SUM(CASE WHEN c.status_ativacao = 'ativa' THEN 1 ELSE 0 END) AS ativadas,
                    SUM(CASE WHEN c.status_pagamento = 'paid' THEN c.valor_pago ELSE 0 END) AS faturamento,
                    SUM(c.reativacoes_count) AS reativacoes
                FROM revendas r
                LEFT JOIN compras c ON c.revenda_id = r.id
                GROUP BY r.id
                ORDER BY faturamento DESC
            """).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# ============================================================
# ACERTOS — fechamento de conta com a revenda
# ============================================================

def resumo_para_acerto(revenda_id: int) -> Dict:
    """
    Mostra quanto a revenda deve desde o último acerto.

    Conta:
      - Todas as compras PAGAS e ATIVAS depois do último acerto
      - Inclui as compras de reativação (payment_id LIKE 'reac_%')
    """
    with _LOCK:
        conn = _conn()
        try:
            revenda = conn.execute(
                "SELECT ultimo_acerto_em, total_devido, total_pago FROM revendas WHERE id = ?",
                (revenda_id,)
            ).fetchone()

            if not revenda:
                return {}

            ultimo_acerto = revenda["ultimo_acerto_em"]

            if ultimo_acerto:
                row = conn.execute("""
                    SELECT
                        COUNT(*) AS qtd_total,
                        SUM(CASE WHEN produto LIKE 'netflix%' THEN 1 ELSE 0 END) AS qtd_netflix,
                        SUM(valor_pago) AS valor_total,
                        SUM(custo) AS custo_total,
                        SUM(margem) AS margem_total
                    FROM compras
                    WHERE revenda_id = ?
                      AND status_pagamento = 'paid'
                      AND status_ativacao = 'ativa'
                      AND criado_em > ?
                """, (revenda_id, ultimo_acerto)).fetchone()
            else:
                row = conn.execute("""
                    SELECT
                        COUNT(*) AS qtd_total,
                        SUM(CASE WHEN produto LIKE 'netflix%' THEN 1 ELSE 0 END) AS qtd_netflix,
                        SUM(valor_pago) AS valor_total,
                        SUM(custo) AS custo_total,
                        SUM(margem) AS margem_total
                    FROM compras
                    WHERE revenda_id = ?
                      AND status_pagamento = 'paid'
                      AND status_ativacao = 'ativa'
                """, (revenda_id,)).fetchone()

            if ultimo_acerto:
                reac = conn.execute("""
                    SELECT
                        COUNT(*) AS qtd_reac,
                        SUM(CASE WHEN r.tipo = 'reenvio' THEN 1 ELSE 0 END) AS reenvios,
                        SUM(CASE WHEN r.tipo = 'nova_conta' THEN 1 ELSE 0 END) AS novas_contas
                    FROM reativacoes r
                    JOIN compras c ON c.id = r.compra_id
                    WHERE c.revenda_id = ?
                      AND r.criado_em > ?
                """, (revenda_id, ultimo_acerto)).fetchone()
            else:
                reac = conn.execute("""
                    SELECT
                        COUNT(*) AS qtd_reac,
                        SUM(CASE WHEN r.tipo = 'reenvio' THEN 1 ELSE 0 END) AS reenvios,
                        SUM(CASE WHEN r.tipo = 'nova_conta' THEN 1 ELSE 0 END) AS novas_contas
                    FROM reativacoes r
                    JOIN compras c ON c.id = r.compra_id
                    WHERE c.revenda_id = ?
                """, (revenda_id,)).fetchone()

            return {
                "ultimo_acerto_em": ultimo_acerto,
                "qtd_ativacoes": (row["qtd_total"] or 0) if row else 0,
                "qtd_netflix": (row["qtd_netflix"] or 0) if row else 0,
                "valor_total": (row["valor_total"] or 0) if row else 0,
                "custo_total": (row["custo_total"] or 0) if row else 0,
                "margem_total": (row["margem_total"] or 0) if row else 0,
                "qtd_reativacoes": (reac["qtd_reac"] or 0) if reac else 0,
                "reac_reenvios": (reac["reenvios"] or 0) if reac else 0,
                "reac_novas_contas": (reac["novas_contas"] or 0) if reac else 0,
            }
        finally:
            conn.close()


def fechar_acerto(revenda_id: int, observacao: str = None) -> Optional[int]:
    """
    Fecha o acerto: registra quanto foi pago e ZERA o contador.
    """
    resumo = resumo_para_acerto(revenda_id)
    if not resumo:
        return None

    if resumo["valor_total"] <= 0 and resumo["qtd_reativacoes"] <= 0:
        return None

    agora = _agora()

    with _LOCK:
        conn = _conn()
        try:
            cur = conn.cursor()

            cur.execute("""
                INSERT INTO acertos (
                    revenda_id, valor_total, custo_total,
                    qtd_ativacoes, qtd_reativacoes,
                    periodo_inicio, periodo_fim,
                    observacao, criado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                revenda_id,
                resumo["valor_total"],
                resumo["custo_total"],
                resumo["qtd_ativacoes"],
                resumo["qtd_reativacoes"],
                resumo["ultimo_acerto_em"],
                agora,
                observacao,
                agora,
            ))

            acerto_id = cur.lastrowid

            cur.execute("""
                UPDATE revendas
                SET ultimo_acerto_em = ?,
                    total_pago = COALESCE(total_pago, 0) + ?
                WHERE id = ?
            """, (agora, resumo["valor_total"], revenda_id))

            conn.commit()
            return acerto_id

        except Exception as e:
            print(f"❌ Erro ao fechar acerto: {e}", flush=True)
            return None
        finally:
            conn.close()


def listar_acertos(revenda_id: int, limite: int = 20) -> List[Dict]:
    """Histórico de acertos de uma revenda."""
    with _LOCK:
        conn = _conn()
        try:
            rows = conn.execute("""
                SELECT * FROM acertos
                WHERE revenda_id = ?
                ORDER BY criado_em DESC
                LIMIT ?
            """, (revenda_id, limite)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def resetar_acerto(revenda_id: int) -> bool:
    """
    Zera o contador SEM registrar no histórico.
    """
    with _LOCK:
        conn = _conn()
        try:
            conn.execute("""
                UPDATE revendas
                SET ultimo_acerto_em = ?
                WHERE id = ?
            """, (_agora(), revenda_id))
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            conn.close()


def total_recebido_revenda(revenda_id: int) -> float:
    """Retorna o total que a revenda já te pagou em acertos."""
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute("""
                SELECT SUM(valor_total) AS total FROM acertos
                WHERE revenda_id = ?
            """, (revenda_id,)).fetchone()
            return float(row["total"] or 0) if row else 0.0
        finally:
            conn.close()


# ============================================================
# LIMPEZA DE COMPRAS PENDENTES
# ============================================================

def limpar_compras_pendentes(dias: int = 2) -> int:
    """Marca compras pendentes antigas como expiradas."""
    limite = (datetime.now() - timedelta(days=dias)).isoformat()

    with _LOCK:
        conn = _conn()
        try:
            cur = conn.cursor()
            cur.execute("""
                UPDATE compras
                SET status_pagamento = 'expired',
                    status_ativacao = 'expirada'
                WHERE status_pagamento = 'pending'
                  AND status_ativacao = 'pendente'
                  AND criado_em < ?
            """, (limite,))

            total = cur.rowcount
            conn.commit()

            if total > 0:
                print(f"🧹 {total} compras pendentes expiradas (+{dias}d)", flush=True)

            return total
        except Exception as e:
            print(f"❌ Erro ao limpar pendentes: {e}", flush=True)
            return 0
        finally:
            conn.close()


def deletar_compras_expiradas(dias: int = 30) -> int:
    """Remove compras expiradas antigas."""
    limite = (datetime.now() - timedelta(days=dias)).isoformat()

    with _LOCK:
        conn = _conn()
        try:
            cur = conn.cursor()
            cur.execute("""
                DELETE FROM compras
                WHERE status_ativacao = 'expirada'
                  AND criado_em < ?
            """, (limite,))

            total = cur.rowcount
            conn.commit()

            if total > 0:
                print(f"🗑️ {total} compras expiradas deletadas (+{dias}d)", flush=True)

            return total
        except Exception as e:
            print(f"❌ Erro ao deletar expiradas: {e}", flush=True)
            return 0
        finally:
            conn.close()


def contar_compras_pendentes(dias: int = 2) -> int:
    """Conta quantas compras seriam limpas."""
    limite = (datetime.now() - timedelta(days=dias)).isoformat()

    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute("""
                SELECT COUNT(*) AS n FROM compras
                WHERE status_pagamento = 'pending'
                  AND status_ativacao = 'pendente'
                  AND criado_em < ?
            """, (limite,)).fetchone()
            return row["n"] if row else 0
        finally:
            conn.close()


# ============================================================
# ESTATÍSTICAS PARA A REVENDA (dashboards)
# ============================================================

def stats_revenda_simples(revenda_id: int) -> Dict:
    """
    Estatísticas resumidas pra mostrar no painel da revenda.
    """
    with _LOCK:
        conn = _conn()
        try:
            agora = datetime.now()
            hoje = agora.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
            semana = (agora - timedelta(days=7)).isoformat()
            mes = (agora - timedelta(days=30)).isoformat()

            def _contar(desde=None):
                if desde:
                    row = conn.execute("""
                        SELECT
                            COUNT(*) AS total,
                            SUM(CASE WHEN status_ativacao = 'ativa' THEN 1 ELSE 0 END) AS ativas,
                            SUM(CASE WHEN status_ativacao = 'falha' THEN 1 ELSE 0 END) AS falhas,
                            SUM(CASE WHEN status_pagamento = 'paid' THEN valor_pago ELSE 0 END) AS faturamento,
                            SUM(CASE WHEN status_pagamento = 'paid' THEN margem ELSE 0 END) AS margem
                        FROM compras
                        WHERE revenda_id = ?
                          AND criado_em >= ?
                          AND (payment_id IS NULL OR payment_id NOT LIKE 'reac_%')
                    """, (revenda_id, desde)).fetchone()
                else:
                    row = conn.execute("""
                        SELECT
                            COUNT(*) AS total,
                            SUM(CASE WHEN status_ativacao = 'ativa' THEN 1 ELSE 0 END) AS ativas,
                            SUM(CASE WHEN status_ativacao = 'falha' THEN 1 ELSE 0 END) AS falhas,
                            SUM(CASE WHEN status_pagamento = 'paid' THEN valor_pago ELSE 0 END) AS faturamento,
                            SUM(CASE WHEN status_pagamento = 'paid' THEN margem ELSE 0 END) AS margem
                        FROM compras
                        WHERE revenda_id = ?
                          AND (payment_id IS NULL OR payment_id NOT LIKE 'reac_%')
                    """, (revenda_id,)).fetchone()
                return dict(row) if row else {}

            hoje_stats = _contar(hoje)
            semana_stats = _contar(semana)
            mes_stats = _contar(mes)
            total_stats = _contar(None)

            grafico = []
            for i in range(7):
                dia = (agora - timedelta(days=i)).replace(hour=0, minute=0, second=0, microsecond=0)
                prox_dia = dia + timedelta(days=1)

                row = conn.execute("""
                    SELECT COUNT(*) AS n FROM compras
                    WHERE revenda_id = ?
                      AND criado_em >= ?
                      AND criado_em < ?
                      AND (payment_id IS NULL OR payment_id NOT LIKE 'reac_%')
                """, (revenda_id, dia.isoformat(), prox_dia.isoformat())).fetchone()

                grafico.append({
                    "dia": dia.strftime("%d/%m"),
                    "qtd": row["n"] if row else 0,
                })

            grafico.reverse()

            top_produtos = conn.execute("""
                SELECT
                    produto,
                    COUNT(*) AS total
                FROM compras
                WHERE revenda_id = ?
                  AND (payment_id IS NULL OR payment_id NOT LIKE 'reac_%')
                GROUP BY produto
                ORDER BY total DESC
                LIMIT 5
            """, (revenda_id,)).fetchall()

            return {
                "hoje": hoje_stats,
                "semana": semana_stats,
                "mes": mes_stats,
                "total": total_stats,
                "grafico": grafico,
                "top_produtos": [dict(r) for r in top_produtos],
            }
        finally:
            conn.close()


def historico_revenda(
    revenda_id: int,
    desde: str = None,
    produto: str = None,
    limite: int = 100,
) -> List[Dict]:
    """
    Histórico filtrado de compras da revenda.
    """
    with _LOCK:
        conn = _conn()
        try:
            query = "SELECT * FROM compras WHERE revenda_id = ? AND (payment_id IS NULL OR payment_id NOT LIKE 'reac_%')"
            params = [revenda_id]

            if desde:
                query += " AND criado_em >= ?"
                params.append(desde)

            if produto:
                query += " AND produto = ?"
                params.append(produto)

            query += " ORDER BY criado_em DESC LIMIT ?"
            params.append(limite)

            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# ============================================================
# EXCLUIR COMPRA (pela revenda)
# ============================================================

def excluir_compra(compra_uid: str, revenda_id: int) -> bool:
    """Exclui uma compra do banco."""
    with _LOCK:
        conn = _conn()
        try:
            compra = conn.execute(
                "SELECT * FROM compras WHERE compra_uid = ? AND revenda_id = ?",
                (compra_uid, revenda_id)
            ).fetchone()

            if not compra:
                return False

            conn.execute("""
                INSERT INTO logs (revenda_id, usuario_id, acao, detalhes, criado_em)
                VALUES (?, ?, 'compra_excluida', ?, ?)
            """, (
                revenda_id,
                compra["usuario_id"],
                f"{compra['produto']} | {compra_uid} | R$ {compra['valor_pago']:.2f}",
                _agora()
            ))

            conn.execute(
                "DELETE FROM reativacoes WHERE compra_id = ?",
                (compra["id"],)
            )

            conn.execute(
                "DELETE FROM compras WHERE compra_uid = ?",
                (compra_uid,)
            )

            conn.commit()
            return True

        except Exception as e:
            print(f"❌ Erro ao excluir compra {compra_uid}: {e}", flush=True)
            return False
        finally:
            conn.close()


# ============================================================
# 🆕 MENSALIDADE — COBRANÇAS PIX
# ============================================================

def mens_criar_cobranca(
    revenda_id: int,
    valor: float,
    transaction_id: str,
    pix_code: str = None,
) -> Optional[int]:
    """
    Registra uma cobrança PIX gerada.
    Retorna o ID da cobrança.
    """
    with _LOCK:
        conn = _conn()
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO cobrancas (
                    revenda_id, valor, transaction_id, pix_code,
                    status, criado_em
                ) VALUES (?, ?, ?, ?, 'pending', ?)
            """, (
                revenda_id, round(float(valor), 2), transaction_id,
                pix_code, _agora()
            ))
            conn.commit()
            return cur.lastrowid
        except Exception as e:
            print(f"❌ Erro ao criar cobrança: {e}", flush=True)
            return None
        finally:
            conn.close()


def mens_get_cobranca(transaction_id: str) -> Optional[Dict]:
    """Busca cobrança pelo transaction_id."""
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute(
                "SELECT * FROM cobrancas WHERE transaction_id = ?",
                (transaction_id,)
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def mens_marcar_cobranca_paga(transaction_id: str) -> bool:
    """Marca uma cobrança específica como paga."""
    with _LOCK:
        conn = _conn()
        try:
            conn.execute("""
                UPDATE cobrancas
                SET status = 'paid', pago_em = ?
                WHERE transaction_id = ?
            """, (_agora(), transaction_id))
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            conn.close()


def mens_marcar_cobrancas_pagas(revenda_id: int, valor_pago: float) -> int:
    """
    Marca cobranças pendentes da revenda como pagas.
    Útil quando o DEV confirma manualmente um pagamento.
    Retorna quantas foram marcadas.
    """
    with _LOCK:
        conn = _conn()
        try:
            cur = conn.cursor()
            cur.execute("""
                UPDATE cobrancas
                SET status = 'paid', pago_em = ?
                WHERE revenda_id = ?
                  AND status = 'pending'
            """, (_agora(), revenda_id))
            total = cur.rowcount
            conn.commit()
            return total
        except Exception:
            return 0
        finally:
            conn.close()


def mens_listar_cobrancas_pendentes(revenda_id: int) -> List[Dict]:
    """Lista cobranças pendentes de uma revenda."""
    with _LOCK:
        conn = _conn()
        try:
            rows = conn.execute("""
                SELECT * FROM cobrancas
                WHERE revenda_id = ? AND status = 'pending'
                ORDER BY criado_em DESC
            """, (revenda_id,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# ============================================================
# 🆕 MENSALIDADE — PAGAMENTOS
# ============================================================

def mens_registrar_pagamento(
    revenda_id: int,
    valor: float,
    tipo: str = "manual",
    observacao: str = None,
    comprovante_txid: str = None,
) -> Optional[int]:
    """
    Registra um pagamento de mensalidade.
    tipo: 'manual' | 'pix' | 'auto'
    """
    with _LOCK:
        conn = _conn()
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO pagamentos_mensalidade (
                    revenda_id, valor, tipo, observacao,
                    comprovante_txid, criado_em
                ) VALUES (?, ?, ?, ?, ?, ?)
            """, (
                revenda_id, round(float(valor), 2), tipo,
                observacao, comprovante_txid, _agora()
            ))
            conn.commit()
            return cur.lastrowid
        except Exception as e:
            print(f"❌ Erro ao registrar pagamento: {e}", flush=True)
            return None
        finally:
            conn.close()


def mens_listar_pagamentos(revenda_id: int, limite: int = 20) -> List[Dict]:
    """Histórico de pagamentos de mensalidade."""
    with _LOCK:
        conn = _conn()
        try:
            rows = conn.execute("""
                SELECT * FROM pagamentos_mensalidade
                WHERE revenda_id = ?
                ORDER BY criado_em DESC
                LIMIT ?
            """, (revenda_id, limite)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def mens_total_pago(revenda_id: int) -> float:
    """Total pago em mensalidades."""
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute("""
                SELECT SUM(valor) AS total FROM pagamentos_mensalidade
                WHERE revenda_id = ?
            """, (revenda_id,)).fetchone()
            return float(row["total"] or 0) if row else 0.0
        finally:
            conn.close()


# ============================================================
# 🆕 MENSALIDADE — CONSULTAS
# ============================================================

def mens_listar_por_status() -> Dict[str, List[Dict]]:
    """
    Lista revendas ativas agrupadas por status de mensalidade.
    """
    with _LOCK:
        conn = _conn()
        try:
            grupos = {
                "aguardando_ativacao": [],
                "em_dia": [],
                "vencida": [],
            }

            rows = conn.execute("""
                SELECT * FROM revendas
                WHERE status = 'ativo'
                ORDER BY nome
            """).fetchall()

            for r in rows:
                d = dict(r)
                status = d.get("mensalidade_status") or "aguardando_ativacao"
                if status in grupos:
                    grupos[status].append(d)
                else:
                    grupos["aguardando_ativacao"].append(d)

            return grupos
        finally:
            conn.close()


def mens_revendas_para_aviso(dias_antes: int = 3) -> List[Dict]:
    """
    Retorna revendas em dia que estão a X dias do vencimento ou vencem hoje.
    """
    with _LOCK:
        conn = _conn()
        try:
            agora = datetime.now()
            limite = (agora + timedelta(days=dias_antes)).isoformat()
            hoje_fim = agora.replace(hour=23, minute=59, second=59).isoformat()
            hoje_ini = agora.replace(hour=0, minute=0, second=0).isoformat()

            rows = conn.execute("""
                SELECT * FROM revendas
                WHERE status = 'ativo'
                  AND mensalidade_status = 'em_dia'
                  AND mensalidade_vencimento IS NOT NULL
                  AND mensalidade_vencimento <= ?
                  AND mensalidade_vencimento >= ?
                ORDER BY mensalidade_vencimento ASC
            """, (limite, hoje_ini)).fetchall()

            return [dict(r) for r in rows]
        finally:
            conn.close()


def mens_processar_vencidas() -> List[Dict]:
    """
    Marca como 'vencida' todas as revendas em dia que passaram do vencimento.
    Retorna as que foram marcadas.
    """
    with _LOCK:
        conn = _conn()
        try:
            agora = _agora()

            rows = conn.execute("""
                SELECT * FROM revendas
                WHERE status = 'ativo'
                  AND mensalidade_status = 'em_dia'
                  AND mensalidade_vencimento IS NOT NULL
                  AND mensalidade_vencimento < ?
            """, (agora,)).fetchall()

            marcadas = []
            for r in rows:
                rev = dict(r)
                conn.execute("""
                    UPDATE revendas
                    SET mensalidade_status = 'vencida',
                        atualizado_em = ?
                    WHERE id = ?
                """, (agora, rev["id"]))
                marcadas.append(rev)

            if marcadas:
                conn.commit()
                print(f"🔴 {len(marcadas)} revenda(s) marcada(s) como vencida(s)", flush=True)

            return marcadas
        finally:
            conn.close()


def mens_pode_vender(revenda_id: int) -> Dict:
    """
    Checagem rápida: revenda pode vender?
    Usado pelo bot e pela API antes de qualquer venda.
    """
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute("""
                SELECT mensalidade_status, mensalidade_vencimento
                FROM revendas WHERE id = ?
            """, (revenda_id,)).fetchone()

            if not row:
                return {"pode": False, "motivo": "revenda_nao_encontrada"}

            status = row["mensalidade_status"] or "aguardando_ativacao"
            vencimento = row["mensalidade_vencimento"]

            if status == "aguardando_ativacao":
                return {"pode": True, "motivo": "aguardando_inicio"}

            if status == "vencida":
                return {"pode": False, "motivo": "mensalidade_vencida", "vencimento": vencimento}

            if status == "em_dia" and vencimento:
                if datetime.fromisoformat(vencimento) < datetime.now():
                    return {"pode": False, "motivo": "mensalidade_vencida", "vencimento": vencimento}

            return {"pode": True, "motivo": "em_dia"}
        finally:
            conn.close()


def mens_stats_globais() -> Dict:
    """Estatísticas globais de mensalidade."""
    with _LOCK:
        conn = _conn()
        try:
            aguardando = conn.execute("""
                SELECT COUNT(*) AS n FROM revendas
                WHERE status = 'ativo' AND mensalidade_status = 'aguardando_ativacao'
            """).fetchone()["n"]

            em_dia = conn.execute("""
                SELECT COUNT(*) AS n FROM revendas
                WHERE status = 'ativo' AND mensalidade_status = 'em_dia'
            """).fetchone()["n"]

            vencidas = conn.execute("""
                SELECT COUNT(*) AS n FROM revendas
                WHERE status = 'ativo' AND mensalidade_status = 'vencida'
            """).fetchone()["n"]

            total_pago = conn.execute("""
                SELECT SUM(valor) AS total FROM pagamentos_mensalidade
            """).fetchone()["total"] or 0

            return {
                "aguardando": aguardando,
                "em_dia": em_dia,
                "vencidas": vencidas,
                "total_revendas": aguardando + em_dia + vencidas,
                "total_pago": float(total_pago),
            }
        finally:
            conn.close()


# ============================================================
# 🆕 PAYMENT MODULE — configuração por revenda
# ============================================================

def set_payment_module(revenda_id: int, module_name: str) -> bool:
    """
    Define o módulo de pagamento da revenda.
    Ao trocar de módulo, LIMPA as credenciais antigas (são
    incompatíveis entre módulos — mistic usa ci/cs, stripe usa sk).
    """
    with _LOCK:
        conn = _conn()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                UPDATE revendas
                SET payment_module = ?,
                    payment_creds_json = NULL
                WHERE id = ?
                """,
                (str(module_name).strip().lower(), revenda_id),
            )
            conn.commit()
            return cur.rowcount > 0
        except Exception as e:
            print(f"❌ Erro ao setar payment_module: {e}", flush=True)
            return False
        finally:
            conn.close()


def set_payment_creds(revenda_id: int, creds: dict) -> bool:
    """
    Salva as credenciais do módulo ATUAL da revenda (JSON).
    O dict deve conter exatamente as chaves de required_credentials
    do módulo (ex: {"ci":"...","cs":"..."} pra mistic,
    ou {"secret_key":"sk_..."} pra stripe).
    """
    with _LOCK:
        conn = _conn()
        try:
            cur = conn.cursor()
            cur.execute(
                "UPDATE revendas SET payment_creds_json = ? WHERE id = ?",
                (json.dumps(creds, ensure_ascii=False), revenda_id),
            )
            conn.commit()
            return cur.rowcount > 0
        except Exception as e:
            print(f"❌ Erro ao setar payment_creds: {e}", flush=True)
            return False
        finally:
            conn.close()


def get_payment_config(revenda_id: int) -> dict:
    """
    Retorna a configuração de pagamento da revenda, já resolvida
    com fallback legado.

    Retorna:
        {
          "module": "mistic" | "stripe",
          "creds": {"ci":"...","cs":"..."} | {"secret_key":"..."} | {},
          "tem_creds": bool,
          "legado": bool,   # True se veio de mistic_ci/mistic_cs
        }
    """
    with _LOCK:
        conn = _conn()
        try:
            row = conn.execute(
                """
                SELECT payment_module, payment_creds_json,
                       mistic_ci, mistic_cs
                FROM revendas
                WHERE id = ?
                """,
                (revenda_id,),
            ).fetchone()
        finally:
            conn.close()

    if not row:
        return {"module": "mistic", "creds": {}, "tem_creds": False, "legado": False}

    r = dict(row)
    module_name = (r.get("payment_module") or "mistic").strip().lower()

    creds = {}
    raw_json = r.get("payment_creds_json")
    if raw_json:
        try:
            creds = json.loads(raw_json) or {}
        except (ValueError, TypeError):
            creds = {}

    legado = False
    if not creds and module_name == "mistic":
        ci = r.get("mistic_ci")
        cs = r.get("mistic_cs")
        if ci and cs:
            creds = {"ci": ci, "cs": cs}
            legado = True

    return {
        "module": module_name,
        "creds": creds,
        "tem_creds": bool(creds),
        "legado": legado,
    }


def listar_revendas_por_modulo(module_name: str = None) -> List[Dict]:
    """
    Lista revendas filtradas por módulo de pagamento.
    Se module_name=None, retorna todas com o campo `payment_module`.
    """
    with _LOCK:
        conn = _conn()
        try:
            if module_name:
                rows = conn.execute(
                    """
                    SELECT id, slug, nome, status, payment_module
                    FROM revendas
                    WHERE payment_module = ?
                    ORDER BY nome
                    """,
                    (str(module_name).strip().lower(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, slug, nome, status, payment_module
                    FROM revendas
                    ORDER BY nome
                    """
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def stats_pagamentos() -> dict:
    """
    Contagem de revendas por módulo de pagamento.
    Usado no painel DEV pra exibir resumo.
    """
    with _LOCK:
        conn = _conn()
        try:
            rows = conn.execute(
                """
                SELECT COALESCE(payment_module, 'mistic') AS modulo,
                       COUNT(*) AS total
                FROM revendas
                GROUP BY COALESCE(payment_module, 'mistic')
                """
            ).fetchall()
        finally:
            conn.close()

    por_modulo = {dict(r)["modulo"]: dict(r)["total"] for r in rows}
    return {
        "por_modulo": por_modulo,
        "total": sum(por_modulo.values()),
    }


# ============================================================
# AUTO-INIT
# ============================================================

init_db()