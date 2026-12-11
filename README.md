# 🤖 RevendaBot v1.0.0

Sistema completo de revenda de ativações (HBO Max, Netflix, Crunchyroll, Prime Video, Claro TV+) com:
- **Bot no Telegram** para gestão (dev + revendas)
- **Site (cPanel)** para clientes finais
- **API HTTP** integrada
- **Pagamento PIX** via MisticPay (multi-revenda)
- **Rotação automática** de contas
- **Reativação** com janela configurável

---

## 📋 Índice

1. [Visão Geral](#-visão-geral)
2. [Arquitetura](#-arquitetura)
3. [Requisitos](#-requisitos)
4. [Instalação](#-instalação)
5. [Configuração](#-configuração)
6. [Como Usar](#-como-usar)
7. [Estrutura de Dados](#-estrutura-de-dados)
8. [API HTTP](#-api-http)
9. [Deploy](#-deploy)
10. [Troubleshooting](#-troubleshooting)

---

## 🎯 Visão Geral

### Para o DEV (você)
- Cria/gerencia revendas pelo Telegram
- Define **custo base** (o que a revenda paga)
- Vê estatísticas globais de faturamento e margem
- Recebe uploads de cookies e distribui para as rotações

### Para a REVENDA
- Acessa painel pelo Telegram
- Define **preços de venda** (o que o cliente paga)
- Vê suas vendas, reativações, faturamento
- Consulta status de contas em tempo real
- Reativa contas caiadas (janela configurável)

### Para o CLIENTE FINAL
- Acessa site pelo link da revenda (`/joao`)
- Cria conta própria (usuário + senha)
- Compra, paga PIX, digita código
- Sistema ativa automaticamente

---

## 🏗 Arquitetura

```
┌──────────────────────────────────────────────────────────────┐
│                    DEV (você) no Telegram                    │
│  /nova_revenda, /stats, /broadcast, upload de cookies        │
└──────────────────────────────┬───────────────────────────────┘
                               │
                               ▼
┌──────────────────────────────────────────────────────────────┐
│                 BOT PYTHON (BedHosting/VPS)                  │
│                                                              │
│  ┌────────────┐  ┌─────────────┐  ┌──────────────┐           │
│  │  Telegram  │  │  API HTTP   │  │  Engines     │           │
│  │  (main.py) │  │  (server.py)│  │  (HBO, NF...)│           │
│  └────────────┘  └─────────────┘  └──────────────┘           │
│         │               │                │                   │
│         └───────┬───────┴────────┬───────┘                   │
│                 ▼                ▼                           │
│         ┌─────────────┐  ┌──────────────┐                    │
│         │  SQLite     │  │  Cookie JSONs│                    │
│         └─────────────┘  └──────────────┘                    │
└───────────┬──────────────────────────┬───────────────────────┘
            │                          │
            │ HTTP                     │ HTTPS
            ▼                          ▼
┌─────────────────────┐    ┌──────────────────────┐
│  MisticPay (por     │    │  cPanel (site)       │
│  revenda)           │    │  proxy.php           │
└─────────────────────┘    └──────────┬───────────┘
                                      │ HTTPS
                                      ▼
                            ┌──────────────────────┐
                            │   Cliente no Chrome  │
                            └──────────────────────┘
```

---

## 📦 Requisitos

- **Python 3.10+** (recomendado 3.11/3.12)
- **SQLite** (já vem com Python)
- **openssl** (só para testes SSL)
- **Conta MisticPay** (uma por revenda)
- **Bot do Telegram** (criado com @BotFather)
- **cPanel** (para hospedar o site — opcional)

---

## 🚀 Instalação

### 1. Clonar/copiar o projeto

```bash
git clone https://github.com/seu-usuario/revendabot.git
cd revendabot
```

### 2. Criar ambiente virtual

```bash
python3 -m venv venv
source venv/bin/activate       # Linux/macOS
# ou
venv\Scripts\activate           # Windows
```

### 3. Instalar dependências

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

### 4. Configurar

Edite `config.py`:

```python
BOT_TOKEN = "7123456789:AAH..."    # @BotFather
DEV_ID = 123456789                  # @userinfobot
```

Ou crie um `.env`:

```env
BOT_TOKEN=7123456789:AAH...
DEV_ID=123456789
```

### 5. Rodar

```bash
python main.py
```

**Saída esperada:**
```
================================================================
  🤖 RevendaBot v1.0.0
================================================================
  Dev ID   : 123456789
  Início   : 09/10/2026 19:30:00
================================================================

🌐 Iniciando API HTTP...
✅ API rodando! Aguardando requisições...

🤖 Construindo bot do Telegram...
✅ Bot pronto! Aguardando mensagens...
```

---

## ⚙️ Configuração

### `config.py`

| Variável | Descrição | Padrão |
|----------|-----------|--------|
| `BOT_TOKEN` | Token do @BotFather | — |
| `DEV_ID` | Seu ID no Telegram | — |
| `API_HOST` | Host da API HTTP | `0.0.0.0` |
| `API_PORT` | Porta da API | `12237` |
| `MAX_TENTATIVAS_ATIVACAO` | Tentativas por ativação | `30` |
| `JANELA_REATIVACAO_DIAS_PADRAO` | Dias pra reativar | `10` |
| `MAX_REATIVACOES_POR_COMPRA` | Máx reativações | `3` |

### Produtos disponíveis

| Produto | Variação | Custo padrão | Venda padrão |
|---------|----------|--------------|--------------|
| `hbo_global` | HBO não-BR | R$ 1,00 | R$ 5,00 |
| `hbo_br` | HBO BR | R$ 1,00 | R$ 5,00 |
| `crunchyroll` | — | R$ 1,00 | R$ 5,00 |
| `netflix_basic` | 1 tela | R$ 0,25 | R$ 2,00 |
| `netflix_standard` | 2 telas | R$ 0,50 | R$ 3,00 |
| `netflix_premium` | 4 telas | R$ 1,00 | R$ 5,00 |
| `netflix_premium_br` | 4 telas PT | R$ 2,00 | R$ 8,00 |
| `netflix_premium_en` | 4 telas EN | R$ 1,00 | R$ 5,00 |
| `netflix_premium_es` | 4 telas ES | R$ 1,00 | R$ 5,00 |
| `primevideo_global` | Prime não-BR | R$ 1,00 | R$ 5,00 |
| `primevideo_br` | Prime BR | R$ 1,00 | R$ 5,00 |
| `clarotv_basico` | Claro Básico | R$ 1,00 | R$ 5,00 |
| `clarotv_premiere` | Claro Premiere | R$ 2,00 | R$ 8,00 |

---

## 📱 Como Usar

### 🧑‍💼 DEV (você)

#### 1. Criar uma revenda

No Telegram, com o bot:
```
/nova_revenda
```

O bot pergunta **6 etapas**:
1. Slug (ex: `joao`)
2. Nome (ex: `João Silva`)
3. Telegram ID do dono (pega no @userinfobot)
4. Client ID da MisticPay do dono
5. Client Secret da MisticPay
6. Janela de reativação (dias, padrão `10`)

Ao final, a revenda recebe mensagem no Telegram.

#### 2. Gerenciar revendas

```
/dev                    → Painel do dev
/listar_revendas        → Lista todas
/stats                  → Estatísticas globais
/broadcast              → Envia mensagem a todas
/upload                 → Instruções de upload

/rev_set_janela joao 15       → Altera janela de reativação
/rev_set_max_reativ joao 5    → Altera máx reativações
/rev_set_mistic joao CI CS    → Atualiza credenciais MisticPay
/rev_set_preco joao hbo_global 1.00 5.00  → Altera preço
```

#### 3. Upload de cookies

**Basta enviar** o arquivo (`.txt`, `.json`, `.lce`, `.zip`) direto no chat do bot.

O sistema:
- Detecta o serviço automaticamente
- Salva na pasta correta
- Valida em background
- Adiciona à rotação

Você não recebe resposta no chat (só log no terminal).

---

### 🏪 REVENDA

#### 1. Painel

```
/painel       → Menu principal
/vendas       → Últimas 10 vendas
/precos       → Ver preços
/link         → Link do site
/suporte      → Falar com o DEV
```

#### 2. Consultar uma venda

```
/venda abc123         → Detalhes
/consultar abc123     → Status da conta
/reativar abc123      → Reativação
```

#### 3. Editar preços

No painel `/painel`:
- **✏️ Editar preço** → escolhe produto → digita valor
- **📊 Ajuste em massa** → escolhe serviço → digita `+10%` ou `-5%`

#### 4. Reativação

Ao reativar, escolhe:
- **📤 Reenviar código** → mesma conta, mesmo código (cliente saiu sem querer)
- **🆕 Nova conta** → pede novo código, busca conta nova (conta caiu)

O sistema checa automaticamente:
- Janela de reativação (ex: 10 dias)
- Limite de reativações (ex: 3x)

---

### 👤 CLIENTE FINAL

#### 1. Acessar o site

```
https://seudominio.com/joao
```

(onde `joao` é o slug da revenda)

#### 2. Cadastrar/Login

Cria conta com:
- Username (único)
- Senha
- Email (opcional)

Já fica **automaticamente vinculado** à revenda `joao`.

#### 3. Comprar

1. Escolhe produto (ex: HBO Max)
2. Clica em "Comprar"
3. Sistema gera **QR Code PIX**
4. Cliente paga no banco
5. Volta e clica **"Já Paguei"**
6. Digita o **código** (ex: `123456`)
7. Sistema valida pagamento → ativa → mostra sucesso

---

## 🗄 Estrutura de Dados

### SQLite (`data/bot.db`)

| Tabela | Descrição |
|--------|-----------|
| `revendas` | Cada revenda (slug, telegram_id, MisticPay, janelas) |
| `precos` | Preços por revenda/produto (custo + venda) |
| `usuarios` | Clientes finais (username, senha_hash, revenda_id) |
| `compras` | Cada compra (produto, valor, status, conta usada) |
| `reativacoes` | Histórico de reativações |
| `logs` | Auditoria de ações |
| `sessoes` | Tokens de login do site |

### JSONs de cookies

Cada engine mantém seus próprios arquivos:

| Serviço | Arquivo | Descrição |
|---------|---------|-----------|
| Netflix | `data/valid_cookies_1t.json` | 1 tela |
| Netflix | `data/valid_cookies_2t.json` | 2 telas |
| Netflix | `data/valid_cookies_4t.json` | 4 telas |
| Netflix | `data/valid_cookies_4t_br.json` | 4 telas PT |
| HBO | `data/hbomax_cookies.json` | Global |
| HBO | `data/hbomax_cookies_br.json` | BR |
| Crunchyroll | `data/crunchyroll_cookies.json` | Único |
| Prime | `data/primevideo_cookies.json` | Global |
| Prime | `data/primevideo_cookies_br.json` | BR |
| Claro | `data/clarotv_basico.json` | Básico |
| Claro | `data/clarotv_premiere.json` | Premiere |

### Pastas de cookies

```
cookies/            → Netflix (.txt)
cookiesh/           → HBO (.txt, .json)
cookiesc/           → Crunchyroll (.txt, .json, .lce)
cookies_prime/      → Prime (.txt, .json)
cookiestv/          → Claro TV+ (.txt)
cookies_invalidos/  → rejeitados no upload
cookies_removidas/  → removidos após validação
```

---

## 🌐 API HTTP

Roda junto com o bot na porta `12237` (configurável).

### Endpoints públicos

| Método | Rota | Descrição |
|--------|------|-----------|
| GET | `/api/health` | Health check |
| GET | `/api/revenda?slug=X` | Dados públicos da revenda |
| GET | `/api/produtos?slug=X` | Produtos com preços |

### Endpoints autenticados

| Método | Rota | Descrição |
|--------|------|-----------|
| POST | `/api/cadastro` | Cadastra cliente + retorna token |
| POST | `/api/login` | Login + retorna token |
| POST | `/api/logout` | Encerra sessão |
| GET | `/api/saldo` | Saldo + últimas compras |
| GET | `/api/compras` | Histórico completo |
| POST | `/api/comprar` | Inicia compra + gera PIX |
| POST | `/api/confirmar` | "Já Paguei" → valida + ativa |
| GET | `/api/status?uid=X` | Status da compra |
| GET | `/api/pix_status?uid=X` | Status do PIX |

### Autenticação

Token via header:
```
Authorization: Bearer <token>
```

---

## 🚢 Deploy

### Opção A — BedHosting (bot only)

1. Contrate o serviço "Host de BOT"
2. Faça upload dos arquivos
3. O painel instala o `requirements.txt` automaticamente
4. Configure `BOT_TOKEN` e `DEV_ID`
5. Inicie

⚠️ **Limitação:** HSTS preload no domínio `bedhosting.com.br` bloqueia HTTPS no Chrome. Use **cPanel com proxy PHP** para contornar.

### Opção B — VPS (recomendado)

```bash
# 1. Instalar Python + deps
sudo apt update
sudo apt install python3.11 python3.11-venv git

# 2. Clonar
git clone https://github.com/seu-usuario/revendabot.git
cd revendabot

# 3. Venv + deps
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 4. Configurar systemd
sudo nano /etc/systemd/system/revendabot.service
```

**`revendabot.service`:**
```ini
[Unit]
Description=RevendaBot
After=network.target

[Service]
Type=simple
User=seu-usuario
WorkingDirectory=/home/seu-usuario/revendabot
ExecStart=/home/seu-usuario/revendabot/venv/bin/python main.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable revendabot
sudo systemctl start revendabot
sudo systemctl status revendabot
```

### Opção C — cPanel (site)

O site do cPanel é **só HTML/CSS/JS** + **proxy PHP** que chama a API do bot.

**Estrutura:**
```
/public_html/
├── index.html           → Home pública
├── assets/
│   └── js/app.js
├── api/
│   └── proxy.php        → Repassa chamadas pro bot
└── [slug]/              → reescrita via .htaccess
```

**`.htaccess`:**
```apache
RewriteEngine On
RewriteCond %{REQUEST_FILENAME} !-f
RewriteCond %{REQUEST_FILENAME} !-d
RewriteRule ^([a-z0-9-]+)/?$ index.html?slug=$1 [L,QSA]
RewriteRule ^([a-z0-9-]+)/(.+)$ index.html?slug=$1&page=$2 [L,QSA]
```

**`api/proxy.php`:**
```php
<?php
header("Access-Control-Allow-Origin: *");
header("Access-Control-Allow-Methods: GET, POST, OPTIONS");
header("Access-Control-Allow-Headers: Content-Type, Authorization");

if ($_SERVER['REQUEST_METHOD'] === 'OPTIONS') {
    http_response_code(204);
    exit;
}

$BOT_URL = "http://SEU_IP_DO_BOT:12237";
$path = $_GET['path'] ?? '';
$url = rtrim($BOT_URL, '/') . '/' . ltrim($path, '/');

$ch = curl_init($url);
curl_setopt($ch, CURLOPT_RETURNTRANSFER, true);
curl_setopt($ch, CURLOPT_CUSTOMREQUEST, $_SERVER['REQUEST_METHOD']);
curl_setopt($ch, CURLOPT_TIMEOUT, 60);

$headers = ['Content-Type: application/json'];
if (!empty($_SERVER['HTTP_AUTHORIZATION'])) {
    $headers[] = 'Authorization: ' . $_SERVER['HTTP_AUTHORIZATION'];
}
curl_setopt($ch, CURLOPT_HTTPHEADER, $headers);

if ($_SERVER['REQUEST_METHOD'] === 'POST') {
    curl_setopt($ch, CURLOPT_POSTFIELDS, file_get_contents('php://input'));
}

$resposta = curl_exec($ch);
$http_code = curl_getinfo($ch, CURLINFO_HTTP_CODE);
curl_close($ch);

http_response_code($http_code);
header('Content-Type: application/json');
echo $resposta;
```

---

## 🔧 Troubleshooting

### Bot não inicia

| Erro | Solução |
|------|---------|
| `Invalid token` | Confere `BOT_TOKEN` no `config.py` |
| `Address already in use` | Muda `API_PORT` |
| `ModuleNotFoundError` | `pip install -r requirements.txt` |
| `DEV_ID not configured` | Pega ID no @userinfobot |

### Chrome não abre o site

Se o domínio tem **HSTS preload** (ex: `bedhosting.com.br`):
- Use **cPanel com proxy PHP**
- Ou compre um domínio próprio
- Ou use **Cloudflare Tunnel** com URL nomeada

### PIX não gera

| Erro | Solução |
|------|---------|
| `sem_credenciais` | Configura MisticPay da revenda: `/rev_set_mistic joao CI CS` |
| `credenciais_invalidas` | Confere CI/CS no painel MisticPay |
| `mistic_offline` | Aguarda e tenta de novo |

### Ativação falha

| Erro | Solução |
|------|---------|
| `invalid_code` | Código errado (cliente digitou errado) |
| `sem_contas` | Sem cookies válidos — DEV precisa fazer upload |
| `esgotou_tentativas` | Todas as contas falharam |

### Cookies não validam

- Confere se o cookie está no formato correto
- Verifica se o serviço foi detectado certo (log do upload)
- Aguarda o scan em background (roda automaticamente a cada X tempo)

---

## 📊 Fluxo de uma compra (resumo)

```
1. Cliente acessa https://site.com/joao
2. Cria conta (vinculada ao joao)
3. Escolhe HBO Max (R$ 5,00)
4. POST /api/comprar
   → Bot gera PIX R$ 5,00 na MisticPay do joao
   → Cliente recebe QR Code
5. Cliente paga no banco
6. Cliente clica "Já Paguei" + digita código (123456)
7. POST /api/confirmar
   → Bot consulta MisticPay
   → Se pago: ativa código no HBO
   → Retorna sucesso
8. Cliente vê "✅ Ativado!"
```

---

## 🔐 Segurança

- Senhas com **SHA256 + salt**
- Sessões com **token 32 bytes** (expira em 7 dias)
- **MisticPay é a fonte da verdade** (nunca confia só no clique)
- **Cada revenda vê apenas suas vendas**
- **IP allowlist** na API Key (opcional)
- **Rate limit** 60 req/min por key
- **Logs de auditoria** de todas as ações

---

## 📄 Licença

Uso pessoal. Sem garantias.

---

## 💬 Suporte

Envie mensagem no Telegram com `/suporte` (revendas) ou abra uma issue no GitHub.