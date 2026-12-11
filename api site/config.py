# config.py
# ============================================================
# Configurações globais do bot
# ============================================================

import os
from pathlib import Path

# ============================================================
# IDENTIDADE DO BOT
# ============================================================

# ⚠️ TROQUE PELO SEU TOKEN DO BOTFATHER
BOT_TOKEN = os.getenv("BOT_TOKEN", "8894297480:AAHxKB4NL0m_wyEsSTgxCRIIL8OVJTfU-n8")

# ⚠️ TROQUE PELO SEU TELEGRAM ID (pegue no @userinfobot)
DEV_ID = int(os.getenv("DEV_ID", "6610000231"))

# Nome do bot que aparece nos logs
BOT_NAME = "RevendaBot"


# ============================================================
# DIRETÓRIOS
# ============================================================

BASE_DIR = Path(__file__).parent.absolute()

DATA_DIR = BASE_DIR / "data"
COOKIES_DIR = BASE_DIR / "cookies"                # Netflix
COOKIES_HBO_DIR = BASE_DIR / "cookiesh"           # HBO
COOKIES_CR_DIR = BASE_DIR / "cookiesc"            # Crunchyroll
COOKIES_PRIME_DIR = BASE_DIR / "cookies_prime"    # Prime
COOKIES_TV_DIR = BASE_DIR / "cookiestv"           # Claro TV
COOKIES_INVALID_DIR = BASE_DIR / "cookies_invalidos"
COOKIES_REMOVED_DIR = BASE_DIR / "cookies_removidas"

# Cria todos os diretórios automaticamente
for d in [
    DATA_DIR,
    COOKIES_DIR,
    COOKIES_HBO_DIR,
    COOKIES_CR_DIR,
    COOKIES_PRIME_DIR,
    COOKIES_TV_DIR,
    COOKIES_INVALID_DIR,
    COOKIES_REMOVED_DIR,
]:
    d.mkdir(parents=True, exist_ok=True)


# ============================================================
# BANCO DE DADOS
# ============================================================

DB_PATH = DATA_DIR / "bot.db"


# ============================================================
# MISTICPAY (fallback global — cada revenda tem as suas)
# ============================================================

MISTIC_BASE_URL = "https://api.misticpay.com/api"

# 🆕 Credenciais do BOT (usadas na MENSALIDADE das revendas)
# Estas credenciais recebem os pagamentos de mensalidade
# Prioridade: variável de ambiente > valor hardcoded
MISTIC_CI_FALLBACK = os.getenv("MISTIC_CI") or "ci_1e6jp8accgsukh4"
MISTIC_CS_FALLBACK = os.getenv("MISTIC_CS") or "cs_l1nzgjvcw8c00k23pb50mihci"


# ============================================================
# API HTTP (pro cPanel chamar)
# ============================================================

API_HOST = "0.0.0.0"
API_PORT = int(os.getenv("API_PORT", "12237"))


# ============================================================
# REGRAS DE ATIVAÇÃO
# ============================================================

MAX_TENTATIVAS_ATIVACAO = 30       # tenta até 30 contas diferentes
PAUSA_ENTRE_TENTATIVAS = 0.3       # segundos entre tentativas
TEMPO_MAXIMO_ATIVACAO = 120        # segundos (timeout total)


# ============================================================
# REGRAS DE REATIVAÇÃO (padrão — dev pode mudar por revenda)
# ============================================================

JANELA_REATIVACAO_DIAS_PADRAO = 10       # reativar só até X dias após compra
MAX_REATIVACOES_POR_COMPRA = 5           # máximo de reativações por compra


# ============================================================
# UPLOAD DE COOKIES
# ============================================================

EXTENSOES_PERMITIDAS = (".txt", ".json", ".lce", ".zip")
TAMANHO_MAX_UPLOAD_MB = 50


# ============================================================
# PRODUTOS (catálogo completo)
# ============================================================

PRODUTOS = {
    # HBO
    "hbo_global": {
        "nome": "HBO Max Global",
        "servico": "hbo",
        "variacao": "global",
        "custo_padrao": 1.00,
        "venda_padrao": 5.00,
    },
    "hbo_br": {
        "nome": "HBO Max BR",
        "servico": "hbo",
        "variacao": "br",
        "custo_padrao": 1.00,
        "venda_padrao": 5.00,
    },
    
    # Crunchyroll
    "crunchyroll": {
        "nome": "Crunchyroll",
        "servico": "crunchyroll",
        "variacao": "unico",
        "custo_padrao": 1.00,
        "venda_padrao": 5.00,
    },
    
    # Netflix
    "netflix_basic": {
        "nome": "Netflix Basic (1 tela)",
        "servico": "netflix",
        "variacao": "basic",
        "custo_padrao": 1.00,
        "venda_padrao": 5.00,
    },
    "netflix_standard": {
        "nome": "Netflix Standard (2 telas)",
        "servico": "netflix",
        "variacao": "standard",
        "custo_padrao": 1.00,
        "venda_padrao": 5.00,
    },
    "netflix_premium": {
        "nome": "Netflix Premium (4 telas)",
        "servico": "netflix",
        "variacao": "premium",
        "custo_padrao": 1.00,
        "venda_padrao": 5.00,
    },
    "netflix_premium_br": {
        "nome": "Netflix Premium PT (4 telas)",
        "servico": "netflix",
        "variacao": "premium_br",
        "custo_padrao": 2.00,
        "venda_padrao": 8.00,
    },
    "netflix_premium_en": {
        "nome": "Netflix Premium EN (4 telas)",
        "servico": "netflix",
        "variacao": "premium_en",
        "custo_padrao": 1.00,
        "venda_padrao": 5.00,
    },
    "netflix_premium_es": {
        "nome": "Netflix Premium ES (4 telas)",
        "servico": "netflix",
        "variacao": "premium_es",
        "custo_padrao": 1.00,
        "venda_padrao": 5.00,
    },
    
    # Prime Video
    "primevideo_global": {
        "nome": "Prime Video Global",
        "servico": "primevideo",
        "variacao": "global",
        "custo_padrao": 1.00,
        "venda_padrao": 5.00,
    },
    "primevideo_br": {
        "nome": "Prime Video BR",
        "servico": "primevideo",
        "variacao": "br",
        "custo_padrao": 1.00,
        "venda_padrao": 5.00,
    },
    
    # Claro TV+
    "clarotv_basico": {
        "nome": "Claro TV+ Básico",
        "servico": "clarotv",
        "variacao": "basico",
        "custo_padrao": 1.00,
        "venda_padrao": 5.00,
    },
    "clarotv_premiere": {
        "nome": "Claro TV+ Premiere",
        "servico": "clarotv",
        "variacao": "premiere",
        "custo_padrao": 1.00,
        "venda_padrao": 5.00,
    },
}


def get_produto(produto_id: str) -> dict:
    """Retorna dados de um produto ou None."""
    return PRODUTOS.get(produto_id)


def listar_produtos() -> list:
    """Lista todos os IDs de produtos."""
    return list(PRODUTOS.keys())


def get_nome_produto(produto_id: str) -> str:
    """Retorna o nome amigável de um produto."""
    p = PRODUTOS.get(produto_id)
    return p["nome"] if p else produto_id


# ============================================================
# VALIDAÇÕES NA INICIALIZAÇÃO
# ============================================================

def validar_config():
    """Verifica se as configs mínimas estão OK."""
    erros = []
    
    if BOT_TOKEN == "SEU_TOKEN_AQUI" or not BOT_TOKEN:
        erros.append("❌ BOT_TOKEN não configurado. Pegue no @BotFather.")
    
    if DEV_ID == 0:
        erros.append("❌ DEV_ID não configurado. Pegue no @userinfobot.")
    
    if erros:
        print("\n" + "=" * 60)
        print("  ⚠️  CONFIGURAÇÕES FALTANDO:")
        print("=" * 60)
        for e in erros:
            print(f"  {e}")
        print("=" * 60)
        print()
        return False
    
    return True


# ============================================================
# INFO
# ============================================================

VERSION = "1.0.0"