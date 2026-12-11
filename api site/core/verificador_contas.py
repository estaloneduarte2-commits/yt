
# ============================================================
# Verificador de contas (arquivo único)
# ============================================================
# - NÃO mexe nos cookie_engine.py
# - Usa as funções internas de cada engine
# - Verifica se uma conta (arquivo) ainda está viva
# - Funciona pra HBO, Crunchyroll, Netflix, Prime, Claro
# ============================================================

import importlib
from pathlib import Path
from typing import Dict, Optional


# ============================================================
# MAPEAMENTO: produto → (módulo, pasta, arquivo)
# ============================================================

def _get_engine_module(servico: str):
    """Importa o módulo do cookie_engine do serviço."""
    try:
        if servico == "hbo":
            return importlib.import_module("handlers.hbomax.cookie_engine")
        if servico == "crunchyroll":
            return importlib.import_module("handlers.crunchyroll.cookie_engine")
        if servico == "netflix":
            return importlib.import_module("handlers.netflix.cookie_engine")
        if servico == "primevideo":
            return importlib.import_module("handlers.primevideo.cookie_engine")
        if servico == "clarotv":
            return importlib.import_module("handlers.clarotv.cookie_engine")
    except ModuleNotFoundError as e:
        print(f"⚠️ Módulo não encontrado ({servico}): {e}", flush=True)
        return None
    except Exception as e:
        print(f"⚠️ Erro importando {servico}: {e}", flush=True)
        return None

    return None


def _get_pasta_cookies(servico: str) -> Optional[Path]:
    """Retorna a pasta onde os cookies ficam salvos."""
    pastas = {
        "hbo": "cookiesh",
        "crunchyroll": "cookiesc",
        "netflix": "cookies",
        "primevideo": "cookies_prime",
        "clarotv": "cookiestv",
    }
    nome = pastas.get(servico)
    if not nome:
        return None

    return Path(nome)


# ============================================================
# VERIFICAÇÃO POR SERVIÇO
# ============================================================

def _verificar_hbo(conta_nome: str) -> Dict:
    """Verifica conta HBO."""
    mod = _get_engine_module("hbo")
    if not mod:
        return {"ativa": False, "motivo": "modulo_ausente"}

    pasta = _get_pasta_cookies("hbo")
    caminho = pasta / conta_nome
    if not caminho.exists():
        return {"ativa": False, "motivo": "arquivo_nao_encontrado"}

    try:
        st_token, content = mod.read_cookie_file(caminho)
        if not st_token:
            return {"ativa": False, "motivo": "token_ausente"}

        region = mod.get_region_from_jwt(st_token)
        valid, email, country, country_code = mod.validate_and_get_info(st_token, region)

        if valid:
            return {
                "ativa": True,
                "email": email,
                "pais": country,
                "country_code": country_code,
                "region": region.upper(),
            }
        return {"ativa": False, "motivo": "session_expired"}
    except Exception as e:
        return {"ativa": False, "motivo": f"erro: {str(e)[:60]}"}


def _verificar_crunchyroll(conta_nome: str) -> Dict:
    """Verifica conta Crunchyroll."""
    mod = _get_engine_module("crunchyroll")
    if not mod:
        return {"ativa": False, "motivo": "modulo_ausente"}

    pasta = _get_pasta_cookies("crunchyroll")
    caminho = pasta / conta_nome
    if not caminho.exists():
        return {"ativa": False, "motivo": "arquivo_nao_encontrado"}

    try:
        etp_rt, content = mod.read_cookie_file(caminho)
        if not etp_rt:
            return {"ativa": False, "motivo": "etp_rt_ausente"}

        cookies = mod.parse_cookie_content(content)
        valid, email, country, plan, error = mod.validate_cr_account(etp_rt, cookies)

        if valid:
            return {
                "ativa": True,
                "email": email,
                "pais": country,
                "plan": plan,
            }
        return {"ativa": False, "motivo": error or "session_expired"}
    except Exception as e:
        return {"ativa": False, "motivo": f"erro: {str(e)[:60]}"}


def _verificar_netflix(conta_nome: str) -> Dict:
    """Verifica conta Netflix."""
    mod = _get_engine_module("netflix")
    if not mod:
        return {"ativa": False, "motivo": "modulo_ausente"}

    pasta = _get_pasta_cookies("netflix")
    caminho = pasta / conta_nome
    if not caminho.exists():
        return {"ativa": False, "motivo": "arquivo_nao_encontrado"}

    try:
        cookie_content, error = mod.read_cookie_file(caminho)
        if error:
            return {"ativa": False, "motivo": error}

        # Usa a função original do Netflix
        is_valid, err, acc_info = mod.check_cookie_validity_simple(cookie_content)

        if is_valid:
            return {
                "ativa": True,
                "email": acc_info.get("first_name", "N/A") if acc_info else "N/A",
                "pais": acc_info.get("country", "N/A") if acc_info else "N/A",
                "plan": acc_info.get("plan", "N/A") if acc_info else "N/A",
            }
        return {"ativa": False, "motivo": err or "session_expired"}
    except Exception as e:
        return {"ativa": False, "motivo": f"erro: {str(e)[:60]}"}


def _verificar_primevideo(conta_nome: str) -> Dict:
    """Verifica conta Prime Video."""
    mod = _get_engine_module("primevideo")
    if not mod:
        return {"ativa": False, "motivo": "modulo_ausente"}

    pasta = _get_pasta_cookies("primevideo")
    caminho = pasta / conta_nome
    if not caminho.exists():
        return {"ativa": False, "motivo": "arquivo_nao_encontrado"}

    try:
        cookies_dict, error = mod.read_cookie_file(caminho)
        if not cookies_dict:
            return {"ativa": False, "motivo": error or "cookie_invalido"}

        # Valida sessão
        chk = mod.validate_session(cookies_dict)
        if not chk.get("valid"):
            return {"ativa": False, "motivo": chk.get("error", "session_expired")}

        # Pega detalhes
        det = mod.fetch_subscription_details(cookies_dict)
        if not det.get("is_subscribed"):
            return {"ativa": False, "motivo": "sem_assinatura"}

        return {
            "ativa": True,
            "email": det.get("account_name", "N/A"),
            "pais": det.get("country", "US"),
            "plan": det.get("plan", "Prime Video"),
        }
    except Exception as e:
        return {"ativa": False, "motivo": f"erro: {str(e)[:60]}"}


def _verificar_clarotv(conta_nome: str) -> Dict:
    """Verifica conta Claro TV+."""
    mod = _get_engine_module("clarotv")
    if not mod:
        return {"ativa": False, "motivo": "modulo_ausente"}

    pasta = _get_pasta_cookies("clarotv")
    caminho = pasta / conta_nome
    if not caminho.exists():
        return {"ativa": False, "motivo": "arquivo_nao_encontrado"}

    try:
        cookie_content, error = mod.read_cookie_file(caminho)
        if error:
            return {"ativa": False, "motivo": error}

        valido, msg, account_info = mod.validar_cookie(cookie_content)
        if not valido:
            return {"ativa": False, "motivo": msg}

        return {
            "ativa": True,
            "email": account_info.get("email", "N/A"),
            "pais": account_info.get("country", "BR"),
            "nome": account_info.get("nome", "N/A"),
            "tipo": account_info.get("tipo", "basico"),
        }
    except Exception as e:
        return {"ativa": False, "motivo": f"erro: {str(e)[:60]}"}


# ============================================================
# FUNÇÃO PÚBLICA
# ============================================================

def verificar_conta(servico: str, conta_nome: str) -> Dict:
    """
    Verifica se uma conta (arquivo) ainda está viva.

    Args:
        servico: "hbo" | "crunchyroll" | "netflix" | "primevideo" | "clarotv"
        conta_nome: nome do arquivo (ex: "hbo_001.txt")

    Retorna:
        {"ativa": True, "email": "...", "pais": "...", ...}
        {"ativa": False, "motivo": "session_expired"}
    """
    if not conta_nome:
        return {"ativa": False, "motivo": "conta_vazia"}

    if servico == "hbo":
        return _verificar_hbo(conta_nome)
    if servico == "crunchyroll":
        return _verificar_crunchyroll(conta_nome)
    if servico == "netflix":
        return _verificar_netflix(conta_nome)
    if servico == "primevideo":
        return _verificar_primevideo(conta_nome)
    if servico == "clarotv":
        return _verificar_clarotv(conta_nome)

    return {"ativa": False, "motivo": f"servico_desconhecido: {servico}"}


def verificar_conta_da_compra(compra_uid: str) -> Dict:
    """
    Verifica se a conta usada numa compra ainda está viva.

    Args:
        compra_uid: UID da compra (ex: "c14193b408c46")

    Retorna:
        {
            "ok": True,
            "ativa": True/False,
            "motivo": "...",
            "conta": "netflix_005.txt",
            "email": "...",
            "pais": "...",
            "produto": "netflix_premium",
            "servico": "netflix"
        }
    """
    from config import get_produto
    from core import database as db

    compra = db.get_compra(compra_uid)
    if not compra:
        return {
            "ok": False,
            "ativa": False,
            "motivo": "compra_nao_encontrada",
        }

    produto = compra["produto"]
    conta_usada = compra["conta_usada"]

    if not conta_usada:
        return {
            "ok": True,
            "ativa": False,
            "motivo": "sem_conta_vinculada",
            "produto": produto,
        }

    info = get_produto(produto)
    if not info:
        return {
            "ok": False,
            "ativa": False,
            "motivo": "produto_invalido",
        }

    servico = info["servico"]

    resultado = verificar_conta(servico, conta_usada)

    resultado["ok"] = True
    resultado["conta"] = conta_usada
    resultado["produto"] = produto
    resultado["servico"] = servico

    return resultado