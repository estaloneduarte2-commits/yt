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
# 🆕 STRIPE (credenciais do BOT — cobrança de mensalidade)
# ============================================================
# Prioridade: variável de ambiente > placeholder
#
# ⚠️ NUNCA comite a secret key real. Use variável de ambiente:
#    export STRIPE_SECRET_KEY="sk_live_..."
#    export STRIPE_PUBLIC_KEY="pk_live_..."
#
# Onde pegar: https://dashboard.stripe.com/apikeys

STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "")
STRIPE_PUBLIC_KEY = os.getenv("STRIPE_PUBLIC_KEY", "")

# 🆕 Endpoint base da API Stripe
STRIPE_API_BASE = "https://api.stripe.com/v1"

# 🆕 Tempo de expiração do QR Code PIX (em segundos)
# Aceita de 60 a 1209600 (14 dias). Default: 1 hora
STRIPE_PIX_EXPIRES_SECONDS = int(os.getenv("STRIPE_PIX_EXPIRES_SECONDS", "3600"))


# ============================================================
# 🆕 PAYMENT — configuração geral do sistema de pagamento
# ============================================================
# Módulo padrão pra NOVAS revendas (as antigas mantêm o que já têm)
DEFAULT_PAYMENT_MODULE = os.getenv("DEFAULT_PAYMENT_MODULE", "mistic")

# Módulo que o BOT usa pra cobrar a MENSALIDADE das revendas
# Opções: "mistic" | "stripe"
BOT_PAYMENT_MODULE = os.getenv("BOT_PAYMENT_MODULE", "mistic")

# TTL do cache de credenciais no payment_manager (segundos)
PAYMENT_CACHE_TTL = int(os.getenv("PAYMENT_CACHE_TTL", "300"))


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
# 🆕 HELPERS DE PAYMENT
# ============================================================

def get_bot_payment_credentials(module_name: str = None) -> dict:
    """
    Retorna as credenciais do BOT pra cobrar mensalidade,
    de acordo com o módulo configurado.

    Usado pelo mensalidade_manager quando o bot cobra uma revenda.
    """
    module = (module_name or BOT_PAYMENT_MODULE or "mistic").strip().lower()

    if module == "stripe":
        if not STRIPE_SECRET_KEY:
            return {}
        return {"secret_key": STRIPE_SECRET_KEY}

    # default: mistic
    if not MISTIC_CI_FALLBACK or not MISTIC_CS_FALLBACK:
        return {}
    return {"ci": MISTIC_CI_FALLBACK, "cs": MISTIC_CS_FALLBACK}


def payment_creds_ok(module_name: str = None) -> bool:
    """Checa se as credenciais do BOT pro módulo estão presentes."""
    return bool(get_bot_payment_credentials(module_name))


# ============================================================
# VALIDAÇÕES NA INICIALIZAÇÃO
# ============================================================

def validar_config():
    """Verifica se as configs mínimas estão OK."""
    erros = []
    avisos = []

    if BOT_TOKEN == "SEU_TOKEN_AQUI" or not BOT_TOKEN:
        erros.append("❌ BOT_TOKEN não configurado. Pegue no @BotFather.")

    if DEV_ID == 0:
        erros.append("❌ DEV_ID não configurado. Pegue no @userinfobot.")

    # 🆕 Payment — avisos (não bloqueia)
    try:
        from payment import nomes_modulos
        if BOT_PAYMENT_MODULE not in nomes_modulos():
            avisos.append(
                f"⚠️ BOT_PAYMENT_MODULE='{BOT_PAYMENT_MODULE}' não registrado. "
                f"Disponíveis: {', '.join(nomes_modulos())}"
            )
        elif not payment_creds_ok(BOT_PAYMENT_MODULE):
            avisos.append(
                f"⚠️ Credenciais do BOT para '{BOT_PAYMENT_MODULE}' não configuradas. "
                f"Cobrança de mensalidade via PIX pode falhar."
            )
    except Exception:
        # Se payment ainda não existe (primeira subida), ignora
        pass

    if DEFAULT_PAYMENT_MODULE not in ("mistic", "stripe"):
        avisos.append(
            f"⚠️ DEFAULT_PAYMENT_MODULE='{DEFAULT_PAYMENT_MODULE}' desconhecido. "
            f"Usando 'mistic'."
        )

    if STRIPE_PIX_EXPIRES_SECONDS < 60 or STRIPE_PIX_EXPIRES_SECONDS > 1209600:
        avisos.append(
            f"⚠️ STRIPE_PIX_EXPIRES_SECONDS={STRIPE_PIX_EXPIRES_SECONDS} "
            f"fora do range 60..1209600. Usando 3600."
        )

    if erros:
        print("\n" + "=" * 60)
        print("  ⚠️  CONFIGURAÇÕES FALTANDO:")
        print("=" * 60)
        for e in erros:
            print(f"  {e}")
        print("=" * 60)
        print()
        return False

    if avisos:
        print("\n" + "=" * 60)
        print("  ℹ️  AVISOS:")
        print("=" * 60)
        for a in avisos:
            print(f"  {a}")
        print("=" * 60)
        print()

    return True


# ============================================================
# INFO
# ============================================================

VERSION = "1.0.0"