# handlers/clarotv/cookie_engine.py

import os
import re
import json
import base64
import urllib.parse
import uuid
import shutil
import time
import threading
import requests
from pathlib import Path
from datetime import datetime
from threading import Lock
from typing import Dict, Optional, Tuple, List

from database.user_manager import user_manager as um
from database.history_manager import history_manager

# ============ CONSTANTES ============
COOKIE_DIR = Path("cookiestv")
DATA_DIR = Path("data")
CLAROTV_JSON_BASICO = DATA_DIR / "clarotv_basico.json"
CLAROTV_JSON_PREMIERE = DATA_DIR / "clarotv_premiere.json"
INVALID_DIR = Path("cookies_invalidos")
REMOVED_DIR = Path("cookies_removidas")

REQUEST_TIMEOUT = 30

# Preços (configuráveis)
PRICE_BASICO = 1.00
PRICE_PREMIERE = 2.00

# Endpoints
BASE_URL = "https://www.clarotvmais.com.br"
CONTRACTS_URL = f"{BASE_URL}/avsclient/user/contracts"
PACKAGES_URL = f"{BASE_URL}/avsclient/1.1/products/user/packages"
OTTS_URL = f"{BASE_URL}/avsclient/1.2/products/user/otts"
AUTH_TOKEN_URL = f"{BASE_URL}/avsclient/auth/token"

CHANNELS = ["PCTV", "ANDROIDMOBILEH"]

HEADERS_BASE = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
    "Accept": "*/*",
    "Accept-Language": "pt-BR",
    "Content-Type": "application/json",
    "Origin": BASE_URL,
    "Referer": f"{BASE_URL}/usuario/minha-conta/pacotes-adicionais/assinaturas",
}

# Cria diretórios
for d in [COOKIE_DIR, DATA_DIR, INVALID_DIR, REMOVED_DIR]:
    d.mkdir(parents=True, exist_ok=True)


def safe_print(text):
    try:
        print(text)
    except UnicodeEncodeError:
        print("[Caractere não suportado]")


# ============================================================
# PARSERS DE COOKIE
# ============================================================

def parse_cookie_value(cookie: str, key: str) -> Optional[str]:
    """Extrai um valor específico do cookie."""
    for part in cookie.split(";"):
        part = part.strip()
        if part.startswith(f"{key}="):
            return part[len(key) + 1:]
    return None


def get_xsrf_token(cookie: str) -> Optional[str]:
    """Extrai xsrfToken do avs_cookie (JWT)."""
    for part in cookie.split(";"):
        part = part.strip()
        if part.startswith("avs_cookie="):
            try:
                jwt = part[len("avs_cookie="):]
                payload_b64 = jwt.split(".")[1]
                payload_b64 += "=" * ((4 - len(payload_b64) % 4) % 4)
                payload = json.loads(base64.urlsafe_b64decode(payload_b64))
                return payload.get("xsrfToken")
            except Exception:
                return None
    return None


def get_user_token(cookie: str) -> Optional[str]:
    """Extrai userToken do cookie."""
    val = parse_cookie_value(cookie, "userToken")
    if val:
        return urllib.parse.unquote(val)
    return None


def parse_login_info(cookie: str) -> Dict:
    """Extrai LoginInfo (JSON) do cookie."""
    val = parse_cookie_value(cookie, "LoginInfo")
    if val:
        try:
            return json.loads(urllib.parse.unquote(val))
        except Exception:
            return {}
    return {}


def parse_avs_user_info(cookie: str) -> Dict:
    """Extrai nome e email do avs_user_info."""
    val = parse_cookie_value(cookie, "avs_user_info")
    if val:
        try:
            decoded = urllib.parse.unquote(val)
            partes = decoded.split("||")
            return {
                "nome": partes[0] if len(partes) > 0 else "?",
                "email": partes[1] if len(partes) > 1 else "?",
            }
        except Exception:
            return {}
    return {}


def build_headers(cookie: str, contract_id: str = None) -> Dict:
    """Monta headers com cookies de auth."""
    headers = dict(HEADERS_BASE)
    headers["Cookie"] = cookie
    xsrf = get_xsrf_token(cookie)
    if xsrf:
        headers["x-xsrf-token"] = xsrf
    utoken = get_user_token(cookie)
    if utoken:
        headers["userToken"] = utoken
    headers["x-channel-policy"] = "userHeaderParameter"
    if contract_id:
        headers["x-querystring"] = f"contractId={contract_id}&channel=PCTV"
    else:
        headers["x-querystring"] = "channel=PCTV"
    return headers


# ============================================================
# API CLARO TV+
# ============================================================

def listar_contratos(cookie: str) -> List[Dict]:
    """Lista contratos da conta."""
    headers = build_headers(cookie)
    try:
        r = requests.get(CONTRACTS_URL, params={"channel": "PCTV"},
                         headers=headers, timeout=REQUEST_TIMEOUT)
        if r.status_code != 200:
            return []
        return r.json().get("response", {}).get("contractList", [])
    except Exception:
        return []


def listar_otts(cookie: str, contract_id: str) -> List[Dict]:
    """Lista OTTs (streamings) do contrato."""
    headers = build_headers(cookie, contract_id)
    for channel in CHANNELS:
        headers["x-querystring"] = f"contractId={contract_id}&channel={channel}"
        try:
            r = requests.get(OTTS_URL,
                             params={"contractId": contract_id, "channel": channel},
                             headers=headers, timeout=REQUEST_TIMEOUT)
            if r.status_code != 200:
                continue
            produtos = (r.json().get("response") or {}).get("products", [])
            if produtos:
                return produtos
        except Exception:
            continue
    return []


def listar_pacotes(cookie: str, contract_id: str) -> List[Dict]:
    """Lista pacotes VAS (commercialPackages)."""
    headers = build_headers(cookie, contract_id)
    for channel in CHANNELS:
        headers["x-querystring"] = f"contractId={contract_id}&channel={channel}"
        try:
            r = requests.get(PACKAGES_URL,
                             params={"contractId": contract_id, "channel": channel},
                             headers=headers, timeout=REQUEST_TIMEOUT)
            if r.status_code != 200:
                continue
            response = r.json().get("response") or {}
            pacotes = response.get("commercialPackages") or []
            if pacotes:
                return pacotes
        except Exception:
            continue
    return []


def ativar_token(cookie: str, token_6dig: str, channel: str = "PCTV") -> Tuple[bool, Dict]:
    """Envia PUT /auth/token com o código de 6 dígitos."""
    headers = build_headers(cookie)
    headers["x-channel-policy"] = "userHeaderParameter"
    headers["x-querystring"] = f"channel={channel}"

    url = f"{AUTH_TOKEN_URL}?channel={channel}"
    body = {"token": token_6dig}

    try:
        r = requests.put(url, headers=headers, json=body, timeout=REQUEST_TIMEOUT)
        try:
            data = r.json()
        except Exception:
            data = {"raw": r.text[:300]}

        if r.status_code == 200 and data.get("status") == "OK":
            return True, data
        return False, data
    except requests.exceptions.Timeout:
        return False, {"error": "Timeout"}
    except Exception as e:
        return False, {"error": str(e)}


# ============================================================
# CLASSIFICAÇÃO DE CONTA
# ============================================================

def tem_now_na_tv(contratos: List[Dict]) -> bool:
    """
    Verifica se a conta tem NOW na TV.
    Regra CORRETA:
      - "com now na tv" → TEM
      - "sem now na tv" → NÃO TEM
    """
    if not contratos:
        return False

    for c in contratos:
        desc = str(c.get("description", "")).lower()

        # Ignora contratos "Sem Now na TV"
        if "sem now" in desc:
            continue

        # Aceita apenas contratos "Com Now na TV"
        if "com now na tv" in desc:
            return True

    return False


def classificar_conta(contratos: List[Dict],
                      pacotes_vas: List[Dict],
                      otts: List[Dict] = None) -> Optional[str]:
    """
    Classifica a conta:
      - 'premiere': tem NOW + tem Premiere (OTT ou VAS)
      - 'basico':   tem NOW mas sem Premiere
      - None:       sem NOW (inválida)
    """

    # 1) Precisa ter NOW
    if not tem_now_na_tv(contratos):
        return None

    # 2) Procura Premiere nos OTTs (prioridade)
    if otts:
        for o in otts:
            canon = str(o.get("canonicalName", "")).lower()
            nome = str(o.get("name", "")).lower()
            if "premiere" in canon or "premiere" in nome:
                return "premiere"

    # 3) Fallback: procura Premiere nos VAS
    if pacotes_vas:
        for p in pacotes_vas:
            nome = (str(p.get("name", "")) + " " + str(p.get("description", ""))).lower()
            if "premiere" in nome:
                return "premiere"

    # 4) Sem Premiere → Básico
    return "basico"


# ============================================================
# ROTATOR
# ============================================================

class ClaroRotator:
    """
    Rotator com 2 filas:
    - 'basico': contas NOW na TV sem Premiere
    - 'premiere': contas NOW na TV com Premiere
    """
    def __init__(self):
        self.lock = Lock()

        self.cookies_basico = []
        self.cookies_premiere = []

        self.current_index_basico = 0
        self.current_index_premiere = 0

        self.stats = {
            'basico': {'valid': 0, 'used': 0},
            'premiere': {'valid': 0, 'used': 0},
        }

        self.load_cookies()

    def load_cookies(self):
        """Carrega os 2 arquivos JSON."""
        # Fila Básico
        try:
            if CLAROTV_JSON_BASICO.exists():
                with open(CLAROTV_JSON_BASICO, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.cookies_basico = data.get('cookies', [])
                    self.current_index_basico = data.get('current_index', 0)
                    self.stats['basico']['valid'] = len(self.cookies_basico)
                    safe_print(f"📊 Carregados {len(self.cookies_basico)} cookies Claro (Básico)")
            else:
                self.cookies_basico = []
                safe_print("📊 Nenhum cookie Claro (Básico) carregado")
        except Exception as e:
            safe_print(f"Erro ao carregar cookies Básico: {e}")
            self.cookies_basico = []

        # Fila Premiere
        try:
            if CLAROTV_JSON_PREMIERE.exists():
                with open(CLAROTV_JSON_PREMIERE, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.cookies_premiere = data.get('cookies', [])
                    self.current_index_premiere = data.get('current_index', 0)
                    self.stats['premiere']['valid'] = len(self.cookies_premiere)
                    safe_print(f"📊 Carregados {len(self.cookies_premiere)} cookies Claro (Premiere)")
            else:
                self.cookies_premiere = []
                safe_print("📊 Nenhum cookie Claro (Premiere) carregado")
        except Exception as e:
            safe_print(f"Erro ao carregar cookies Premiere: {e}")
            self.cookies_premiere = []

    def save_basico(self):
        try:
            data_to_save = []
            for c in self.cookies_basico:
                c_copy = c.copy()
                c_copy.pop('content', None)
                data_to_save.append(c_copy)

            with open(CLAROTV_JSON_BASICO, 'w', encoding='utf-8') as f:
                json.dump({
                    'cookies': data_to_save,
                    'current_index': self.current_index_basico,
                    'last_update': datetime.now().isoformat()
                }, f, indent=2, ensure_ascii=False)
        except Exception as e:
            safe_print(f"Erro ao salvar Básico: {e}")

    def save_premiere(self):
        try:
            data_to_save = []
            for c in self.cookies_premiere:
                c_copy = c.copy()
                c_copy.pop('content', None)
                data_to_save.append(c_copy)

            with open(CLAROTV_JSON_PREMIERE, 'w', encoding='utf-8') as f:
                json.dump({
                    'cookies': data_to_save,
                    'current_index': self.current_index_premiere,
                    'last_update': datetime.now().isoformat()
                }, f, indent=2, ensure_ascii=False)
        except Exception as e:
            safe_print(f"Erro ao salvar Premiere: {e}")

    def add_valid_cookie(self, cookie_file: Path, cookie_content: str,
                         account_info: Dict, tipo: str):
        """Adiciona cookie na fila correta."""
        with self.lock:
            # Verifica duplicata
            for existing in self.cookies_basico + self.cookies_premiere:
                if existing.get('name') == cookie_file.name:
                    return

            cookie_data = {
                'file': str(cookie_file),
                'name': cookie_file.name,
                'email': account_info.get('email', '?'),
                'nome': account_info.get('nome', '?'),
                'country': account_info.get('country', 'BR'),
                'service_id': account_info.get('service_id', '?'),
                'is_tv_vas': account_info.get('is_tv_vas', False),
                'first_seen': datetime.now().isoformat(),
                'times_used': 0,
                'last_used': None,
            }

            if tipo == 'premiere':
                self.cookies_premiere.append(cookie_data)
                self.stats['premiere']['valid'] = len(self.cookies_premiere)
                self.save_premiere()
            else:
                self.cookies_basico.append(cookie_data)
                self.stats['basico']['valid'] = len(self.cookies_basico)
                self.save_basico()

    def _get_next(self, cookies_list, current_index, save_func):
        """Helper: pega próximo da fila com round-robin."""
        if not cookies_list:
            return None, current_index

        # Remove cookies que não existem mais
        valid_cookies = [c for c in cookies_list if Path(c['file']).exists()]

        if len(valid_cookies) != len(cookies_list):
            cookies_list[:] = valid_cookies
            save_func()

        if not cookies_list:
            return None, 0

        idx = current_index
        if idx >= len(cookies_list):
            idx = 0

        chosen = cookies_list[idx]
        current_index = (idx + 1) % len(cookies_list)

        chosen['times_used'] = chosen.get('times_used', 0) + 1
        chosen['last_used'] = datetime.now().isoformat()

        return chosen, current_index

    def get_next_cookie(self, tipo: str = 'basico'):
        """Busca próxima conta. tipo='basico' ou 'premiere'."""
        with self.lock:
            if tipo == 'premiere':
                chosen, self.current_index_premiere = self._get_next(
                    self.cookies_premiere, self.current_index_premiere, self.save_premiere
                )
                if chosen:
                    self.cookies_premiere = [c for c in self.cookies_premiere if Path(c['file']).exists()]
                    self.stats['premiere']['valid'] = len(self.cookies_premiere)
                    self.stats['premiere']['used'] += 1
                    self.save_premiere()
                return chosen
            else:
                chosen, self.current_index_basico = self._get_next(
                    self.cookies_basico, self.current_index_basico, self.save_basico
                )
                if chosen:
                    self.cookies_basico = [c for c in self.cookies_basico if Path(c['file']).exists()]
                    self.stats['basico']['valid'] = len(self.cookies_basico)
                    self.stats['basico']['used'] += 1
                    self.save_basico()
                return chosen

    def get_next_cookie_preview(self, tipo: str = 'basico') -> Optional[Dict]:
        """Mostra próxima conta sem consumir."""
        if tipo == 'premiere':
            cookies = self.cookies_premiere
            idx = self.current_index_premiere
        else:
            cookies = self.cookies_basico
            idx = self.current_index_basico

        if not cookies:
            return None

        if idx >= len(cookies):
            idx = 0

        return cookies[idx]

    def remove_cookie(self, cookie_name: str):
        """Remove de ambas as filas."""
        with self.lock:
            # Básico
            removed_basico = False
            before = len(self.cookies_basico)
            self.cookies_basico = [c for c in self.cookies_basico if c['name'] != cookie_name]
            if len(self.cookies_basico) != before:
                self.stats['basico']['valid'] = len(self.cookies_basico)
                removed_basico = True
            if removed_basico:
                self.save_basico()

            # Premiere
            removed_premiere = False
            before = len(self.cookies_premiere)
            self.cookies_premiere = [c for c in self.cookies_premiere if c['name'] != cookie_name]
            if len(self.cookies_premiere) != before:
                self.stats['premiere']['valid'] = len(self.cookies_premiere)
                removed_premiere = True
            if removed_premiere:
                self.save_premiere()

    def get_stats(self) -> Dict:
        return {
            'total_valid': self.stats['basico']['valid'] + self.stats['premiere']['valid'],
            'basico': {
                'valid': self.stats['basico']['valid'],
                'used': self.stats['basico']['used'],
                'current_index': self.current_index_basico,
                'next_cookie': self.get_next_cookie_preview('basico'),
            },
            'premiere': {
                'valid': self.stats['premiere']['valid'],
                'used': self.stats['premiere']['used'],
                'current_index': self.current_index_premiere,
                'next_cookie': self.get_next_cookie_preview('premiere'),
            },
        }


# ============================================================
# INSTÂNCIA
# ============================================================

try:
    cookie_rotator = ClaroRotator()
    safe_print("✅ Claro CookieRotator inicializado com sucesso!")
except Exception as e:
    safe_print(f"❌ Erro ao inicializar Claro CookieRotator: {e}")
    cookie_rotator = None


# ============================================================
# ARQUIVOS
# ============================================================

def get_cookie_files() -> List[Path]:
    """Lista arquivos .txt da pasta cookiestv."""
    if not COOKIE_DIR.exists():
        return []
    return [f for f in COOKIE_DIR.iterdir() if f.is_file() and f.suffix == '.txt']


def read_cookie_file(file_path: Path) -> Tuple[Optional[str], Optional[str]]:
    """Lê o cookie. Retorna (conteúdo, erro)."""
    try:
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read().strip()
            if not content:
                return None, "Arquivo vazio"
            return content, None
    except Exception as e:
        return None, str(e)


def remove_invalid_cookie(cookie_file: Path, reason: str):
    """Move pra pasta de removidos."""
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
# VALIDAÇÃO DE COOKIE
# ============================================================

def validar_cookie(cookie_content: str) -> Tuple[bool, str, Optional[Dict]]:
    """
    Valida o cookie.
    Retorna (válido, mensagem, account_info).
    """
    login_info = parse_login_info(cookie_content)
    user_info = parse_avs_user_info(cookie_content)

    if not login_info:
        return False, "LoginInfo não encontrado", None

    sid = str(login_info.get("defaultServiceID", ""))
    if not sid:
        return False, "ServiceID não encontrado", None

    # Busca contratos
    contratos = listar_contratos(cookie_content)
    if not contratos:
        return False, "Nenhum contrato encontrado", None

    # Junta VAS + OTTs de TODOS os contratos
    todos_vas = []
    todos_otts = []
    for c in contratos:
        cid = c.get("id")
        if not cid:
            continue
        todos_vas.extend(listar_pacotes(cookie_content, cid))
        todos_otts.extend(listar_otts(cookie_content, cid))

    # Verifica NOW na TV
    if not tem_now_na_tv(contratos):
        return False, "SEM NOW NA TV", None

    # Classifica (Básico vs Premiere)
    tipo = classificar_conta(contratos, todos_vas, todos_otts)
    if not tipo:
        return False, "Não classificável", None

    account_info = {
        'nome': user_info.get('nome', '?'),
        'email': user_info.get('email', '?'),
        'service_id': sid,
        'is_tv_vas': login_info.get('isTvVas', False),
        'country': 'BR',
        'tipo': tipo,
        'contratos': contratos,
        'vas': todos_vas,
        'otts': todos_otts,
    }

    return True, "OK", account_info


# ============================================================
# SCAN
# ============================================================

def scan_and_update_valid_cookies():
    """Escaneia a pasta cookiestv e atualiza o sistema."""
    safe_print("🔍 Scan Claro TV+ iniciado...")
    cookie_files = get_cookie_files()
    safe_print(f"📁 Encontrados {len(cookie_files)} arquivos")

    stats = {'basico': 0, 'premiere': 0, 'invalid': 0, 'sem_now': 0}

    for cookie_file in cookie_files:
        if not cookie_rotator:
            break

        # Verifica se já existe
        existing = next(
            (c for c in cookie_rotator.cookies_basico + cookie_rotator.cookies_premiere
             if c['name'] == cookie_file.name),
            None
        )
        if existing:
            continue

        cookie_content, error = read_cookie_file(cookie_file)
        if error:
            safe_print(f"❌ Erro: {cookie_file.name} - {error}")
            remove_invalid_cookie(cookie_file, error)
            stats['invalid'] += 1
            continue

        valido, msg, account_info = validar_cookie(cookie_content)

        if not valido:
            if msg == "SEM NOW NA TV":
                safe_print(f"🚫 Sem NOW: {cookie_file.name}")
                stats['sem_now'] += 1
            else:
                safe_print(f"❌ Inválido: {cookie_file.name} - {msg}")
                stats['invalid'] += 1
            remove_invalid_cookie(cookie_file, msg)
            continue

        tipo = account_info['tipo']
        cookie_rotator.add_valid_cookie(cookie_file, cookie_content, account_info, tipo)

        if tipo == 'premiere':
            stats['premiere'] += 1
            safe_print(f"✅ Premiere: {cookie_file.name} - {account_info['email']}")
        else:
            stats['basico'] += 1
            safe_print(f"✅ Básico: {cookie_file.name} - {account_info['email']}")

    if cookie_rotator:
        rotator_stats = cookie_rotator.get_stats()
        safe_print(f"📊 Scan finalizado:")
        safe_print(f"   📺 Básico: {rotator_stats['basico']['valid']} contas")
        safe_print(f"   ⚽️ Premiere: {rotator_stats['premiere']['valid']} contas")
        safe_print(f"   ✅ Total: {rotator_stats['total_valid']}")
        safe_print(f"   ❌ Inválidos: {stats['invalid']}")
        safe_print(f"   🚫 Sem NOW: {stats['sem_now']}")


# ============================================================
# ATIVAÇÃO PRINCIPAL
# ============================================================

def activate_claro_code(codigo_6dig: str, user_id: int, tipo: str = 'basico') -> Dict:
    """
    Ativa o código na conta escolhida.
    tipo='basico' → R$ {PRICE_BASICO}
    tipo='premiere' → R$ {PRICE_PREMIERE}
    """
    try:
        # 1. Verifica saldo
        user = um.get_user(user_id)
        if not user:
            return {"error": "Usuário não encontrado"}

        preco = PRICE_PREMIERE if tipo == 'premiere' else PRICE_BASICO
        balance = user.get('balance', 0)

        if balance < preco:
            return {"error": "insufficient", "balance": balance, "price": preco}

        # 2. Pega próxima conta
        if not cookie_rotator:
            return {"error": "Sistema não inicializado"}

        selected = cookie_rotator.get_next_cookie(tipo=tipo)
        if not selected:
            return {"error": f"Nenhuma conta {tipo} disponível"}

        cookie_file = Path(selected['file'])
        if not cookie_file.exists():
            cookie_rotator.remove_cookie(selected['name'])
            return {"error": "Arquivo não encontrado"}

        # 3. Lê cookie
        cookie_content, error = read_cookie_file(cookie_file)
        if error:
            cookie_rotator.remove_cookie(selected['name'])
            return {"error": error}

        # 4. Revalida antes de usar
        valido, msg, account_info = validar_cookie(cookie_content)
        if not valido:
            cookie_rotator.remove_cookie(selected['name'])
            return {"error": f"Conta inválida: {msg}"}

        # 5. Ativa
        success, data = ativar_token(cookie_content, codigo_6dig, "PCTV")

        if success:
            # 6. Debita saldo
            if um.remove_balance(user_id, preco):
                um.save_users()
            else:
                return {"error": "Falha ao debitar saldo"}

            # 7. Histórico
            try:
                history_manager.add_claro_activation(
                    user_id,
                    account_info.get('email', '?'),
                    account_info.get('country', 'BR'),
                    codigo_6dig,
                    tipo,
                    datetime.now().isoformat()
                )
            except Exception:
                pass

            # 8. Retorna sucesso
            return {
                "success": True,
                "email": account_info.get('email', '?'),
                "nome": account_info.get('nome', '?'),
                "country": account_info.get('country', 'BR'),
                "service_id": account_info.get('service_id', '?'),
                "tipo": tipo,
                "cookie_name": selected['name'],
                "amount": preco,
                "balance": um.get_user(user_id).get('balance', 0),
                "request_id": data.get('requestId', '?'),
                "message": data.get('message', '?'),
            }
        else:
            return {"error": data.get('status', 'Erro desconhecido'), "details": data}

    except Exception as e:
        return {"error": f"Erro: {str(e)}"}


# ============================================================
# BACKGROUND SCAN
# ============================================================

def start_background_checker():
    """Inicia scan em segundo plano."""
    def background_checker():
        time.sleep(3)
        try:
            safe_print("🔄 Iniciando scan Claro TV+ em segundo plano...")
            scan_and_update_valid_cookies()
        except Exception as e:
            safe_print(f"❌ Erro no scan: {e}")

    thread = threading.Thread(target=background_checker, daemon=True)
    thread.start()


start_background_checker()