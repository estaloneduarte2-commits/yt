# core/activation_manager.py
# ============================================================
# Orquestrador de ativação — delega pros cookie_engine
# ============================================================
# Cada engine tem sua própria lógica de retry + validação de plano.
# Este arquivo coordena:
#   - Locks de concorrência por serviço (threading.RLock)
#   - Validação real de cookies sob demanda (?validar=1 / /api/comprar)
#   - Cache curto em memória para disponibilidade
#   - Worker periódico em segundo plano limpando cookies expirados
#   - Retry externo (até 30 tentativas) + reativação
# ============================================================

import time
import json
import importlib
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, Dict, Callable, List, Tuple

from config import (
    MAX_TENTATIVAS_ATIVACAO,
    PAUSA_ENTRE_TENTATIVAS,
    TEMPO_MAXIMO_ATIVACAO,
    get_produto,
    PRODUTOS,
)
import core.database as db
import core.price_manager as price_manager


# ============================================================
# LOCKS DE CONCORRÊNCIA POR SERVIÇO
# ============================================================
_SERVICE_LOCKS_GUARD = threading.Lock()
_SERVICE_LOCKS: Dict[str, threading.RLock] = {}

# Cache curto de validação real por produto (evita martelar APIs em cliques duplos)
_VALIDACAO_CACHE_LOCK = threading.Lock()
_VALIDACAO_CACHE: Dict[str, Tuple[float, Dict]] = {}
VALIDACAO_CACHE_TTL_SEG = 15.0

# Cache de /api/disponibilidade-todos
_DISP_TODOS_CACHE_LOCK = threading.Lock()
_DISP_TODOS_CACHE: Optional[Tuple[float, Dict]] = None
DISP_TODOS_CACHE_TTL_SEG = 20.0

_CLEANER_STARTED = False
_CLEANER_START_LOCK = threading.Lock()


def _get_service_lock(servico: str) -> threading.RLock:
    with _SERVICE_LOCKS_GUARD:
        if servico not in _SERVICE_LOCKS:
            _SERVICE_LOCKS[servico] = threading.RLock()
        return _SERVICE_LOCKS[servico]


def invalidar_cache_disponibilidade(produto: str = None):
    """Limpa caches de disponibilidade (todos e/ou produto específico)."""
    global _DISP_TODOS_CACHE
    with _DISP_TODOS_CACHE_LOCK:
        _DISP_TODOS_CACHE = None
    with _VALIDACAO_CACHE_LOCK:
        if produto:
            _VALIDACAO_CACHE.pop(produto, None)
        else:
            _VALIDACAO_CACHE.clear()


# ============================================================
# ERROS
# ============================================================
def _erro_fatal(erro: str) -> bool:
    return erro in [
        "invalid_code", "expired_code", "codigo_invalido", "codigo_expirado",
        "formato_invalido", "user_not_found", "produto_invalido",
        "preco_invalido", "sem_credenciais",
    ]


def _erro_sem_contas(erro: str) -> bool:
    if not erro:
        return False
    texto = str(erro).lower()
    return any(p in texto for p in [
        "nenhuma conta", "sem contas", "sem cookies", "no cookies",
        "sem disponibilidade", "sem estoque", "vazio",
        "não encontrada", "nao encontrada",
    ])


# ============================================================
# RETRY — 30 TENTATIVAS
# ============================================================
def _ativar_com_retry(engine, codigo, user_id, max_tentativas: int = 30) -> dict:
    """
    Chama o engine até N vezes seguidas (30 por padrão).
    Como cada engine usa round-robin internamente, cada chamada
    pega a PRÓXIMA conta da fila. Então 30 chamadas = 30 contas testadas.
    """
    inicio = time.time()
    ultimo_erro = None

    for tentativa in range(1, max_tentativas + 1):
        if time.time() - inicio > TEMPO_MAXIMO_ATIVACAO:
            print(f"⏰ Timeout global após {tentativa - 1} tentativas", flush=True)
            return {"error": "timeout_global", "tentativas": tentativa - 1}

        try:
            resultado = engine(codigo, user_id)
        except Exception as e:
            print(f"   ⚠️ Tent {tentativa}: exceção {str(e)[:80]}", flush=True)
            ultimo_erro = f"excecao: {str(e)[:80]}"
            time.sleep(PAUSA_ENTRE_TENTATIVAS)
            continue

        if resultado and resultado.get("success"):
            print(f"   ✅ Sucesso na tentativa {tentativa}", flush=True)
            resultado["tentativa"] = tentativa
            return resultado

        erro = resultado.get("error") if resultado else "resposta_vazia"
        ultimo_erro = erro

        if _erro_fatal(erro):
            print(f"   🛑 Erro fatal na tent {tentativa}: {erro}", flush=True)
            return {"error": erro, "tentativas": tentativa}

        if _erro_sem_contas(erro):
            print(f"   🛑 Sem contas na tent {tentativa}: {erro}", flush=True)
            return {"error": erro, "tentativas": tentativa}

        print(f"   ⏸️ Tent {tentativa}/{max_tentativas}: {erro} — próxima conta...", flush=True)
        time.sleep(PAUSA_ENTRE_TENTATIVAS)

    return {"error": ultimo_erro or "esgotou_tentativas", "tentativas": max_tentativas}


# ============================================================
# MAPA DE ENGINES — delegação direta
# ============================================================
def _get_engine(produto: str, conta_especifica: str = None) -> Optional[Callable]:
    info = get_produto(produto)
    if not info:
        return None

    servico = info["servico"]
    variacao = info["variacao"]

    try:
        if servico == "hbo":
            mod = importlib.import_module("handlers.hbomax.cookie_engine")

            def _hbo(codigo, user_id, **kw):
                if conta_especifica:
                    return _hbo_com_conta_especifica(mod, conta_especifica, codigo, user_id, variacao)
                return mod.activate_hbo_account(codigo, user_id, mode=variacao)

            return _hbo

        if servico == "crunchyroll":
            mod = importlib.import_module("handlers.crunchyroll.cookie_engine")

            def _cr(codigo, user_id, **kw):
                if conta_especifica:
                    return _cr_com_conta_especifica(mod, conta_especifica, codigo, user_id)
                return mod.activate_cr_account(codigo, user_id)

            return _cr

        if servico == "netflix":
            mod = importlib.import_module("handlers.netflix.cookie_engine")

            def _nf(codigo, user_id, **kw):
                if conta_especifica:
                    return _netflix_com_conta_especifica(mod, conta_especifica, variacao, user_id)
                return _netflix_padrao(mod, variacao, user_id)

            return _nf

        if servico == "primevideo":
            mod = importlib.import_module("handlers.primevideo.cookie_engine")

            def _pv(codigo, user_id, **kw):
                if conta_especifica:
                    return _pv_com_conta_especifica(mod, conta_especifica, codigo, user_id, variacao)
                return mod.activate_prime_account(codigo, user_id, mode=variacao)

            return _pv

        if servico == "clarotv":
            mod = importlib.import_module("handlers.clarotv.cookie_engine")

            def _tv(codigo, user_id, **kw):
                if conta_especifica:
                    return _tv_com_conta_especifica(mod, conta_especifica, codigo, user_id, variacao)
                return mod.activate_claro_code(codigo, user_id, tipo=variacao)

            return _tv

    except Exception as e:
        print(f"❌ Erro importando engine {servico}: {e}", flush=True)
        return None

    return None


# ============================================================
# NETFLIX — delegação
# ============================================================
def _netflix_padrao(mod, variacao: str, user_id: int) -> dict:
    try:
        plano = variacao or "standard"
        return _netflix_gerar_link(mod, plano, user_id)
    except Exception as e:
        return {"error": f"excecao: {str(e)[:80]}"}


def _netflix_gerar_link(mod, plano: str, user_id: int) -> dict:
    MAX_CONTAS = 5
    stream_map = {
        "basic": "1",
        "standard": "2",
        "premium": "4",
        "premium_br": "4_br",
        "premium_en": "4",
        "premium_es": "4",
    }
    stream_fixo = stream_map.get(plano, "2")

    rotator = mod.cookie_rotator
    if not rotator:
        return {"error": "CookieRotator não inicializado"}

    print(f"   🔒 Netflix plano: {plano} → fila '{stream_fixo}'", flush=True)

    ja_testadas = set()
    ultimo_erro = None

    for tentativa in range(1, MAX_CONTAS + 1):
        selected = rotator.get_random_cookie_by_streams(stream_fixo)
        if not selected:
            return {"error": f"Nenhuma conta {plano} disponível"}

        if selected["name"] in ja_testadas:
            break
        ja_testadas.add(selected["name"])

        file_path = Path(selected["file"])
        if not file_path.exists():
            print(f"   ⚠️ Tent {tentativa}: arquivo não existe", flush=True)
            rotator.remove_cookie(selected["name"])
            ultimo_erro = "Arquivo não existe"
            continue

        file_content, error = mod.read_cookie_file(file_path)
        if error:
            print(f"   ⚠️ Tent {tentativa}: erro lendo cookie ({error})", flush=True)
            rotator.remove_cookie(selected["name"])
            ultimo_erro = f"Erro lendo: {error}"
            continue

        acc_info = {}
        if hasattr(mod, "verify_account_plan_real"):
            try:
                is_valid, motivo, acc_info = mod.verify_account_plan_real(file_content, plano)
                if not is_valid:
                    print(f"   ⚠️ Tent {tentativa}: conta inválida ({motivo})", flush=True)
                    ultimo_erro = motivo
                    rotator.remove_cookie(selected["name"])
                    continue
                acc_info = acc_info or {}
            except Exception as e:
                print(f"   ⚠️ Erro validando ({e}) — fallback", flush=True)
                try:
                    acc_info = mod.get_cookie_account_info(file_content) or {}
                except Exception:
                    acc_info = {}
        else:
            try:
                acc_info = mod.get_cookie_account_info(file_content) or {}
            except Exception:
                acc_info = {}

        max_streams_real = str(acc_info.get("max_streams", "?"))
        locale_real = (acc_info.get("locale_primary") or "").lower()

        plano_ok = False
        if plano == "basic":
            plano_ok = (max_streams_real == "1")
        elif plano == "standard":
            plano_ok = (max_streams_real == "2")
        elif plano == "premium":
            plano_ok = (max_streams_real == "4" and locale_real != "pt")
        elif plano == "premium_br":
            plano_ok = (max_streams_real == "4" and locale_real == "pt")
        elif plano == "premium_en":
            plano_ok = (max_streams_real == "4" and locale_real == "en")
        elif plano == "premium_es":
            plano_ok = (max_streams_real == "4" and locale_real == "es")

        if not plano_ok:
            print(f"   ⚠️ Tent {tentativa}: plano errado ({max_streams_real} telas, locale={locale_real})", flush=True)
            ultimo_erro = f"Plano errado: {max_streams_real} telas / {locale_real}"
            rotator.remove_cookie(selected["name"])
            continue

        perfil_info = None
        try:
            cookie_dict_perfil = mod.extract_cookie_dict(file_content)
            if cookie_dict_perfil:
                ok_perfil, info_perfil = mod.criar_ou_atualizar_perfil(cookie_dict_perfil)
                if ok_perfil:
                    perfil_info = info_perfil
                    print(f"   ✅ Perfil '{mod.NOME_PERFIL}': {info_perfil.get('acao', '?')}", flush=True)
        except Exception as e:
            print(f"   ⚠️ Erro perfil: {e}", flush=True)

        result, gen_err = mod.generate_nftoken_link(file_content)
        if not result:
            print(f"   ⚠️ Tent {tentativa}: falha link ({gen_err})", flush=True)
            ultimo_erro = f"Falha link: {gen_err}"
            rotator.remove_cookie(selected["name"])
            continue

        try:
            tv_link = mod.convert_to_tv_link(result["link"])
        except Exception:
            tv_link = result["link"]

        try:
            devices = mod.get_devices_count(file_content)
        except Exception:
            devices = 0

        perfil_feedback = perfil_info.get("acao", "?") if perfil_info else "não alterado"

        print(f"   ✅ Link OK — {selected['name']} tent {tentativa}", flush=True)
        return {
            "success": True,
            "phone_link": result["link"],
            "tv_link": tv_link,
            "expires": result["expires"],
            "country": acc_info.get("country", "N/A"),
            "devices": devices,
            "cookie_name": selected["name"],
            "email": acc_info.get("first_name", "N/A"),
            "plan": acc_info.get("plan", plano),
            "max_streams": max_streams_real,
            "perfil": perfil_feedback,
            "tentativa": tentativa,
        }

    return {"error": ultimo_erro or f"Falha ao gerar link {plano}"}


def _netflix_com_conta_especifica(mod, conta_nome: str, plano: str, user_id: int) -> dict:
    rotator = mod.cookie_rotator
    if not rotator:
        return {"error": "CookieRotator não inicializado"}

    conta_esp = None
    for stream in ["1", "2", "4", "4_br"]:
        for c in rotator.cookies_cache.get(stream, []):
            if c.get("name") == conta_nome:
                conta_esp = c
                break
        if conta_esp:
            break

    if not conta_esp:
        print(f"   ⚠️ Conta {conta_nome} não encontrada — usando fila normal", flush=True)
        return _netflix_gerar_link(mod, plano, user_id)

    max_streams = str(conta_esp.get("max_streams", "?"))
    locale = (conta_esp.get("locale_primary") or "").lower()

    plano_ok = False
    if plano == "basic":
        plano_ok = (max_streams == "1")
    elif plano == "standard":
        plano_ok = (max_streams == "2")
    elif plano == "premium":
        plano_ok = (max_streams == "4" and locale != "pt")
    elif plano == "premium_br":
        plano_ok = (max_streams == "4" and locale == "pt")
    elif plano == "premium_en":
        plano_ok = (max_streams == "4" and locale == "en")
    elif plano == "premium_es":
        plano_ok = (max_streams == "4" and locale == "es")

    if not plano_ok:
        print(f"   ⚠️ Conta {conta_nome} é plano diferente — usando fila normal", flush=True)
        return _netflix_gerar_link(mod, plano, user_id)

    file_path = Path(conta_esp["file"])
    if not file_path.exists():
        return _netflix_gerar_link(mod, plano, user_id)

    file_content, error = mod.read_cookie_file(file_path)
    if error:
        return _netflix_gerar_link(mod, plano, user_id)

    acc_info = {}
    if hasattr(mod, "verify_account_plan_real"):
        try:
            is_valid, motivo, acc_info = mod.verify_account_plan_real(file_content, plano)
            if not is_valid:
                print(f"   ⚠️ Conta específica inválida ({motivo}) — usando fila normal", flush=True)
                rotator.remove_cookie(conta_nome)
                return _netflix_gerar_link(mod, plano, user_id)
            acc_info = acc_info or {}
        except Exception:
            pass

    if not acc_info:
        try:
            acc_info = mod.get_cookie_account_info(file_content) or {}
        except Exception:
            acc_info = {}

    perfil_info = None
    try:
        cookie_dict_perfil = mod.extract_cookie_dict(file_content)
        if cookie_dict_perfil:
            ok_perfil, info_perfil = mod.criar_ou_atualizar_perfil(cookie_dict_perfil)
            if ok_perfil:
                perfil_info = info_perfil
    except Exception:
        pass

    result, gen_err = mod.generate_nftoken_link(file_content)
    if not result:
        print(f"   ⚠️ Falha na conta específica — usando fila normal", flush=True)
        rotator.remove_cookie(conta_nome)
        return _netflix_gerar_link(mod, plano, user_id)

    try:
        tv_link = mod.convert_to_tv_link(result["link"])
    except Exception:
        tv_link = result["link"]

    try:
        devices = mod.get_devices_count(file_content)
    except Exception:
        devices = 0

    return {
        "success": True,
        "phone_link": result["link"],
        "tv_link": tv_link,
        "expires": result["expires"],
        "country": acc_info.get("country", "N/A"),
        "devices": devices,
        "cookie_name": conta_esp["name"],
        "email": acc_info.get("first_name", "N/A"),
        "plan": acc_info.get("plan", plano),
        "max_streams": max_streams,
        "perfil": perfil_info.get("acao", "não alterado") if perfil_info else "não alterado",
        "tentativa": 1,
    }


# ============================================================
# HBO / PRIME / CLARO / CR — conta específica (reenvio)
# ============================================================
def _hbo_com_conta_especifica(mod, conta_nome, tv_code, user_id, mode):
    rotator = mod.cookie_rotator
    if not rotator:
        return {"error": "CookieRotator não inicializado"}

    conta = None
    for c in rotator.cookies_global + rotator.cookies_br:
        if c.get("name") == conta_nome:
            conta = c
            break

    if not conta:
        return mod.activate_hbo_account(tv_code, user_id, mode=mode)

    file_path = Path(conta["file"])
    if not file_path.exists():
        rotator.remove_cookie(conta_nome)
        return mod.activate_hbo_account(tv_code, user_id, mode=mode)

    st_token, content = mod.read_cookie_file(file_path)
    if not st_token:
        rotator.remove_cookie(conta_nome)
        return mod.activate_hbo_account(tv_code, user_id, mode=mode)

    region = mod.get_region_from_jwt(st_token)
    valid, email, country, country_code = mod.validate_and_get_info(st_token, region)
    if not valid:
        rotator.remove_cookie(conta_nome)
        return mod.activate_hbo_account(tv_code, user_id, mode=mode)

    if mode == "br" and country_code.upper() != "BR":
        print(f"   ⚠️ Conta {conta_nome} não é BR — usando fila normal", flush=True)
        return mod.activate_hbo_account(tv_code, user_id, mode=mode)

    success, status = mod.activate_tv_code(st_token, tv_code, region)
    if success:
        return {
            "success": True,
            "email": email,
            "country": country,
            "country_code": country_code,
            "region": region.upper(),
            "cookie_name": conta["name"],
            "tentativa": 1,
        }
    return {"error": status}


def _pv_com_conta_especifica(mod, conta_nome, tv_code, user_id, mode):
    rotator = mod.prime_rotator
    if not rotator:
        return {"error": "Prime Rotator não inicializado"}

    conta = None
    for c in rotator.cookies_global + rotator.cookies_br:
        if c.get("name") == conta_nome:
            conta = c
            break

    if not conta:
        return mod.activate_prime_account(tv_code, user_id, mode=mode)

    file_path = Path(conta["file"])
    if not file_path.exists():
        rotator.remove_cookie(conta_nome)
        return mod.activate_prime_account(tv_code, user_id, mode=mode)

    cookies_dict, content = mod.read_cookie_file(file_path)
    if not cookies_dict:
        rotator.remove_cookie(conta_nome)
        return mod.activate_prime_account(tv_code, user_id, mode=mode)

    chk = mod.validate_session(cookies_dict)
    if not chk.get("valid"):
        rotator.remove_cookie(conta_nome)
        return mod.activate_prime_account(tv_code, user_id, mode=mode)

    det = mod.fetch_subscription_details(cookies_dict)
    country = det.get("country", "US")
    country_code = det.get("country_code", country[:2].upper() if country else "US")
    if mode == "br" and country.upper() != "BR" and country_code.upper() != "BR":
        return mod.activate_prime_account(tv_code, user_id, mode=mode)

    result = mod.pair_smart_tv(cookies_dict, tv_code)
    if result.get("success"):
        return {
            "success": True,
            "email": det.get("account_name") or conta["name"],
            "country": country,
            "country_code": country_code,
            "plan": det.get("plan", "Prime Video"),
            "device": result.get("device", "Smart TV"),
            "cookie_name": conta["name"],
            "tentativa": 1,
        }
    return {"error": result.get("error", "unknown_error")}


def _tv_com_conta_especifica(mod, conta_nome, tv_code, user_id, tipo):
    rotator = mod.cookie_rotator
    if not rotator:
        return {"error": "CookieRotator não inicializado"}

    conta = None
    for c in rotator.cookies_basico + rotator.cookies_premiere:
        if c.get("name") == conta_nome:
            conta = c
            break

    if not conta:
        return mod.activate_claro_code(tv_code, user_id, tipo=tipo)

    file_path = Path(conta["file"])
    if not file_path.exists():
        rotator.remove_cookie(conta_nome)
        return mod.activate_claro_code(tv_code, user_id, tipo=tipo)

    cookie_content, error = mod.read_cookie_file(file_path)
    if error:
        rotator.remove_cookie(conta_nome)
        return mod.activate_claro_code(tv_code, user_id, tipo=tipo)

    valido, msg, account_info = mod.validar_cookie(cookie_content)
    if not valido:
        rotator.remove_cookie(conta_nome)
        return mod.activate_claro_code(tv_code, user_id, tipo=tipo)

    tipo_conta = (account_info.get("tipo") or "").lower()
    if tipo == "premiere" and tipo_conta and tipo_conta != "premiere":
        return mod.activate_claro_code(tv_code, user_id, tipo=tipo)

    success, data = mod.ativar_token(cookie_content, tv_code, "PCTV")
    if success:
        return {
            "success": True,
            "email": account_info.get("email", "?"),
            "nome": account_info.get("nome", "?"),
            "country": account_info.get("country", "BR"),
            "service_id": account_info.get("service_id", "?"),
            "tipo": tipo,
            "cookie_name": conta["name"],
            "tentativa": 1,
        }
    return {"error": data.get("status", "unknown_error")}


def _cr_com_conta_especifica(mod, conta_nome, tv_code, user_id):
    rotator = mod.cookie_rotator
    if not rotator:
        return {"error": "CookieRotator não inicializado"}

    conta = None
    for c in rotator.cookies:
        if c.get("name") == conta_nome:
            conta = c
            break

    if not conta:
        return mod.activate_cr_account(tv_code, user_id)

    file_path = Path(conta["file"])
    if not file_path.exists():
        rotator.remove_cookie(conta_nome)
        return mod.activate_cr_account(tv_code, user_id)

    etp_rt, content = mod.read_cookie_file(file_path)
    if not etp_rt:
        rotator.remove_cookie(conta_nome)
        return mod.activate_cr_account(tv_code, user_id)

    cookies = mod.parse_cookie_content(content)
    valid, email, country, plan, err = mod.validate_cr_account(etp_rt, cookies)
    if not valid:
        rotator.remove_cookie(conta_nome)
        return mod.activate_cr_account(tv_code, user_id)

    success, status = mod.activate_tv_code(etp_rt, cookies, tv_code)
    if success:
        return {
            "success": True,
            "email": email,
            "country": country,
            "plan": plan,
            "cookie_name": conta["name"],
            "tentativa": 1,
        }
    return {"error": status}


# ============================================================
# HELPERS INTERNOS DE ROTATOR / LIMPEZA DE COOKIES
# ============================================================
def _obter_rotator_e_fila(servico: str, variacao: str):
    """Retorna (mod, rotator, lista_cookies) para o serviço/variação."""
    if servico == "hbo":
        mod = importlib.import_module("handlers.hbomax.cookie_engine")
        rotator = mod.cookie_rotator
        if not rotator:
            return mod, None, []
        lista = list(rotator.cookies_br) if variacao == "br" else list(rotator.cookies_global)
        return mod, rotator, lista

    if servico == "crunchyroll":
        mod = importlib.import_module("handlers.crunchyroll.cookie_engine")
        rotator = mod.cookie_rotator
        if not rotator:
            return mod, None, []
        return mod, rotator, list(rotator.cookies)

    if servico == "netflix":
        mod = importlib.import_module("handlers.netflix.cookie_engine")
        rotator = mod.cookie_rotator
        if not rotator:
            return mod, None, []
        stream_map = {
            "basic": "1",
            "standard": "2",
            "premium": "4",
            "premium_br": "4_br",
            "premium_en": "4",
            "premium_es": "4",
        }
        stream = stream_map.get(variacao, "2")
        return mod, rotator, list(rotator.cookies_cache.get(stream, []))

    if servico == "primevideo":
        mod = importlib.import_module("handlers.primevideo.cookie_engine")
        rotator = mod.prime_rotator
        if not rotator:
            return mod, None, []
        lista = list(rotator.cookies_br) if variacao == "br" else list(rotator.cookies_global)
        return mod, rotator, lista

    if servico == "clarotv":
        mod = importlib.import_module("handlers.clarotv.cookie_engine")
        rotator = mod.cookie_rotator
        if not rotator:
            return mod, None, []
        lista = list(rotator.cookies_premiere) if variacao == "premiere" else list(rotator.cookies_basico)
        return mod, rotator, lista

    return None, None, []


def _remover_cookie_seguro(mod, rotator, cookie_item: dict, motivo: str):
    """Move o cookie morto para cookies_removidas (se existir) e remove do rotator."""
    nome = cookie_item.get("name") or ""
    arq = Path(cookie_item["file"]) if cookie_item.get("file") else None

    if arq and arq.exists() and hasattr(mod, "remove_invalid_cookie"):
        try:
            mod.remove_invalid_cookie(arq, motivo or "expired")
            return
        except Exception:
            pass

    if rotator and nome:
        try:
            rotator.remove_cookie(nome)
        except Exception:
            pass


def _validar_cookie_ao_vivo(servico: str, variacao: str, mod, cookie_item: dict) -> Tuple[bool, str]:
    """
    Testa se o cookie ainda está vivo de verdade no provedor.
    Retorna (ativa: bool, motivo: str).
    """
    from core.verificador_contas import verificar_conta

    nome = cookie_item.get("name") or ""
    arq = Path(cookie_item["file"]) if cookie_item.get("file") else None
    if not nome or not arq or not arq.exists():
        return False, "arquivo_nao_encontrado"

    if servico == "netflix" and hasattr(mod, "verify_account_plan_real"):
        content, err = mod.read_cookie_file(arq)
        if err or not content:
            return False, err or "cookie_invalido"
        ok, motivo, _ = mod.verify_account_plan_real(content, variacao or "standard")
        return bool(ok), str(motivo or ("OK" if ok else "session_expired"))

    res = verificar_conta(servico, nome)
    return bool(res.get("ativa")), str(res.get("motivo") or ("OK" if res.get("ativa") else "session_expired"))


# ============================================================
# VERIFICAR DISPONIBILIDADE (COM MODO REAL OPCIONAL + CACHE)
# ============================================================
def verificar_disponibilidade(produto: str, validar_real: bool = False) -> Dict:
    info = get_produto(produto)
    if not info:
        return {
            "disponivel": False,
            "quantidade": 0,
            "motivo": "produto_invalido",
            "mensagem": f"Produto '{produto}' não existe",
            "validado": False,
        }

    servico = info["servico"]
    variacao = info["variacao"]

    # Cache curto se pedir validação ao vivo em cliques repetidos
    if validar_real:
        agora = time.monotonic()
        with _VALIDACAO_CACHE_LOCK:
            cached = _VALIDACAO_CACHE.get(produto)
            if cached and agora < cached[0]:
                return dict(cached[1])

    try:
        mod, rotator, candidatos = _obter_rotator_e_fila(servico, variacao)
        if not mod or not rotator:
            return {
                "disponivel": False,
                "quantidade": 0,
                "motivo": "sistema_offline",
                "mensagem": f"Sistema {servico} não inicializado",
                "validado": False,
            }

        # Filtra arquivos que ainda existem no disco antes de contar
        qtd_inicial = len(candidatos)
        if qtd_inicial == 0:
            res_vazio = {
                "disponivel": False,
                "quantidade": 0,
                "motivo": f"sem_contas_{servico}",
                "mensagem": f"Sem contas {info['nome']} disponíveis",
                "validado": bool(validar_real),
            }
            if validar_real:
                with _VALIDACAO_CACHE_LOCK:
                    _VALIDACAO_CACHE[produto] = (time.monotonic() + VALIDACAO_CACHE_TTL_SEG, dict(res_vazio))
            return res_vazio

        # Caminho rápido (listagem geral)
        if not validar_real:
            return {
                "disponivel": True,
                "quantidade": qtd_inicial,
                "motivo": "OK",
                "mensagem": f"{qtd_inicial} contas {info['nome']} disponíveis",
                "validado": False,
            }

        # Caminho com validação AO VIVO (botão "Juntar-se" e /api/comprar)
        lock = _get_service_lock(servico)
        with lock:
            _, rotator_atual, fila_atual = _obter_rotator_e_fila(servico, variacao)
            if not fila_atual:
                res_vazio = {
                    "disponivel": False,
                    "quantidade": 0,
                    "motivo": f"sem_contas_{servico}",
                    "mensagem": f"Sem contas {info['nome']} disponíveis",
                    "validado": True,
                }
                with _VALIDACAO_CACHE_LOCK:
                    _VALIDACAO_CACHE[produto] = (time.monotonic() + VALIDACAO_CACHE_TTL_SEG, dict(res_vazio))
                return res_vazio

            max_checks = min(len(fila_atual), 8)
            encontrou_viva = False
            removidos = 0

            for item in fila_atual[:max_checks]:
                ativa, motivo = _validar_cookie_ao_vivo(servico, variacao, mod, item)
                if ativa:
                    encontrou_viva = True
                    break
                print(
                    f"🧹 [Validação ao vivo] {produto}: removendo {item.get('name')} ({motivo})",
                    flush=True,
                )
                _remover_cookie_seguro(mod, rotator_atual, item, motivo)
                removidos += 1

            if removidos > 0:
                invalidar_cache_disponibilidade(produto)

            _, _, fila_final = _obter_rotator_e_fila(servico, variacao)
            qtd_final = len(fila_final)

            if encontrou_viva and qtd_final > 0:
                res_ok = {
                    "disponivel": True,
                    "quantidade": qtd_final,
                    "motivo": "OK",
                    "mensagem": f"{qtd_final} contas {info['nome']} disponíveis",
                    "validado": True,
                }
            elif qtd_final == 0:
                res_ok = {
                    "disponivel": False,
                    "quantidade": 0,
                    "motivo": "contas_expiradas",
                    "mensagem": f"Sem contas {info['nome']} ativas no momento",
                    "validado": True,
                }
            else:
                # Havia mais de 8 na fila e os 8 primeiros falharam -> garante que não entrega conta morta
                res_ok = {
                    "disponivel": False,
                    "quantidade": 0,
                    "motivo": "contas_instaveis",
                    "mensagem": f"Nenhuma conta ativa confirmada para {info['nome']} agora",
                    "validado": True,
                }

            with _VALIDACAO_CACHE_LOCK:
                _VALIDACAO_CACHE[produto] = (time.monotonic() + VALIDACAO_CACHE_TTL_SEG, dict(res_ok))
            return res_ok

    except Exception as e:
        return {
            "disponivel": False,
            "quantidade": 0,
            "motivo": f"erro: {str(e)[:50]}",
            "mensagem": "Erro ao verificar disponibilidade",
            "validado": bool(validar_real),
        }


def verificar_disponibilidade_todos(forcar: bool = False) -> Dict[str, Dict]:
    """
    Retorna disponibilidade de todos os produtos com cache em memória (20s).
    Evita consultar todos os engines em sequência a cada F5 no site.
    """
    global _DISP_TODOS_CACHE
    agora = time.monotonic()

    if not forcar:
        with _DISP_TODOS_CACHE_LOCK:
            if _DISP_TODOS_CACHE and agora < _DISP_TODOS_CACHE[0]:
                return dict(_DISP_TODOS_CACHE[1])

    resultado = {}
    for produto_id in PRODUTOS.keys():
        try:
            disp = verificar_disponibilidade(produto_id, validar_real=False)
            resultado[produto_id] = {
                "disponivel": bool(disp.get("disponivel", False)),
                "quantidade": int(disp.get("quantidade", 0) or 0),
                "motivo": disp.get("motivo", ""),
            }
        except Exception as e:
            resultado[produto_id] = {
                "disponivel": False,
                "quantidade": 0,
                "motivo": f"erro: {str(e)[:50]}",
            }

    with _DISP_TODOS_CACHE_LOCK:
        _DISP_TODOS_CACHE = (time.monotonic() + DISP_TODOS_CACHE_TTL_SEG, dict(resultado))

    return resultado


# ============================================================
# WORKER PERIÓDICO DE LIMPEZA DE COOKIES EM ESTOQUE
# ============================================================
def limpar_cookies_expirados_uma_vez() -> Dict[str, int]:
    """
    Varre os cookies parados nos rotators e remove os que expiraram
    (ex.: proprietário trocou a senha ou assinatura venceu).
    Usa lock por cookie individual para não travar compras em andamento.
    """
    from core.verificador_contas import verificar_conta

    resumo = {"testados": 0, "removidos": 0}
    alvos = [
        ("hbo", "global"),
        ("hbo", "br"),
        ("crunchyroll", "unico"),
        ("netflix", "basic"),
        ("netflix", "standard"),
        ("netflix", "premium"),
        ("netflix", "premium_br"),
        ("primevideo", "global"),
        ("primevideo", "br"),
        ("clarotv", "basico"),
        ("clarotv", "premiere"),
    ]

    ja_vistos = set()

    for servico, variacao in alvos:
        try:
            mod, rotator, lista = _obter_rotator_e_fila(servico, variacao)
            if not mod or not rotator or not lista:
                continue

            for item in lista:
                nome = item.get("name") or ""
                chave = f"{servico}:{nome}"
                if not nome or chave in ja_vistos:
                    continue
                ja_vistos.add(chave)

                lock = _get_service_lock(servico)
                with lock:
                    arq = Path(item["file"]) if item.get("file") else None
                    if not arq or not arq.exists():
                        _remover_cookie_seguro(mod, rotator, item, "arquivo_ausente")
                        resumo["removidos"] += 1
                        continue

                    resumo["testados"] += 1
                    try:
                        chk = verificar_conta(servico, nome)
                        if not chk.get("ativa"):
                            motivo = str(chk.get("motivo") or "session_expired")
                            print(
                                f"🧹 [Worker Estoque] Removendo {servico}/{nome}: {motivo}",
                                flush=True,
                            )
                            _remover_cookie_seguro(mod, rotator, item, motivo)
                            resumo["removidos"] += 1
                    except Exception as e:
                        print(f"⚠️ [Worker Estoque] Erro checando {servico}/{nome}: {e}", flush=True)

                time.sleep(0.25)
        except Exception as e:
            print(f"⚠️ [Worker Estoque] Erro varrendo {servico}: {e}", flush=True)

    if resumo["removidos"] > 0:
        invalidar_cache_disponibilidade()

    return resumo


def iniciar_worker_limpeza_cookies(intervalo_seg: int = 900, delay_inicial_seg: int = 60):
    """Inicia thread daemon periódica (padrão: a cada 15 minutos)."""
    global _CLEANER_STARTED
    with _CLEANER_START_LOCK:
        if _CLEANER_STARTED:
            return None
        _CLEANER_STARTED = True

    def _loop():
        time.sleep(delay_inicial_seg)
        while True:
            try:
                print("🧹 [Worker Estoque] Iniciando varredura periódica de cookies...", flush=True)
                resumo = limpar_cookies_expirados_uma_vez()
                print(
                    f"✅ [Worker Estoque] Concluído: {resumo['testados']} testados, "
                    f"{resumo['removidos']} removidos",
                    flush=True,
                )
            except Exception as e:
                print(f"❌ [Worker Estoque] Falha no ciclo: {e}", flush=True)
            time.sleep(max(120, intervalo_seg))

    t = threading.Thread(target=_loop, daemon=True, name="cookie-cleaner-worker")
    t.start()
    print(f"🧹 Worker de limpeza de cookies agendado (a cada {intervalo_seg // 60} min)", flush=True)
    return t


# ============================================================
# ATIVAR — COM compra_uid OPCIONAL + LOCK POR SERVIÇO + RETRY 30
# ============================================================
def ativar(revenda_id: int, usuario_id: int, produto: str, codigo: str = None,
           compra_uid: str = None) -> Dict:
    produto_info = get_produto(produto)
    if not produto_info:
        return {"success": False, "error": "produto_invalido"}

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda or revenda["status"] != "ativo":
        return {"success": False, "error": "revenda_invalida"}

    if usuario_id is not None:
        usuario = db.get_usuario(usuario_id)
        if not usuario:
            return {"success": False, "error": "user_not_found"}

    preco = price_manager.get_preco_completo(revenda_id, produto)
    valor_venda = preco["venda"]
    valor_custo = preco["custo"]

    servico = produto_info["servico"]
    if servico in ("hbo", "crunchyroll", "primevideo", "clarotv"):
        if not codigo or not str(codigo).strip():
            return {"success": False, "error": "codigo_invalido"}
        codigo = str(codigo).strip().upper()

    if compra_uid:
        compra_existente = db.get_compra(compra_uid)
        if not compra_existente:
            return {"success": False, "error": "compra_nao_encontrada"}
        valor_venda = compra_existente["valor_pago"]
        valor_custo = compra_existente["custo"]
        if codigo and not compra_existente.get("codigo_cliente"):
            db.atualizar_compra(compra_uid, codigo_cliente=codigo)
    else:
        compra_uid = db.criar_compra(
            revenda_id=revenda_id, produto=produto,
            valor_pago=valor_venda, custo=valor_custo,
            usuario_id=usuario_id, codigo_cliente=codigo if codigo else None,
        )
        if not compra_uid:
            return {"success": False, "error": "erro_criar_compra"}

    engine = _get_engine(produto, conta_especifica=None)
    if not engine:
        db.marcar_compra_falha(compra_uid, "engine_indisponivel")
        return {"success": False, "error": "engine_indisponivel", "motivo": "Serviço indisponível", "compra_uid": compra_uid}

    lock = _get_service_lock(servico)
    with lock:
        try:
            resultado = _ativar_com_retry(
                engine, codigo, usuario_id,
                max_tentativas=MAX_TENTATIVAS_ATIVACAO
            )
        except Exception as e:
            erro_msg = f"excecao: {str(e)[:80]}"
            db.marcar_compra_falha(compra_uid, erro_msg)
            invalidar_cache_disponibilidade(produto)
            return {
                "success": False,
                "error": erro_msg,
                "motivo": "Erro interno durante a ativação",
                "compra_uid": compra_uid,
            }

    invalidar_cache_disponibilidade(produto)

    if resultado and resultado.get("success"):
        conta_usada = resultado.get("cookie_name") or "?"
        email_conta = resultado.get("email") or "?"
        pais = resultado.get("country") or "?"

        db.marcar_compra_ativada(
            compra_uid=compra_uid, codigo_cliente=codigo or "",
            conta_usada=conta_usada, email_conta=email_conta,
            pais=pais, resultado=resultado,
            tentativas=resultado.get("tentativa", 1),
        )
        db.add_log(acao="ativacao_sucesso",
                   detalhes=f"{produto} | {conta_usada}",
                   revenda_id=revenda_id, usuario_id=usuario_id)
        return {
            "success": True, "compra_uid": compra_uid,
            "valor_pago": valor_venda, "custo": valor_custo,
            "tentativas": resultado.get("tentativa", 1),
            "conta_usada": conta_usada, "email_conta": email_conta,
            "pais": pais, "dados_engine": resultado,
        }

    erro = resultado.get("error") if resultado else "resposta_vazia"
    tentativas = resultado.get("tentativas", 0) if resultado else 0
    motivo_traduzido = _traduzir_erro(erro)

    db.atualizar_compra(
        compra_uid,
        status_ativacao="falha",
        tentativas=tentativas,
        resultado_json=json.dumps(
            {"erro": erro, "motivo": motivo_traduzido, "tentativas": tentativas},
            ensure_ascii=False,
        ),
    )
    return {
        "success": False,
        "error": erro,
        "motivo": motivo_traduzido,
        "tentativas": tentativas,
        "compra_uid": compra_uid,
    }


# ============================================================
# REATIVAR — cobra a VENDA pro acerto + LOCK POR SERVIÇO + RETRY 30
# ============================================================
def reativar(compra_uid: str, modo: str = "reenvio", novo_codigo: str = None) -> Dict:
    compra = db.get_compra(compra_uid)
    if not compra:
        return {"success": False, "error": "compra_nao_encontrada"}

    check = db.pode_reativar(compra_uid)
    if not check["pode"]:
        return {"success": False, "error": "nao_pode_reativar", "motivo": check["motivo"]}

    if modo not in ("reenvio", "nova_conta"):
        return {"success": False, "error": "modo_invalido"}

    produto = compra["produto"]
    info_prod = get_produto(produto)
    servico = info_prod["servico"] if info_prod else produto.split("_")[0]
    is_netflix = produto.startswith("netflix")
    revenda_id = compra["revenda_id"]

    if modo == "nova_conta" and not is_netflix:
        if not novo_codigo or not str(novo_codigo).strip():
            return {"success": False, "error": "codigo_obrigatorio"}
        novo_codigo = str(novo_codigo).strip().upper()

    preco = price_manager.get_preco_completo(revenda_id, produto)
    valor_cobrado = preco["venda"]
    custo_cobrado = preco["custo"]

    compra_reac_uid = db.criar_compra(
        revenda_id=revenda_id,
        produto=produto,
        valor_pago=valor_cobrado,
        custo=custo_cobrado,
        usuario_id=compra["usuario_id"],
        codigo_cliente=novo_codigo if (modo == "nova_conta" and not is_netflix) else None,
    )
    if not compra_reac_uid:
        return {"success": False, "error": "erro_criar_compra"}

    db.marcar_compra_paga(compra_reac_uid, payment_id=f"reac_{compra_uid}")

    conta_especifica = compra["conta_usada"] if modo == "reenvio" else None
    engine = _get_engine(produto, conta_especifica=conta_especifica)
    if not engine:
        db.marcar_compra_falha(compra_reac_uid, "engine_indisponivel")
        return {"success": False, "error": "engine_indisponivel"}

    if modo == "reenvio":
        codigo = compra["codigo_cliente"]
    elif is_netflix:
        codigo = ""
    else:
        codigo = novo_codigo

    lock = _get_service_lock(servico)
    with lock:
        try:
            resultado = _ativar_com_retry(
                engine, codigo, compra["usuario_id"],
                max_tentativas=MAX_TENTATIVAS_ATIVACAO
            )
        except Exception as e:
            db.marcar_compra_falha(compra_reac_uid, f"excecao: {str(e)[:80]}")
            invalidar_cache_disponibilidade(produto)
            return {"success": False, "error": f"excecao: {str(e)[:80]}"}

    invalidar_cache_disponibilidade(produto)

    if not resultado or not resultado.get("success"):
        erro = resultado.get("error") if resultado else "resposta_vazia"
        db.marcar_compra_falha(compra_reac_uid, erro)
        return {"success": False, "error": erro}

    conta_nova = resultado.get("cookie_name") or "?"

    db.marcar_compra_ativada(
        compra_uid=compra_reac_uid,
        codigo_cliente=codigo or "",
        conta_usada=conta_nova,
        email_conta=resultado.get("email") or "?",
        pais=resultado.get("country") or "?",
        resultado=resultado,
        tentativas=resultado.get("tentativa", 1),
    )

    db.registrar_reativacao(
        compra_id=compra["id"], tipo=modo,
        codigo_antigo=compra["codigo_cliente"], codigo_novo=codigo,
        conta_antiga=compra["conta_usada"],
        conta_nova=conta_nova if modo == "nova_conta" else compra["conta_usada"],
    )

    campos_atualizar = {
        "codigo_cliente": codigo or None,
        "conta_usada": conta_nova,
        "email_conta": resultado.get("email") or "?",
        "pais": resultado.get("country") or "?",
        "status_ativacao": "ativa",
        "ativado_em": datetime.now().isoformat(),
        "resultado_json": json.dumps(resultado, ensure_ascii=False),
    }

    if not compra.get("data_expiracao_re"):
        revenda = db.get_revenda_por_id(revenda_id)
        dias_garantia = revenda.get("janela_reativacao", 10) if revenda else 10
        expira_iso = (datetime.now() + timedelta(days=dias_garantia)).isoformat()
        campos_atualizar["data_expiracao_re"] = expira_iso

    if compra["status_ativacao"] in ("falha", "processando", "pendente"):
        db.atualizar_compra(compra_uid, **campos_atualizar)
        print(f"   ✅ Compra original {compra_uid} atualizada para 'ativa'", flush=True)
    elif modo == "nova_conta":
        db.atualizar_compra(
            compra_uid,
            codigo_cliente=codigo or None,
            conta_usada=conta_nova,
            email_conta=resultado.get("email") or "?",
            pais=resultado.get("country") or "?",
        )

    db.add_log(
        acao=f"reativacao_{modo}",
        detalhes=f"{produto} | {compra_uid} | {conta_nova} | R$ {valor_cobrado:.2f}",
        revenda_id=revenda_id,
        usuario_id=compra["usuario_id"],
    )

    return {
        "success": True, "modo": modo, "compra_uid": compra_uid,
        "conta_usada": conta_nova,
        "email_conta": resultado.get("email") or "?",
        "dados_engine": resultado,
        "compra_reativacao_uid": compra_reac_uid,
        "valor_cobrado": valor_cobrado,
    }


# ============================================================
# TRADUÇÃO
# ============================================================
def _traduzir_erro(erro: str) -> str:
    if not erro:
        return "Erro desconhecido"
    e = str(erro).lower()
    traducoes = {
        "invalid_code": "Código inválido",
        "expired_code": "Código expirado",
        "user_not_found": "Usuário não encontrado",
        "sem_contas": "Nenhuma conta disponível",
        "nenhuma conta": "Nenhuma conta disponível",
        "timeout_global": "Ativação demorou demais",
        "engine_indisponivel": "Serviço indisponível",
        "esgotou_tentativas": "Não foi possível ativar",
    }
    for k, v in traducoes.items():
        if k in e:
            return v
    return erro


def consultar_status(compra_uid: str) -> Dict:
    compra = db.get_compra(compra_uid)
    if not compra:
        return {"success": False, "error": "compra_nao_encontrada"}
    return {
        "success": True, "compra_uid": compra_uid,
        "produto": compra["produto"],
        "status_pagamento": compra["status_pagamento"],
        "status_ativacao": compra["status_ativacao"],
        "codigo_cliente": compra["codigo_cliente"],
        "conta_usada": compra["conta_usada"],
        "email_conta": compra["email_conta"],
        "pais": compra["pais"],
        "tentativas": compra["tentativas"],
        "reativacoes_count": compra["reativacoes_count"],
        "data_expiracao_re": compra["data_expiracao_re"],
        "criado_em": compra["criado_em"],
        "ativado_em": compra["ativado_em"],
    }


def pode_reativar(compra_uid: str) -> Dict:
    return db.pode_reativar(compra_uid)
