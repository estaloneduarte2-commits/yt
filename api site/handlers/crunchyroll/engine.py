# handlers/crunchyroll/engine.py
# ============================================================
# Engine Crunchyroll — SÓ ATIVAÇÃO
# ============================================================
# - Valida cookies (etp_rt)
# - Rotator com 1 fila
# - Ativa código TV
# - Retorna dict {"success": True/False, ...}
#
# ⚠️ NÃO cobra saldo, NÃO conhece usuário, NÃO grava histórico.
# ============================================================

import os
import re
import json
import uuid
import base64
import shutil
import time
import threading
import requests
from pathlib import Path
from datetime import datetime
from threading import Lock
from typing import Dict, Optional, Tuple

from config import (
    COOKIES_CR_DIR as COOKIE_DIR,
    COOKIES_INVALID_DIR as INVALID_DIR,
    COOKIES_REMOVED_DIR as REMOVED_DIR,
    DATA_DIR,
)

# ============ CONSTANTES ============
CRUNCHYROLL_JSON = DATA_DIR / "crunchyroll_cookies.json"

REQUEST_TIMEOUT = 30
MAX_ATTEMPTS_PER_ACTIVATION = 8

# 👇 Validações obrigatórias antes de ativar
BLOCK_FREE_ACCOUNTS = True
BLOCK_INACTIVE_SUBSCRIPTIONS = True
BLOCK_EXPIRED_SUBSCRIPTIONS = True
BLOCK_NO_RENEWAL_DATE = True

FREE_PLAN_NAMES = {"FREE", "", "N/A", "UNKNOWN", "NONE"}
VALID_STATUSES = {"active", "unknown", ""}

# Cria diretórios
for d in [COOKIE_DIR, DATA_DIR, INVALID_DIR, REMOVED_DIR]:
    d.mkdir(parents=True, exist_ok=True)

# ============ ENDPOINTS ============
BASE_URL = "https://www.crunchyroll.com"
BETA_API = "https://beta-api.crunchyroll.com"

ENDPOINTS = {
    "token": f"{BASE_URL}/auth/v1/token",
    "device": f"{BASE_URL}/auth/v1/device",
    "me": f"{BETA_API}/accounts/v1/me",
    "products": f"{BETA_API}/subs/v1/subscriptions/{{external_id}}/products",
    "benefits": f"{BETA_API}/subs/v1/subscriptions/{{external_id}}/benefits",
    "renewal": f"{BETA_API}/subs/v4/accounts/{{profile_id}}/subscriptions",
}

COUNTRY_CODES = {
    "US": "United States 🇺🇸", "BR": "Brazil 🇧🇷", "GB": "United Kingdom 🇬🇧",
    "CA": "Canada 🇨🇦", "AU": "Australia 🇦🇺", "DE": "Germany 🇩🇪",
    "FR": "France 🇫🇷", "IN": "India 🇮🇳", "JP": "Japan 🇯🇵",
    "MX": "Mexico 🇲🇽", "ES": "Spain 🇪🇸", "IT": "Italy 🇮🇹",
    "PT": "Portugal 🇵🇹", "AR": "Argentina 🇦🇷", "CL": "Chile 🇨🇱",
    "CO": "Colombia 🇨🇴", "PE": "Peru 🇵🇪", "RU": "Russia 🇷🇺",
    "SA": "Saudi Arabia 🇸🇦", "AE": "UAE 🇦🇪", "PH": "Philippines 🇵🇭",
    "TH": "Thailand 🇹🇭", "ID": "Indonesia 🇮🇩", "MY": "Malaysia 🇲🇾",
    "NG": "Nigeria 🇳🇬", "CR": "Costa Rica 🇨🇷", "PL": "Poland 🇵🇱",
    "EC": "Ecuador 🇪🇨",
}

USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36"
)


# ============================================================
# UTILITÁRIOS
# ============================================================

def safe_print(text):
    try:
        print(text)
    except UnicodeEncodeError:
        print("[Caractere não suportado]")


def get_country_name(country_code):
    return COUNTRY_CODES.get(country_code, f"🌍 {country_code}" if country_code else "Unknown")


def generate_uuid():
    return str(uuid.uuid4())


def parse_between(text, left_delim, right_delim):
    try:
        start = text.find(left_delim)
        if start == -1:
            return ""
        start += len(left_delim)
        end = text.find(right_delim, start)
        if end == -1:
            return ""
        return text[start:end]
    except Exception:
        return ""


def is_free_plan(plan: str) -> bool:
    if not plan:
        return True
    return plan.strip().upper() in FREE_PLAN_NAMES


def is_subscription_valid(status: str, expiry: str, days_left) -> Tuple[bool, str]:
    """Valida se a assinatura está OK."""
    if BLOCK_NO_RENEWAL_DATE and not expiry:
        return False, "sem data de renovação"

    if BLOCK_INACTIVE_SUBSCRIPTIONS and status and status not in VALID_STATUSES:
        return False, f"assinatura {status}"

    if BLOCK_EXPIRED_SUBSCRIPTIONS and expiry and days_left != "N/A":
        try:
            if int(days_left) <= 0:
                return False, "assinatura expirada"
        except Exception:
            pass

    return True, ""


# ============================================================
# PARSER DE COOKIE
# ============================================================

def parse_cookie_content(content: str) -> Dict[str, str]:
    cookies = {}
    content_stripped = content.strip()

    # 1. JSON
    if content_stripped.startswith('[') or content_stripped.startswith('{'):
        try:
            data = json.loads(content_stripped)
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and 'name' in item and 'value' in item:
                        cookies[item['name']] = item['value']
            elif isinstance(data, dict):
                if 'cookies' in data and isinstance(data['cookies'], list):
                    for item in data['cookies']:
                        if isinstance(item, dict) and 'name' in item and 'value' in item:
                            cookies[item['name']] = item['value']
                else:
                    for k, v in data.items():
                        if isinstance(v, str):
                            cookies[k] = v
            if 'etp_rt' in cookies:
                return cookies
        except json.JSONDecodeError:
            pass

    # 2. Netscape
    netscape_found = False
    for line in content.split('\n'):
        line = line.strip()
        if not line:
            continue
        if line.startswith('#HttpOnly_'):
            line = line[10:]
        elif line.startswith('#'):
            continue
        parts = line.split('\t')
        if len(parts) >= 7:
            name = parts[5].strip()
            value = parts[6].strip()
            if name and value:
                cookies[name] = value
                netscape_found = True
    if netscape_found and 'etp_rt' in cookies:
        return cookies

    # 3. Header string
    header_match = re.search(r'[Cc]ookie:\s*(.+)', content)
    if header_match:
        for pair in header_match.group(1).split(';'):
            if '=' in pair:
                k, v = pair.split('=', 1)
                cookies[k.strip()] = v.strip()
        if 'etp_rt' in cookies:
            return cookies

    # 4. name=value
    if 'etp_rt' not in cookies:
        for match in re.finditer(r'([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*([^;\s\n]+)', content):
            k = match.group(1).strip()
            v = match.group(2).strip().strip('"\'')
            if k and v:
                cookies[k] = v

    # 5. name: value
    if 'etp_rt' not in cookies:
        for line in content.split('\n'):
            line = line.strip()
            if ':' in line and '=' not in line:
                k, _, v = line.partition(':')
                k = k.strip()
                v = v.strip().strip('"\'')
                if k and v and not k.startswith('#'):
                    cookies[k] = v

    # 6. Regex etp_rt
    if 'etp_rt' not in cookies:
        m = re.search(r'etp_rt["\s:=]+([a-f0-9-]{20,})', content, re.IGNORECASE)
        if m:
            cookies['etp_rt'] = m.group(1)

    return cookies


def extract_etp_rt(content: str) -> Optional[str]:
    return parse_cookie_content(content).get('etp_rt')


# ============================================================
# AUTENTICAÇÃO
# ============================================================

def get_access_token(etp_rt: str, cookies: Dict[str, str]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Content-Type": "application/x-www-form-urlencoded",
        "Authorization": "Basic bm9haWhkZXZtXzZpeWcwYThsMHE6",
        "Origin": BASE_URL,
        "Referer": f"{BASE_URL}/activate",
        "ETP-Anonymous-Id": cookies.get('ajs_anonymous_id', generate_uuid()),
    }
    data = f"device_id={generate_uuid()}&device_type=Chrome%20on%20Android&grant_type=etp_rt_cookie"
    try:
        r = requests.post(ENDPOINTS["token"], headers=headers, data=data,
                          cookies=cookies, timeout=REQUEST_TIMEOUT)
        if r.status_code != 200:
            return None, None, f"HTTP {r.status_code}"
        source = r.text
        access_token = parse_between(source, '"access_token":"', '"')
        profile_id = parse_between(source, '"profile_id":"', '"')
        if not access_token:
            return None, None, "Token não encontrado"
        return access_token, profile_id, None
    except Exception as e:
        return None, None, str(e)


def get_account_info(access_token: str) -> Optional[Dict]:
    headers = {"User-Agent": USER_AGENT, "Authorization": f"Bearer {access_token}"}
    try:
        r = requests.get(ENDPOINTS["me"], headers=headers, timeout=REQUEST_TIMEOUT)
        if r.status_code != 200:
            return None
        return {
            "external_id": parse_between(r.text, '"external_id":"', '"'),
            "email": parse_between(r.text, '"email":"', '"'),
            "raw": r.text,
        }
    except Exception:
        return None


def detect_plan_from_sku(sku: str) -> str:
    if not sku:
        return "FREE"
    s = sku.lower()
    if "ultimate" in s:
        return "ULTIMATE FAN"
    if "mega" in s:
        return "MEGA FAN"
    if "fan" in s:
        return "FAN"
    return "FREE"


def get_subscription_info(access_token: str, external_id: str, profile_id: str) -> Dict:
    headers = {"User-Agent": USER_AGENT, "Authorization": f"Bearer {access_token}"}
    info = {
        "country": "Unknown", "country_code": "", "plan": "FREE",
        "sku": "", "expiry": "", "days_left": "N/A",
        "status": "unknown", "is_active": False,
    }

    # SKU / plano
    try:
        r = requests.get(ENDPOINTS["products"].format(external_id=external_id),
                         headers=headers, timeout=REQUEST_TIMEOUT)
        if r.status_code == 200:
            sku = parse_between(r.text, ',"sku":"', '"')
            info["sku"] = sku
            info["plan"] = detect_plan_from_sku(sku)
    except Exception:
        pass

    # Fallback via streams
    if is_free_plan(info["plan"]):
        try:
            r = requests.get(ENDPOINTS["benefits"].format(external_id=external_id),
                             headers=headers, timeout=REQUEST_TIMEOUT)
            if r.status_code == 200:
                streams = parse_between(r.text, '"benefit":"concurrent_', '"')
                if streams:
                    plan_map = {"1": "FAN", "4": "MEGA FAN", "6": "ULTIMATE FAN"}
                    if streams in plan_map:
                        info["plan"] = plan_map[streams]
        except Exception:
            pass

    # País
    try:
        r = requests.get(ENDPOINTS["benefits"].format(external_id=external_id),
                         headers=headers, timeout=REQUEST_TIMEOUT)
        if r.status_code == 200:
            cc = parse_between(r.text, '"subscription_country":"', '"')
            info["country_code"] = cc
            info["country"] = get_country_name(cc)
    except Exception:
        pass

    # Status + expiração
    try:
        r = requests.get(ENDPOINTS["renewal"].format(profile_id=profile_id),
                         headers=headers, timeout=REQUEST_TIMEOUT)
        if r.status_code == 200:
            source = r.text
            status = parse_between(source, '"status":"', '"')
            if status:
                info["status"] = status.lower()
                info["is_active"] = (info["status"] == "active")

            if '"nextRenewalDate":"' in source:
                expiry = parse_between(source, '"nextRenewalDate":"', 'T')
                info["expiry"] = expiry
                if expiry:
                    try:
                        exp_date = datetime.strptime(expiry, "%Y-%m-%d")
                        info["days_left"] = max(0, (exp_date - datetime.now()).days)
                    except Exception:
                        pass
    except Exception:
        pass

    return info


def validate_cr_account(etp_rt: str, cookies: Dict[str, str]) -> Tuple[bool, Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Valida conta. Retorna (valid, email, country, plan, error)."""
    access_token, profile_id, error = get_access_token(etp_rt, cookies)
    if not access_token:
        return False, None, None, None, error or "Falha ao autenticar"

    account = get_account_info(access_token)
    if not account or not account.get("external_id"):
        return False, None, None, None, "Conta inválida ou inativa"

    sub_info = get_subscription_info(access_token, account["external_id"], profile_id or "")

    if BLOCK_FREE_ACCOUNTS and is_free_plan(sub_info["plan"]):
        return False, None, None, None, "Conta FREE (sem plano pago)"

    is_valid, reason = is_subscription_valid(
        sub_info["status"], sub_info["expiry"], sub_info["days_left"]
    )
    if not is_valid:
        return False, None, None, None, f"Conta {reason}"

    return True, account["email"], sub_info["country"], sub_info["plan"], None


# ============================================================
# ATIVAÇÃO TV
# ============================================================

def activate_tv_code(etp_rt: str, cookies: Dict[str, str], tv_code: str) -> Tuple[bool, str]:
    access_token, profile_id, error = get_access_token(etp_rt, cookies)
    if not access_token:
        return False, "auth_failed"

    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "Origin": BASE_URL,
        "Referer": f"{BASE_URL}/activate",
        "ETP-Anonymous-Id": generate_uuid(),
    }
    try:
        r = requests.post(ENDPOINTS["device"], headers=headers,
                          json={"user_code": tv_code}, cookies=cookies,
                          timeout=REQUEST_TIMEOUT)
        if r.status_code == 200:
            return True, "success"

        try:
            error_data = r.json()
            code = error_data.get('code', '') if isinstance(error_data, dict) else ''
            if "user_code_activation_failure" in code or "forbidden" in code:
                return False, "invalid_code"
            elif "not_found" in code:
                return False, "invalid_code"
            elif "expired" in code.lower():
                return False, "expired_code"
        except Exception:
            pass

        if r.status_code == 400:
            return False, "invalid_code"
        return False, "unknown_error"
    except Exception:
        return False, "exception"


# ============================================================
# ROTATOR
# ============================================================

class CookieRotator:
    def __init__(self):
        self.lock = Lock()
        self.cookies = []
        self.current_index = 0
        self.stats = {'valid': 0, 'used': 0}
        self.load_cookies()

    def load_cookies(self):
        try:
            if CRUNCHYROLL_JSON.exists():
                with open(CRUNCHYROLL_JSON, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.cookies = data.get('cookies', [])
                    self.current_index = data.get('current_index', 0)
                    self.stats['valid'] = len(self.cookies)
                    safe_print(f"📊 Crunchyroll: {len(self.cookies)} contas")
            else:
                self.cookies = []
                self.current_index = 0
                self.stats['valid'] = 0
                safe_print("📊 Nenhuma conta Crunchyroll carregada")
        except Exception as e:
            safe_print(f"Erro ao carregar Crunchyroll: {e}")
            self.cookies = []

    def save_cookies(self):
        try:
            data_to_save = []
            for c in self.cookies:
                c_copy = c.copy()
                c_copy.pop('content', None)
                data_to_save.append(c_copy)
            with open(CRUNCHYROLL_JSON, 'w', encoding='utf-8') as f:
                json.dump({
                    'cookies': data_to_save,
                    'current_index': self.current_index,
                    'last_update': datetime.now().isoformat()
                }, f, indent=2, ensure_ascii=False)
        except Exception as e:
            safe_print(f"Erro ao salvar Crunchyroll: {e}")

    def add_valid_cookie(self, cookie_file, etp_rt, email, country, plan):
        with self.lock:
            for existing in self.cookies:
                if existing.get('file') == str(cookie_file):
                    return
            self.cookies.append({
                'file': str(cookie_file),
                'name': cookie_file.name,
                'etp_rt': etp_rt[:20] + '...',
                'email': email,
                'country': country,
                'plan': plan,
                'first_seen': datetime.now().isoformat(),
                'times_used': 0,
                'last_used': None,
            })
            self.stats['valid'] = len(self.cookies)
            self.save_cookies()

    def get_next_cookie(self):
        with self.lock:
            if not self.cookies:
                return None

            valid_cookies = [c for c in self.cookies if Path(c['file']).exists()]
            if len(valid_cookies) != len(self.cookies):
                self.cookies = valid_cookies
                self.stats['valid'] = len(self.cookies)
                self.save_cookies()

            if not self.cookies:
                return None

            idx = self.current_index
            if idx >= len(self.cookies):
                idx = 0
                self.current_index = 0

            chosen = self.cookies[idx]
            self.current_index = (idx + 1) % len(self.cookies)
            chosen['times_used'] = chosen.get('times_used', 0) + 1
            chosen['last_used'] = datetime.now().isoformat()
            self.stats['used'] += 1
            self.save_cookies()
            return chosen

    def get_next_cookie_preview(self):
        if not self.cookies:
            return None
        idx = self.current_index
        if idx >= len(self.cookies):
            idx = 0
        return self.cookies[idx]

    def remove_cookie(self, cookie_name):
        with self.lock:
            self.cookies = [c for c in self.cookies if c['name'] != cookie_name]
            self.stats['valid'] = len(self.cookies)
            self.save_cookies()

    def get_stats(self):
        return {
            'total_valid': len(self.cookies),
            'used': self.stats['used'],
            'current_index': self.current_index,
        }


# ============================================================
# INSTÂNCIA
# ============================================================

try:
    cookie_rotator = CookieRotator()
    safe_print("✅ Crunchyroll CookieRotator inicializado!")
except Exception as e:
    safe_print(f"❌ Erro ao inicializar Crunchyroll CookieRotator: {e}")
    cookie_rotator = None


# ============================================================
# ARQUIVOS
# ============================================================

def get_cookie_files():
    if not COOKIE_DIR.exists():
        return []
    return [f for f in COOKIE_DIR.iterdir() if f.is_file() and f.suffix in ('.txt', '.json', '.lce')]


def read_cookie_file(file_path):
    try:
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()
            etp_rt = extract_etp_rt(content)
            if etp_rt:
                return etp_rt, content
            return None, "etp_rt não encontrado"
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
    safe_print("🔍 Scan Crunchyroll iniciado...")
    cookie_files = get_cookie_files()
    safe_print(f"📁 Encontrados {len(cookie_files)} arquivos")

    stats = {
        'valid': 0, 'invalid': 0, 'free_skipped': 0, 'no_etp': 0,
        'auth_failed': 0, 'inactive': 0, 'expired': 0, 'no_renewal': 0,
    }

    for cookie_file in cookie_files:
        if not cookie_rotator:
            break

        existing = next((c for c in cookie_rotator.cookies if c['name'] == cookie_file.name), None)
        if existing:
            continue

        etp_rt, error = read_cookie_file(cookie_file)
        if not etp_rt:
            safe_print(f"❌ {cookie_file.name}: {error}")
            stats['no_etp'] += 1
            remove_invalid_cookie(cookie_file, error)
            continue

        with open(cookie_file, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()
        cookies = parse_cookie_content(content)

        access_token, profile_id, err = get_access_token(etp_rt, cookies)
        if not access_token:
            safe_print(f"❌ Auth falhou: {cookie_file.name} ({err})")
            stats['auth_failed'] += 1
            remove_invalid_cookie(cookie_file, err or "auth_failed")
            continue

        account = get_account_info(access_token)
        if not account or not account.get("external_id"):
            safe_print(f"❌ Conta inválida: {cookie_file.name}")
            stats['invalid'] += 1
            remove_invalid_cookie(cookie_file, "Conta inválida")
            continue

        sub_info = get_subscription_info(access_token, account["external_id"], profile_id or "")
        plan = sub_info["plan"]
        status = sub_info["status"]
        days_left = sub_info["days_left"]
        expiry = sub_info["expiry"]

        if BLOCK_FREE_ACCOUNTS and is_free_plan(plan):
            safe_print(f"⚠️ FREE ignorada: {cookie_file.name} ({account['email']})")
            stats['free_skipped'] += 1
            remove_invalid_cookie(cookie_file, "Conta FREE")
            continue

        is_valid, reason = is_subscription_valid(status, expiry, days_left)
        if not is_valid:
            if "expirada" in reason:
                stats['expired'] += 1
            elif "renovação" in reason:
                stats['no_renewal'] += 1
            else:
                stats['inactive'] += 1
            safe_print(f"⚠️ {cookie_file.name}: {reason}")
            remove_invalid_cookie(cookie_file, reason)
            continue

        cookie_rotator.add_valid_cookie(
            cookie_file, etp_rt, account["email"], sub_info["country"], plan
        )
        stats['valid'] += 1
        safe_print(f"✅ {cookie_file.name} - {account['email']} | {sub_info['country']} | {plan} | {days_left}d")

    if cookie_rotator:
        s = cookie_rotator.get_stats()
        safe_print(f"📊 Scan CR finalizado: {s['total_valid']} contas válidas")


# ============================================================
# ⭐ FUNÇÃO PÚBLICA DE ATIVAÇÃO
# ============================================================

def activate_crunchyroll(tv_code: str) -> Dict:
    """
    Ativa código na próxima conta Crunchyroll da fila.

    Retorna:
        Sucesso:
          {
            "success": True,
            "email": "...",
            "country": "Brazil 🇧🇷",
            "plan": "MEGA FAN",
            "cookie_name": "..."
          }
        Falha:
          {"success": False, "error": "invalid_code" | "sem_contas" | ...}
    """
    try:
        if not cookie_rotator:
            return {"success": False, "error": "sistema_offline"}

        if not tv_code or not str(tv_code).strip():
            return {"success": False, "error": "invalid_code"}

        attempted = []
        last_error = "sem_contas"

        for tentativa in range(1, MAX_ATTEMPTS_PER_ACTIVATION + 1):
            selected = cookie_rotator.get_next_cookie()
            if not selected:
                return {
                    "success": False,
                    "error": "sem_contas",
                    "message": "Nenhuma conta disponível",
                }

            cookie_name = selected['name']
            attempted.append(cookie_name)

            cookie_file = Path(selected['file'])
            if not cookie_file.exists():
                cookie_rotator.remove_cookie(cookie_name)
                last_error = "cookie_invalido"
                continue

            etp_rt, content = read_cookie_file(cookie_file)
            if not etp_rt:
                cookie_rotator.remove_cookie(cookie_name)
                last_error = "etp_rt_ausente"
                continue

            cookies = parse_cookie_content(content)

            # Autentica
            access_token, profile_id, err = get_access_token(etp_rt, cookies)
            if not access_token:
                cookie_rotator.remove_cookie(cookie_name)
                last_error = "auth_failed"
                continue

            # Info da conta
            account = get_account_info(access_token)
            if not account or not account.get("external_id"):
                cookie_rotator.remove_cookie(cookie_name)
                last_error = "conta_invalida"
                continue

            # Info da assinatura
            sub_info = get_subscription_info(access_token, account["external_id"], profile_id or "")
            plan = sub_info["plan"]
            email = account["email"]
            country = sub_info["country"]
            status = sub_info["status"]
            days_left = sub_info["days_left"]
            expiry = sub_info["expiry"]

            if BLOCK_FREE_ACCOUNTS and is_free_plan(plan):
                cookie_rotator.remove_cookie(cookie_name)
                last_error = "conta_free"
                continue

            is_valid, reason = is_subscription_valid(status, expiry, days_left)
            if not is_valid:
                cookie_rotator.remove_cookie(cookie_name)
                last_error = f"conta_{reason}"
                continue

            # Ativa
            success, status_code = activate_tv_code(etp_rt, cookies, tv_code)

            if success:
                return {
                    "success": True,
                    "email": email,
                    "country": country,
                    "plan": plan,
                    "cookie_name": cookie_name,
                    "attempts": tentativa,
                }

            # Erro na ativação
            if status_code in ("invalid_code", "expired_code"):
                return {"success": False, "error": status_code}

            last_error = status_code

        return {
            "success": False,
            "error": last_error,
            "attempts": len(attempted),
            "tried": attempted,
        }

    except Exception as e:
        safe_print(f"❌ Erro activate_crunchyroll: {e}")
        return {"success": False, "error": f"excecao: {str(e)[:80]}"}


# ============================================================
# BACKGROUND CHECKER
# ============================================================

def start_background_checker():
    def _checker():
        time.sleep(3)
        try:
            safe_print("🔄 Verificação Crunchyroll em background...")
            scan_and_update_valid_cookies()
        except Exception as e:
            safe_print(f"❌ Erro no scan CR: {e}")

    threading.Thread(target=_checker, daemon=True).start()


start_background_checker()