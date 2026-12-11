# handlers/hbomax/engine.py
# ============================================================
# Engine HBO Max — SÓ ATIVAÇÃO
# ============================================================
# - Valida cookies
# - Rotator com 2 filas (global + BR)
# - Ativa código TV
# - Retorna dict {"success": True/False, ...}
#
# ⚠️ NÃO cobra saldo, NÃO conhece usuário, NÃO grava histórico.
#    Isso é responsabilidade do activation_manager.py
# ============================================================

import os
import re
import json
import base64
import uuid
import shutil
import time
import threading
import requests
from pathlib import Path
from datetime import datetime
from threading import Lock
from typing import Dict, Optional, Tuple

from config import (
    COOKIES_HBO_DIR as COOKIE_DIR,
    COOKIES_INVALID_DIR as INVALID_DIR,
    COOKIES_REMOVED_DIR as REMOVED_DIR,
    DATA_DIR,
)

# ============ CONSTANTES ============
HBOMAX_JSON = DATA_DIR / "hbomax_cookies.json"
HBOMAX_JSON_BR = DATA_DIR / "hbomax_cookies_br.json"

REQUEST_TIMEOUT = 30

# Cria diretórios
for d in [COOKIE_DIR, DATA_DIR, INVALID_DIR, REMOVED_DIR]:
    d.mkdir(parents=True, exist_ok=True)


# ============================================================
# UTILITÁRIOS
# ============================================================

def safe_print(text):
    try:
        print(text)
    except UnicodeEncodeError:
        print("[Caractere não suportado]")


def decode_jwt(token: str) -> Optional[Dict]:
    """Decodifica JWT pra extrair infos."""
    try:
        parts = token.split('.')
        if len(parts) >= 2:
            payload = parts[1]
            payload += '=' * (4 - len(payload) % 4)
            decoded = base64.b64decode(payload)
            return json.loads(decoded)
        return None
    except Exception:
        return None


def extract_st_token(content: str) -> Optional[str]:
    """Extrai o token ST de um cookie HBO."""
    # Formato "st: eyJ..."
    match = re.search(r'^st:\s*(eyJ[A-Za-z0-9_\-\.]+)', content, re.MULTILINE)
    if match:
        return match.group(1)

    # Formato "st=eyJ..."
    match = re.search(r'st=(eyJ[A-Za-z0-9_\-\.]+)', content)
    if match:
        return match.group(1)

    # Qualquer JWT
    match = re.search(r'(eyJ[A-Za-z0-9_\-\.]+)', content)
    if match:
        token = match.group(1)
        if len(token.split('.')) == 3:
            return token

    # Netscape
    for line in content.split("\n"):
        if "\t" in line:
            parts = line.split("\t")
            if len(parts) >= 7 and parts[5] == "st":
                return parts[6].strip()

    # JSON
    try:
        data = json.loads(content)
        if isinstance(data, dict) and "st" in data:
            return data["st"]
    except Exception:
        pass

    return None


def get_region_from_jwt(st_token: str) -> str:
    """Determina região pelo JWT."""
    decoded = decode_jwt(st_token)
    if decoded:
        subdivision = decoded.get('subdivision', '')
        if 'amer' in subdivision:
            return 'amer'
        elif 'emea' in subdivision:
            return 'emea'
        elif 'latam' in subdivision:
            return 'latam'
        elif 'apac' in subdivision:
            return 'apac'
    return 'amer'


def get_country_code_from_jwt(st_token: str) -> str:
    """Extrai country code do JWT."""
    decoded = decode_jwt(st_token)
    if decoded:
        for key in ['country', 'countryCode', 'territory',
                    'verifiedHomeTerritory', 'homeTerritory']:
            value = decoded.get(key, '')
            if value and len(value) == 2:
                return value.upper()
    return ''


# ============================================================
# ENDPOINTS
# ============================================================

ENDPOINTS = {
    "amer": {
        "validate": "https://default.any-amer.prd.api.hbomax.com/authentication/linkDevice/validate",
        "connect": "https://default.any-amer.prd.api.hbomax.com/authentication/linkDevice/connect",
    },
    "emea": {
        "validate": "https://default.any-emea.prd.api.hbomax.com/authentication/linkDevice/validate",
        "connect": "https://default.any-emea.prd.api.hbomax.com/authentication/linkDevice/connect",
    },
    "latam": {
        "validate": "https://default.any-latam.prd.api.hbomax.com/authentication/linkDevice/validate",
        "connect": "https://default.any-latam.prd.api.hbomax.com/authentication/linkDevice/connect",
    },
    "apac": {
        "validate": "https://default.any-apac.prd.api.hbomax.com/authentication/linkDevice/validate",
        "connect": "https://default.any-apac.prd.api.hbomax.com/authentication/linkDevice/connect",
    },
}

COUNTRY_CODES = {
    "TR": "Turkey 🇹🇷", "US": "United States 🇺🇸", "IN": "India 🇮🇳",
    "GB": "United Kingdom 🇬🇧", "FR": "France 🇫🇷", "DE": "Germany 🇩🇪",
    "ES": "Spain 🇪🇸", "IT": "Italy 🇮🇹", "BR": "Brazil 🇧🇷",
    "MX": "Mexico 🇲🇽", "AR": "Argentina 🇦🇷", "CA": "Canada 🇨🇦",
    "AU": "Australia 🇦🇺", "JP": "Japan 🇯🇵", "KR": "South Korea 🇰🇷",
    "TH": "Thailand 🇹🇭", "PL": "Poland 🇵🇱",
}


def get_country_name(country_code):
    return COUNTRY_CODES.get(country_code, f"🌍 {country_code}")


# ============================================================
# VALIDAÇÃO DE CONTA
# ============================================================

def get_user_info(st_token: str, region: str) -> Optional[Dict]:
    """Info do usuário via API HBO."""
    url = f"https://default.beam-{region}.prd.api.hbomax.com/users/me"
    headers = {
        "accept": "*/*",
        "accept-language": "en-US,en;q=0.9",
        "content-type": "application/json",
        "cookie": f"st={st_token}",
        "origin": "https://play.hbomax.com",
        "referer": "https://play.hbomax.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "x-disco-client": "WEB:10:hbomax:7.4.0",
        "x-disco-params": "realm=bolt,bid=beam,features=ar",
        "x-device-info": "hbomax/7.4.0 (desktop/desktop; Windows/10; test/test)",
    }
    try:
        r = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
        if r.status_code == 200:
            return r.json()
        return None
    except Exception:
        return None


def validate_and_get_info(st_token: str, region: str) -> Tuple[bool, Optional[str], Optional[str], Optional[str]]:
    """
    Valida conta. Retorna (valid, email, country_display, country_code).
    """
    user_data = get_user_info(st_token, region)
    if not user_data:
        return False, None, None, None

    if 'data' in user_data and 'attributes' in user_data['data']:
        attrs = user_data['data']['attributes']
        email = attrs.get('username', 'Unknown')
        if email and '@' not in email:
            email = f"{email}@hbomax.com"

        raw_country = attrs.get('verifiedHomeTerritory', '') or attrs.get('homeTerritory', '')
        country_code = raw_country.upper() if raw_country else ''

        if not country_code:
            country_code = get_country_code_from_jwt(st_token)

        country_display = COUNTRY_CODES.get(country_code, f"🌍 {country_code}" if country_code else "Unknown")

        return True, email, country_display, country_code

    return False, None, None, None


# ============================================================
# ATIVAÇÃO TV
# ============================================================

def _generate_device_info():
    device_id = str(uuid.uuid4())
    device_info = {
        "deviceId": device_id,
        "deviceName": "Chrome",
        "deviceModel": "Windows",
        "deviceType": "BROWSER",
        "osVersion": "10.0.0",
        "appVersion": "7.4.0",
        "manufacturer": "Google",
        "screenWidth": 1920,
        "screenHeight": 1080,
        "language": "en-US",
        "timezone": "America/New_York",
    }
    return base64.b64encode(json.dumps(device_info).encode()).decode()


def activate_tv_code(st_token: str, tv_code: str, region: str) -> Tuple[bool, str]:
    """Ativa o código TV na HBO."""
    device_info_b64 = _generate_device_info()
    client_id = f"web_{uuid.uuid4().hex[:16]}"

    headers = {
        "accept": "*/*",
        "content-type": "application/json",
        "cookie": f"st={st_token}",
        "origin": "https://auth.hbomax.com",
        "referer": "https://auth.hbomax.com/",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "x-disco-client": "WEB:10:hbomax:7.4.0",
        "x-disco-params": f"realm=bolt,bid=beam,features=ar,clientId={client_id}",
        "x-disco-device-info": device_info_b64,
        "x-device-info": "hbomax/7.4.0 (desktop/desktop; Windows/10; test/test)",
        "x-wbd-ace": "MjAyNi0wNi0xMVQxOTowNzo1M1p8VVMtQ0F8U0x8MVlOTg==",
        "x-wbd-device-consent": "gpc=0",
        "x-wbd-preferred-language": "en-US,en",
        "x-wbd-time-zone": "Asia/Calcutta",
        "sec-ch-ua": '"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-site",
    }

    try:
        payload = {"linkingCode": tv_code}
        validate_url = ENDPOINTS[region]["validate"]
        connect_url = ENDPOINTS[region]["connect"]

        r1 = requests.post(validate_url, headers=headers, json=payload, timeout=REQUEST_TIMEOUT)

        if r1.status_code in (200, 204):
            r2 = requests.post(connect_url, headers=headers, json=payload, timeout=REQUEST_TIMEOUT)
            if r2.status_code in (200, 204):
                return True, "success"
            else:
                return False, "activation_failed"
        else:
            if r1.status_code == 400:
                try:
                    error_data = r1.json()
                    if 'errors' in error_data:
                        for error in error_data['errors']:
                            if error.get('code') == 'invalid.code':
                                return False, "invalid_code"
                            elif error.get('code') == 'expired.code':
                                return False, "expired_code"
                except Exception:
                    pass
            return False, "unknown_error"
    except Exception as e:
        safe_print(f"Erro na ativação HBO: {e}")
        return False, "exception"


# ============================================================
# ROTATOR — 2 FILAS (GLOBAL + BR)
# ============================================================

class CookieRotator:
    """
    Rotator com 2 filas:
    - 'global': contas NÃO-BR
    - 'br': contas BR
    """
    def __init__(self):
        self.lock = Lock()
        self.cookies_global = []
        self.cookies_br = []
        self.current_index_global = 0
        self.current_index_br = 0
        self.stats = {
            'global': {'valid': 0, 'used': 0},
            'br': {'valid': 0, 'used': 0},
        }
        self.load_cookies()

    def load_cookies(self):
        # Fila GLOBAL
        try:
            if HBOMAX_JSON.exists():
                with open(HBOMAX_JSON, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.cookies_global = data.get('cookies', [])
                    self.current_index_global = data.get('current_index', 0)
                    self.stats['global']['valid'] = len(self.cookies_global)
                    safe_print(f"📊 HBO Global: {len(self.cookies_global)} contas")
        except Exception as e:
            safe_print(f"Erro ao carregar HBO Global: {e}")
            self.cookies_global = []

        # Fila BR
        try:
            if HBOMAX_JSON_BR.exists():
                with open(HBOMAX_JSON_BR, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.cookies_br = data.get('cookies', [])
                    self.current_index_br = data.get('current_index', 0)
                    self.stats['br']['valid'] = len(self.cookies_br)
                    safe_print(f"📊 HBO BR: {len(self.cookies_br)} contas")
        except Exception as e:
            safe_print(f"Erro ao carregar HBO BR: {e}")
            self.cookies_br = []

        self.migrate_br_cookies()

    def migrate_br_cookies(self):
        """Move contas BR do global para o BR."""
        br_from_global = []
        non_br_global = []

        for c in self.cookies_global:
            country = c.get('country_code', '').upper()
            country_display = c.get('country', '')
            is_br = (country == 'BR') or ('Brazil' in country_display)

            if is_br:
                existing_names = {x.get('name') for x in self.cookies_br}
                if c.get('name') not in existing_names:
                    br_from_global.append(c)
            else:
                non_br_global.append(c)

        if br_from_global:
            safe_print(f"🔀 Migrando {len(br_from_global)} contas BR...")
            self.cookies_br.extend(br_from_global)
            self.cookies_global = non_br_global
            self.stats['global']['valid'] = len(self.cookies_global)
            self.stats['br']['valid'] = len(self.cookies_br)
            self.save_global()
            self.save_br()

    def save_global(self):
        try:
            data_to_save = []
            for c in self.cookies_global:
                c_copy = c.copy()
                c_copy.pop('content', None)
                data_to_save.append(c_copy)
            with open(HBOMAX_JSON, 'w', encoding='utf-8') as f:
                json.dump({
                    'cookies': data_to_save,
                    'current_index': self.current_index_global,
                    'last_update': datetime.now().isoformat()
                }, f, indent=2, ensure_ascii=False)
        except Exception as e:
            safe_print(f"Erro ao salvar HBO Global: {e}")

    def save_br(self):
        try:
            data_to_save = []
            for c in self.cookies_br:
                c_copy = c.copy()
                c_copy.pop('content', None)
                data_to_save.append(c_copy)
            with open(HBOMAX_JSON_BR, 'w', encoding='utf-8') as f:
                json.dump({
                    'cookies': data_to_save,
                    'current_index': self.current_index_br,
                    'last_update': datetime.now().isoformat()
                }, f, indent=2, ensure_ascii=False)
        except Exception as e:
            safe_print(f"Erro ao salvar HBO BR: {e}")

    def add_valid_cookie(self, cookie_file, st_token, email, country, country_code=''):
        with self.lock:
            for existing in self.cookies_global + self.cookies_br:
                if existing.get('file') == str(cookie_file):
                    return

            is_br = (country_code.upper() == 'BR') or ('Brazil' in country)

            cookie_data = {
                'file': str(cookie_file),
                'name': cookie_file.name,
                'st_token': st_token[:20] + '...',
                'email': email,
                'country': country,
                'country_code': country_code.upper() if country_code else '',
                'first_seen': datetime.now().isoformat(),
                'times_used': 0,
                'last_used': None,
                'region': get_region_from_jwt(st_token),
            }

            if is_br:
                self.cookies_br.append(cookie_data)
                self.stats['br']['valid'] = len(self.cookies_br)
                self.save_br()
            else:
                self.cookies_global.append(cookie_data)
                self.stats['global']['valid'] = len(self.cookies_global)
                self.save_global()

    def _get_next(self, cookies_list, current_index, save_func):
        if not cookies_list:
            return None, current_index

        # Remove cookies cujos arquivos sumiram
        valid_cookies = [c for c in cookies_list if Path(c['file']).exists()]
        if len(valid_cookies) != len(cookies_list):
            cookies_list[:] = valid_cookies
            save_func()

        if not cookies_list:
            return None, 0

        idx = current_index if current_index < len(cookies_list) else 0
        chosen = cookies_list[idx]
        new_index = (idx + 1) % len(cookies_list)

        chosen['times_used'] = chosen.get('times_used', 0) + 1
        chosen['last_used'] = datetime.now().isoformat()

        return chosen, new_index

    def get_next_cookie(self, mode='global'):
        """mode='global' ou 'br'."""
        with self.lock:
            if mode == 'br':
                chosen, self.current_index_br = self._get_next(
                    self.cookies_br, self.current_index_br, self.save_br
                )
                if chosen:
                    self.cookies_br = [c for c in self.cookies_br if Path(c['file']).exists()]
                    self.stats['br']['valid'] = len(self.cookies_br)
                    self.stats['br']['used'] += 1
                    self.save_br()
                return chosen
            else:
                chosen, self.current_index_global = self._get_next(
                    self.cookies_global, self.current_index_global, self.save_global
                )
                if chosen:
                    self.cookies_global = [c for c in self.cookies_global if Path(c['file']).exists()]
                    self.stats['global']['valid'] = len(self.cookies_global)
                    self.stats['global']['used'] += 1
                    self.save_global()
                return chosen

    def get_next_cookie_preview(self, mode='global'):
        if mode == 'br':
            cookies = self.cookies_br
            idx = self.current_index_br
        else:
            cookies = self.cookies_global
            idx = self.current_index_global
        if not cookies:
            return None
        if idx >= len(cookies):
            idx = 0
        return cookies[idx]

    def remove_cookie(self, cookie_name):
        with self.lock:
            removed_global = False
            self.cookies_global = [c for c in self.cookies_global if c['name'] != cookie_name]
            if len(self.cookies_global) != self.stats['global']['valid']:
                self.stats['global']['valid'] = len(self.cookies_global)
                removed_global = True
            if removed_global:
                self.save_global()

            removed_br = False
            self.cookies_br = [c for c in self.cookies_br if c['name'] != cookie_name]
            if len(self.cookies_br) != self.stats['br']['valid']:
                self.stats['br']['valid'] = len(self.cookies_br)
                removed_br = True
            if removed_br:
                self.save_br()

    def get_stats(self):
        return {
            'total_valid': self.stats['global']['valid'] + self.stats['br']['valid'],
            'global': {
                'valid': self.stats['global']['valid'],
                'used': self.stats['global']['used'],
                'current_index': self.current_index_global,
            },
            'br': {
                'valid': self.stats['br']['valid'],
                'used': self.stats['br']['used'],
                'current_index': self.current_index_br,
            },
        }


# ============================================================
# INSTÂNCIA
# ============================================================

try:
    cookie_rotator = CookieRotator()
    safe_print("✅ HBO CookieRotator inicializado!")
except Exception as e:
    safe_print(f"❌ Erro ao inicializar HBO CookieRotator: {e}")
    cookie_rotator = None


# ============================================================
# ARQUIVOS
# ============================================================

def get_cookie_files():
    if not COOKIE_DIR.exists():
        return []
    return [f for f in COOKIE_DIR.iterdir() if f.is_file() and f.suffix in ('.txt', '.json')]


def read_cookie_file(file_path):
    try:
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()
            st_token = extract_st_token(content)
            if st_token:
                return st_token, content
            return None, "Token ST não encontrado"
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
        except Exception:
            pass
        return False


# ============================================================
# SCAN
# ============================================================

def scan_and_update_valid_cookies():
    """Escaneia a pasta cookiesh/ e popula o rotator."""
    safe_print("🔍 Scan HBO iniciado...")
    cookie_files = get_cookie_files()
    safe_print(f"📁 Encontrados {len(cookie_files)} arquivos")

    stats = {'valid': 0, 'valid_br': 0, 'invalid': 0, 'expired': 0}

    for cookie_file in cookie_files:
        if not cookie_rotator:
            break

        # Já existe?
        existing = next(
            (c for c in cookie_rotator.cookies_global + cookie_rotator.cookies_br
             if c['name'] == cookie_file.name),
            None
        )
        if existing:
            continue

        st_token, error = read_cookie_file(cookie_file)
        if not st_token:
            safe_print(f"❌ {cookie_file.name}: {error}")
            remove_invalid_cookie(cookie_file, error)
            stats['invalid'] += 1
            continue

        # Verifica expiração
        decoded = decode_jwt(st_token)
        if decoded:
            exp = decoded.get('exp', 0)
            if exp:
                exp_date = datetime.fromtimestamp(exp)
                if exp_date < datetime.now():
                    safe_print(f"⏰ Expirado: {cookie_file.name}")
                    remove_invalid_cookie(cookie_file, "Token expirado")
                    stats['expired'] += 1
                    continue

        region = get_region_from_jwt(st_token)
        valid, email, country, country_code = validate_and_get_info(st_token, region)

        if valid:
            cookie_rotator.add_valid_cookie(cookie_file, st_token, email, country, country_code)
            if country_code.upper() == 'BR':
                stats['valid_br'] += 1
                safe_print(f"✅ BR: {cookie_file.name} | {email}")
            else:
                stats['valid'] += 1
                safe_print(f"✅ Global: {cookie_file.name} | {email} | {country}")
        else:
            safe_print(f"❌ Inválido: {cookie_file.name}")
            remove_invalid_cookie(cookie_file, "Conta inválida")
            stats['invalid'] += 1

    if cookie_rotator:
        s = cookie_rotator.get_stats()
        safe_print(f"📊 Scan HBO: 🌍 {s['global']['valid']} | 🇧🇷 {s['br']['valid']}")


# ============================================================
# ⭐ FUNÇÃO PÚBLICA DE ATIVAÇÃO
# ============================================================

def activate_hbo(tv_code: str, mode: str = 'global') -> Dict:
    """
    Ativa um código HBO na próxima conta da fila.

    Args:
        tv_code: código de 6 dígitos
        mode: 'global' ou 'br'

    Retorna:
        Sucesso:
          {
            "success": True,
            "email": "user@hbo.com",
            "country": "Brazil 🇧🇷",
            "country_code": "BR",
            "region": "AMER",
            "cookie_name": "hbo_br_001.txt"
          }
        Falha:
          {"success": False, "error": "invalid_code" | "expired_code" | "sem_contas" | ...}
    """
    try:
        if not cookie_rotator:
            return {"success": False, "error": "sistema_offline"}

        if not tv_code or not str(tv_code).strip():
            return {"success": False, "error": "invalid_code"}

        # Busca próxima conta
        selected = cookie_rotator.get_next_cookie(mode=mode)
        if not selected:
            return {
                "success": False,
                "error": "sem_contas",
                "message": f"Nenhuma conta {'BR' if mode == 'br' else 'Global'} disponível"
            }

        cookie_file = Path(selected['file'])
        if not cookie_file.exists():
            cookie_rotator.remove_cookie(selected['name'])
            return {"success": False, "error": "sem_contas"}

        # Lê cookie
        st_token, content = read_cookie_file(cookie_file)
        if not st_token:
            cookie_rotator.remove_cookie(selected['name'])
            return {"success": False, "error": "cookie_invalido"}

        region = get_region_from_jwt(st_token)

        # Revalida a conta
        valid, email, country, country_code = validate_and_get_info(st_token, region)
        if not valid:
            cookie_rotator.remove_cookie(selected['name'])
            remove_invalid_cookie(cookie_file, "Conta inativa")
            return {"success": False, "error": "conta_inativa"}

        # Confirma modo BR
        if mode == 'br' and country_code.upper() != 'BR':
            cookie_rotator.remove_cookie(selected['name'])
            return {"success": False, "error": "conta_nao_br"}

        # Ativa o código
        success, status = activate_tv_code(st_token, tv_code, region)

        if success:
            return {
                "success": True,
                "email": email,
                "country": country,
                "country_code": country_code,
                "region": region.upper(),
                "cookie_name": selected['name'],
            }

        # Erro na ativação
        if status in ("invalid_code", "expired_code"):
            return {"success": False, "error": status}

        # Outros erros: remove cookie se for problema de sessão
        if "session" in str(status).lower() or "expired" in str(status).lower():
            cookie_rotator.remove_cookie(selected['name'])
            remove_invalid_cookie(cookie_file, status)

        return {"success": False, "error": status}

    except Exception as e:
        safe_print(f"❌ Erro activate_hbo: {e}")
        return {"success": False, "error": f"excecao: {str(e)[:80]}"}


# ============================================================
# BACKGROUND CHECKER
# ============================================================

def start_background_checker():
    def _checker():
        time.sleep(3)
        try:
            safe_print("🔄 Verificação HBO em background...")
            scan_and_update_valid_cookies()
        except Exception as e:
            safe_print(f"❌ Erro no scan HBO: {e}")

    threading.Thread(target=_checker, daemon=True).start()


start_background_checker()