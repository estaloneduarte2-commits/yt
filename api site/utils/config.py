# config.py
# ============================================================
# Configurações globais do bot
# ============================================================

import os
from pathlib import Path

# ============================================================
# IDENTIDADE DO BOT
# ============================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "8894297480:AAHxKB4NL0m_wyEsSTgxCRIIL8OVJTfU-n8")
DEV_ID = int(os.getenv("DEV_ID", "6610000231"))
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
# API HTTP (pro cPanel chamar + Webhook PagBank)
# ============================================================

API_HOST = "0.0.0.0"
API_PORT = int(os.getenv("API_PORT", "12237"))


# ============================================================
# GATEWAY DE PAGAMENTO — PAGBANK API v4 (+ fallback MisticPay)
# ============================================================

PAYMENT_GATEWAY_PADRAO = os.getenv("PAYMENT_GATEWAY", "pagbank").strip().lower()

# Ambiente PagBank: "sandbox" ou "production"
PAGBANK_ENV = os.getenv("PAGBANK_ENV", "production").strip().lower()


def get_pagbank_base_url(env: str = None) -> str:
    ambiente = (env or PAGBANK_ENV or "production").strip().lower()
    if ambiente == "sandbox":
        return "https://sandbox.api.pagseguro.com"
    return "https://api.pagseguro.com"


PAGBANK_BASE_URL = get_pagbank_base_url(PAGBANK_ENV)

# Token Bearer global do PagBank (usado em mensalidades e como fallback)
PAGBANK_TOKEN_FALLBACK = os.getenv("PAGBANK_TOKEN", "")

# URL pública do webhook (HTTPS recomendado em produção)
PAGBANK_WEBHOOK_URL = os.getenv(
    "PAGBANK_WEBHOOK_URL",
    f"http://plus-11.bedhosting.com.br:{API_PORT}/api/webhook/pagbank",
)

# Tempo de expiração do QR Code PIX em minutos
PAGBANK_PIX_EXPIRACAO_MIN = int(os.getenv("PAGBANK_PIX_EXPIRACAO_MIN", "30"))

# MisticPay (mantido para transações legadas e fallback)
MISTIC_BASE_URL = "https://api.misticpay.com/api"
MISTIC_CI_FALLBACK = os.getenv("MISTIC_CI") or "ci_1e6jp8accgsukh4"
MISTIC_CS_FALLBACK = os.getenv("MISTIC_CS") or "cs_l1nzgjvcw8c00k23pb50mihci"


# ============================================================
# REGRAS DE ATIVAÇÃO
# ============================================================

MAX_TENTATIVAS_ATIVACAO = 30
PAUSA_ENTRE_TENTATIVAS = 0.3
TEMPO_MAXIMO_ATIVACAO = 120


# ============================================================
# REGRAS DE REATIVAÇÃO (padrão — dev pode mudar por revenda)
# ============================================================

JANELA_REATIVACAO_DIAS_PADRAO = 10
MAX_REATIVACOES_POR_COMPRA = 5


# ============================================================
# UPLOAD DE COOKIES
# ============================================================

EXTENSOES_PERMITIDAS = (".txt", ".json", ".lce", ".zip")
TAMANHO_MAX_UPLOAD_MB = 50


# ============================================================
# PRODUTOS (catálogo completo)
# ============================================================

PRODUTOS = {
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
    "crunchyroll": {
        "nome": "Crunchyroll",
        "servico": "crunchyroll",
        "variacao": "unico",
        "custo_padrao": 1.00,
        "venda_padrao": 5.00,
    },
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
    return PRODUTOS.get(produto_id)


def listar_produtos() -> list:
    return list(PRODUTOS.keys())


def get_nome_produto(produto_id: str) -> str:
    p = PRODUTOS.get(produto_id)
    return p["nome"] if p else produto_id


# ============================================================
# VALIDAÇÕES NA INICIALIZAÇÃO
# ============================================================

def validar_config():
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


VERSION = "1.1.0"
