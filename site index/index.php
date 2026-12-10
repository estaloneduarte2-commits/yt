<?php
// index.php
// ============================================================
// Site de Assinaturas Compartilhadas — Estilo Spliiit (PHP 8.3)
// Compatível com Render (Docker) e API multi-revenda via (?slug=)
// ============================================================

// ─── CONFIGURAÇÃO ───
$BOT_URL = rtrim(getenv('BOT_URL') ?: 'http://plus-11.bedhosting.com.br:12237', '/');

$PRODUTOS_REMOVER = ['netflix_premium_br', 'netflix_premium_en', 'netflix_premium_es'];

$MAPA_IMAGENS = [
    'netflix_basic'     => 'netflix_basic.png',
    'netflix_standard'  => 'netflix_standard.png',
    'netflix_premium'   => 'netflix_premium.png',
    'hbo_global'        => 'hbo_global.png',
    'hbo_br'            => 'hbo_br.png',
    'crunchyroll'       => 'crunchyroll.png',
    'primevideo_global' => 'prime_video_global.png',
    'primevideo_br'     => 'prime_video_br.png',
    'clarotv_basico'    => 'claro_tv_basic.png',
    'clarotv_premiere'  => 'claro_tv_premiere.png',
];

$video_compra  = 'vid/compra.mp4';
$video_suporte = 'vid/suporte.mp4';
$thumb_compra  = 'vid/compra.jpg';
$thumb_suporte = 'vid/suporte.jpg';

// ============================================================
// PROXY API
// ============================================================
function chamar_api(string $path, string $method = 'GET', $body = null, ?string $token = null, int $timeout = 60): array {
    global $BOT_URL;
    $url = $BOT_URL . $path;

    $ch = curl_init($url);
    curl_setopt($ch, CURLOPT_RETURNTRANSFER, true);
    curl_setopt($ch, CURLOPT_CUSTOMREQUEST, $method);
    curl_setopt($ch, CURLOPT_TIMEOUT, $timeout);
    curl_setopt($ch, CURLOPT_SSL_VERIFYPEER, false);

    $headers = ['Content-Type: application/json'];
    if ($token) {
        $headers[] = "Authorization: Bearer $token";
    }
    curl_setopt($ch, CURLOPT_HTTPHEADER, $headers);

    if ($body !== null) {
        curl_setopt($ch, CURLOPT_POSTFIELDS, json_encode($body));
    }

    $resp = curl_exec($ch);
    $code = curl_getinfo($ch, CURLINFO_HTTP_CODE);
    $err  = curl_error($ch);
    curl_close($ch);

    if ($err) {
        return ['code' => 502, 'data' => ['error' => "Proxy error: $err"]];
    }

    $decoded = json_decode((string)$resp, true);
    return ['code' => $code ?: 502, 'data' => is_array($decoded) ? $decoded : ['error' => 'invalid_json']];
}

function buscar_estoque_todos(): array {
    $r = chamar_api('/api/disponibilidade-todos', 'GET', null, null, 10);
    if ($r['code'] === 200 && isset($r['data']['produtos']) && is_array($r['data']['produtos'])) {
        return $r['data']['produtos'];
    }
    return [];
}

function buscar_estoque_produto(string $pid): ?array {
    $r = chamar_api('/api/disponibilidade?produto=' . urlencode($pid), 'GET', null, null, 5);
    if ($r['code'] === 200 && is_array($r['data'])) {
        return $r['data'];
    }
    return null;
}

// ============================================================
// ROTA API INTERNA (?api=...)
// ============================================================
if (isset($_GET['api'])) {
    header('Content-Type: application/json');
    header('Access-Control-Allow-Origin: *');
    header('Access-Control-Allow-Methods: GET, POST, OPTIONS');
    header('Access-Control-Allow-Headers: Content-Type, Authorization, X-Auth-Token');

    if ($_SERVER['REQUEST_METHOD'] === 'OPTIONS') {
        http_response_code(204);
        exit;
    }

    $api_path = (string)$_GET['api'];
    if (!str_starts_with($api_path, '/api/')) {
        http_response_code(400);
        echo json_encode(['error' => 'invalid_api_path']);
        exit;
    }

    $method = $_SERVER['REQUEST_METHOD'];
    $rawInput = file_get_contents('php://input');
    $body = $rawInput !== '' ? json_decode($rawInput, true) : null;

    $authHeader = $_SERVER['HTTP_AUTHORIZATION']
        ?? $_SERVER['REDIRECT_HTTP_AUTHORIZATION']
        ?? '';
    if (!$authHeader && function_exists('getallheaders')) {
        foreach (getallheaders() as $k => $v) {
            if (strcasecmp((string)$k, 'Authorization') === 0) {
                $authHeader = (string)$v;
                break;
            }
            if (!$authHeader && strcasecmp((string)$k, 'X-Auth-Token') === 0) {
                $authHeader = (string)$v;
            }
        }
    }
    if (!$authHeader && !empty($_SERVER['HTTP_X_AUTH_TOKEN'])) {
        $authHeader = (string)$_SERVER['HTTP_X_AUTH_TOKEN'];
    }
    $token = trim((string)preg_replace('/^Bearer\s+/i', '', (string)$authHeader)) ?: null;

    $resp = chamar_api($api_path, $method, $body, $token);
    http_response_code($resp['code']);
    echo json_encode($resp['data']);
    exit;
}

// ============================================================
// HELPERS DE VIEW
// ============================================================
function esc($s): string {
    return htmlspecialchars((string)($s ?? ''), ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function servico_meta(string $pid): array {
    $p = strtolower($pid);
    if (str_starts_with($p, 'netflix')) {
        return [
            'cat' => 'streaming', 'cat_label' => 'Filmes & Séries', 'modo' => 'Ativação por Link',
            'sigla' => 'N', 'bg' => '#FEF2F2', 'fg' => '#E50914',
            'card_bg' => '#E50914', 'card_glow' => '#FF4B55'
        ];
    }
    if (str_starts_with($p, 'hbo')) {
        return [
            'cat' => 'streaming', 'cat_label' => 'Filmes & Séries', 'modo' => 'Código TV (6 dígitos)',
            'sigla' => 'max', 'bg' => '#EEF2FF', 'fg' => '#0C2BB6',
            'card_bg' => '#0C2BB6', 'card_glow' => '#2B53FF'
        ];
    }
    if (str_starts_with($p, 'primevideo')) {
        return [
            'cat' => 'streaming', 'cat_label' => 'Filmes & Séries', 'modo' => 'Código TV (6 dígitos)',
            'sigla' => 'prime', 'bg' => '#F0F9FF', 'fg' => '#0077C8',
            'card_bg' => '#0077C8', 'card_glow' => '#00A8E1'
        ];
    }
    if (str_starts_with($p, 'crunchyroll')) {
        return [
            'cat' => 'animes', 'cat_label' => 'Animes', 'modo' => 'Código TV (6 dígitos)',
            'sigla' => 'CR', 'bg' => '#FFF7ED', 'fg' => '#F47521',
            'card_bg' => '#F47521', 'card_glow' => '#FF9A44'
        ];
    }
    if (str_starts_with($p, 'clarotv')) {
        return [
            'cat' => 'tv', 'cat_label' => 'TV & Esportes', 'modo' => 'Código TV (6 dígitos)',
            'sigla' => 'TV+', 'bg' => '#FEF2F2', 'fg' => '#C80D1B',
            'card_bg' => '#C80D1B', 'card_glow' => '#FF2A3B'
        ];
    }
    return [
        'cat' => 'streaming', 'cat_label' => 'Assinatura', 'modo' => 'Código TV (6 dígitos)',
        'sigla' => strtoupper(substr($pid, 0, 2) ?: 'AS'), 'bg' => '#EEF2FF', 'fg' => '#131DC3',
        'card_bg' => '#131DC3', 'card_glow' => '#6A72EF'
    ];
}

function brand_box_html(string $pid, string $nome, array $mapa_imagens): string {
    $id_lower = strtolower($pid);
    $meta = servico_meta($pid);
    $img_nome = $mapa_imagens[$id_lower] ?? (str_replace('-', '_', $id_lower) . '.png');
    $img_path = __DIR__ . '/img/' . $img_nome;
    if (file_exists($img_path)) {
        return '<div class="brand-icon-box"><img src="img/' . esc($img_nome) . '" alt="' . esc($nome) . '"></div>';
    }
    return '<div class="brand-icon-box" style="background:' . $meta['bg'] . ';color:' . $meta['fg'] . ';">' . esc($meta['sigla']) . '</div>';
}

// ============================================================
// DADOS DA REVENDA VIA (?slug=...)
// ============================================================
$slug = $_GET['slug'] ?? null;
$page = $_GET['page'] ?? 'home';
$uid  = $_GET['uid'] ?? null;
$pid  = $_GET['pid'] ?? null;

$revenda  = null;
$produtos = [];

if ($slug) {
    $r = chamar_api('/api/revenda?slug=' . urlencode($slug), 'GET', null, null, 15);
    if ($r['code'] === 200 && isset($r['data']['revenda'])) {
        $revenda = $r['data']['revenda'];
    }

    if ($revenda) {
        $p = chamar_api('/api/produtos?slug=' . urlencode($slug), 'GET', null, null, 15);
        if ($p['code'] === 200 && isset($p['data']['produtos']) && is_array($p['data']['produtos'])) {
            $produtos = $p['data']['produtos'];
        }
    }
}

if (!empty($produtos)) {
    $produtos = array_values(array_filter($produtos, function ($p) use ($PRODUTOS_REMOVER) {
        return !in_array(strtolower($p['id'] ?? ''), $PRODUTOS_REMOVER, true);
    }));
}

$produto_atual = null;
if ($pid && !empty($produtos)) {
    foreach ($produtos as $p) {
        if (($p['id'] ?? '') === $pid) {
            $produto_atual = $p;
            break;
        }
    }
}

$estoque_todos = [];
if (in_array($page, ['home', 'landing', 'marketplace', ''], true) && $revenda) {
    $estoque_todos = buscar_estoque_todos();
}

$estoque_info = null;
if ($page === 'produto' && $produto_atual) {
    $estoque_info = buscar_estoque_produto($produto_atual['id']);
}

$paginas_restritas = ['pagamento', 'sucesso', 'minhas-contas'];
$precisa_login = in_array($page, $paginas_restritas, true);

$link_grupo       = $revenda['link_grupo'] ?? '#';
$video_compra_ok  = file_exists(__DIR__ . '/' . $video_compra);
$video_suporte_ok = file_exists(__DIR__ . '/' . $video_suporte);
$slug_url         = $slug ? urlencode($slug) : '';
$title            = $revenda ? esc($revenda['nome']) . ' — Partilhe e reduza o custo das suas assinaturas' : 'Assinaturas Compartilhadas';

// Palavras do rolo animado do Hero (baseado nos produtos da loja + fallback)
$roller_words = [];
foreach (array_slice($produtos, 0, 5) as $p) {
    $parts = explode(' ', trim((string)($p['nome'] ?? '')));
    $short = implode(' ', array_slice($parts, 0, 2));
    if ($short && !in_array($short, $roller_words, true)) {
        $roller_words[] = $short;
    }
}
foreach (['Netflix', 'Max (HBO)', 'Prime Video', 'Crunchyroll', 'Claro TV+'] as $def) {
    if (count($roller_words) >= 5) break;
    if (!in_array($def, $roller_words, true)) $roller_words[] = $def;
}
$roller_words[] = 'todas as suas assinaturas!';

// Itens do carrossel Archipel duplicados para loop infinito contínuo
$marquee_items = [];
if (!empty($produtos)) {
    $base_m = $produtos;
    while (count($base_m) < 6) {
        $base_m = array_merge($base_m, $produtos);
    }
    $marquee_items = array_merge($base_m, $base_m);
}
?>
<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title><?= $title ?></title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;600;700&family=Roboto:wght@300;400;500;600;700;900&display=swap" rel="stylesheet">
<style>
    * { margin: 0; padding: 0; box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
    :root {
        --bg: #FFFFFF; --bg-soft: #FAFAFC; --surface: #FFFFFF; --surface-card: #F6F6F9;
        --border: #ECEBF0; --border-strong: #DCD9DF;
        --ink: #2E2826; --ink-dark: #0A090B; --ink-sec: #575250; --ink-muted: #7A7573;
        --coral: #FF5B69; --coral-hover: #EE4655; --coral-soft: #FFF0F2;
        --indigo: #4D65FF; --indigo-soft: #EEF2FF;
        --verde: #00B67A; --verde-hover: #009B68; --verde-soft: #ECFDF5;
        --amber: #D97706; --amber-soft: #FFFBEB;
        --vermelho: #DC2626; --vermelho-soft: #FEF2F2;
        --shadow-sm: 0 4px 16px rgba(46, 40, 38, 0.04);
        --shadow-md: 0 12px 32px rgba(46, 40, 38, 0.08);
        --shadow-lg: 0 20px 50px rgba(46, 40, 38, 0.12);
    }
    html { scroll-behavior: smooth; }
    body {
        font-family: 'Roboto', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
        background: var(--bg); color: var(--ink); line-height: 1.55; font-size: 15px;
        min-height: 100vh; display: flex; flex-direction: column;
        -webkit-font-smoothing: antialiased; -moz-osx-font-smoothing: grayscale; text-rendering: optimizeLegibility;
    }
    .font-mono, .tabular-nums { font-family: 'JetBrains Mono', ui-monospace, Menlo, monospace; font-variant-numeric: tabular-nums; }
    a { color: inherit; text-decoration: none; }
    body.carregando { opacity: 0.65; pointer-events: none; }
    .loading-bar { position: fixed; top: 0; left: 0; height: 3px; background: var(--coral); width: 0%; z-index: 9999; transition: width 0.3s ease; }
    body.carregando .loading-bar { width: 85%; transition: width 3s ease; }

    /* ANIMAÇÕES SPLIIIT */
    @keyframes spliiitWordRoll {
        0%, 14% { transform: translateY(0%); }
        17%, 31% { transform: translateY(-16.6666%); }
        34%, 48% { transform: translateY(-33.3333%); }
        51%, 65% { transform: translateY(-50%); }
        68%, 82% { transform: translateY(-66.6666%); }
        85%, 97% { transform: translateY(-83.3333%); }
        100% { transform: translateY(0%); }
    }
    @keyframes spliiitMarquee {
        0% { transform: translate3d(0, 0, 0); }
        100% { transform: translate3d(-50%, 0, 0); }
    }
    @keyframes spliiitFloat {
        0%, 100% { transform: translateY(0px) rotate(0deg); }
        50% { transform: translateY(-8px) rotate(1.5deg); }
    }
    @keyframes spliiitFadeUp {
        from { opacity: 0; transform: translateY(16px); }
        to { opacity: 1; transform: translateY(0); }
    }
    .animate-fade-up { animation: spliiitFadeUp 0.55s cubic-bezier(0.22, 1, 0.36, 1) both; }
    @keyframes avatarRingSpin {
        0% { transform: rotate(-90deg); }
        100% { transform: rotate(270deg); }
    }
    .animate-avatar-ring { animation: avatarRingSpin 2.2s linear infinite; transform-origin: center; }
    .avatar-ring-wrap { position: relative; width: 56px; height: 56px; padding: 5px; display: flex; align-items: center; justify-content: center; flex-shrink: 0; }
    .avatar-ring-svg { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }

    /* NAVBAR SPLIIIT */
    .nav-fixed { position: sticky; top: 0; z-index: 100; background: rgba(255,255,255,0.94); backdrop-filter: blur(10px); border-bottom: 1px solid #EFEFF4; }
    .nav-inner { max-width: 1280px; margin: 0 auto; padding: 0 24px; height: 72px; display: flex; align-items: center; justify-content: space-between; gap: 24px; }
    .nav-left { display: flex; align-items: center; gap: 36px; }
    .brand-logo { font-size: 1.5rem; font-weight: 900; letter-spacing: -0.03em; color: var(--ink); white-space: nowrap; transition: color 0.15s; }
    .brand-logo:hover { color: var(--coral); }
    .nav-menu { display: flex; align-items: center; gap: 24px; }
    .nav-link { font-size: 0.9375rem; font-weight: 600; color: var(--ink-muted); padding: 6px 0; transition: color 0.15s; white-space: nowrap; }
    .nav-link:hover, .nav-link.active { color: var(--ink); }
    .nav-actions { display: flex; align-items: center; gap: 10px; }

    /* BOTÕES SPLIIIT */
    .btn { display: inline-flex; align-items: center; justify-content: center; gap: 8px; padding: 10px 18px; border-radius: 14px; font-size: 0.9rem; font-weight: 600; font-family: inherit; border: 1px solid transparent; cursor: pointer; white-space: nowrap; transition: transform 0.15s, background 0.15s, border-color 0.15s, box-shadow 0.15s; }
    .btn:active { transform: scale(0.98); }
    .btn:disabled { opacity: 0.55; cursor: not-allowed; }
    .btn-coral { background: var(--coral); color: #fff; box-shadow: 0 10px 26px rgba(255, 91, 105, 0.25); }
    .btn-coral:hover { background: var(--coral-hover); transform: translateY(-2px); }
    .btn-dark { background: var(--ink); color: #fff; }
    .btn-dark:hover { background: var(--ink-dark); transform: translateY(-1px); }
    .btn-white { background: #fff; color: var(--ink); }
    .btn-white:hover { background: #F5F5F7; transform: translateY(-1px); }
    .btn-stroke { background: #fff; color: var(--ink); border-color: var(--border-strong); }
    .btn-stroke:hover { border-color: var(--ink); }
    .btn-emerald { background: var(--verde); color: #fff; }
    .btn-emerald:hover { background: var(--verde-hover); }
    .btn-soft { background: var(--surface-card); color: var(--ink); }
    .btn-soft:hover { background: #EBEAEF; }
    .btn-lg { padding: 15px 26px; font-size: 1.02rem; border-radius: 16px; }
    .btn-block { width: 100%; }

    .main-wrap { flex: 1; }
    .container { max-width: 1280px; margin: 0 auto; padding: 36px 24px 72px; }
    .container-narrow { max-width: 680px; margin: 0 auto; padding: 36px 20px 72px; }
    .card { background: #fff; border: 1px solid var(--border); border-radius: 24px; padding: 24px; box-shadow: var(--shadow-sm); }

    /* HERO SPLIIIT */
    .hero-spliiit { padding: 52px 24px 48px; text-align: center; max-width: 960px; margin: 0 auto; }
    .hero-h1 { font-size: clamp(2.2rem, 4.6vw, 3.85rem); font-weight: 700; letter-spacing: -0.03em; line-height: 1.08; color: var(--ink); }
    .words-window { position: relative; height: 4.5rem; overflow: hidden; margin-top: 2px; }
    .words-track { animation: spliiitWordRoll 13s cubic-bezier(0.65, 0, 0.35, 1) infinite; }
    .words-item { height: 4.5rem; display: flex; align-items: center; justify-content: center; font-size: clamp(2rem, 4.5vw, 3.8rem); font-weight: 700; letter-spacing: -0.03em; color: var(--coral); }
    .words-fade-top { position: absolute; top: 0; left: 0; right: 0; height: 12px; background: linear-gradient(to bottom, #fff, transparent); pointer-events: none; }
    .words-fade-bot { position: absolute; bottom: 0; left: 0; right: 0; height: 12px; background: linear-gradient(to top, #fff, transparent); pointer-events: none; }
    .hero-sub { font-size: 1.1rem; font-weight: 600; color: var(--ink-sec); max-width: 560px; margin: 18px auto 38px; }

    /* 5 AVATARES FLUTUANTES */
    .avatars-row { display: flex; align-items: center; justify-content: center; gap: 18px; margin-bottom: 38px; flex-wrap: wrap; }
    .avatar-squircle {
        width: 92px; height: 92px; border-radius: 999px; overflow: hidden; display: flex; align-items: center; justify-content: center;
        border: 2px solid #fff; box-shadow: 0 10px 26px rgba(46, 40, 38, 0.10);
        animation: spliiitFloat 4.2s ease-in-out infinite; transition: transform 0.2s ease;
    }
    .avatar-squircle img { width: 100%; height: 100%; object-fit: cover; display: block; }
    .avatar-squircle:hover { transform: scale(1.1) rotate(-3deg); }

    .hero-cta-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 14px; margin-bottom: 28px; }
    .trust-strip { display: inline-flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 10px; font-size: 0.9rem; font-weight: 500; color: var(--ink-sec); }
    .tp-stars { display: inline-flex; gap: 2px; }
    .tp-star { width: 20px; height: 20px; background: var(--verde); color: #fff; font-size: 12px; display: inline-flex; align-items: center; justify-content: center; font-weight: 700; }
    .store-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 12px; margin-top: 22px; }
    .store-badge {
        display: inline-flex; align-items: center; gap: 10px; padding: 8px 16px; border-radius: 11px;
        background: #0A090B; color: #fff; border: 1px solid #2E2826; transition: transform 0.15s, background 0.15s;
        box-shadow: var(--shadow-sm);
    }
    .store-badge:hover { background: #2E2826; transform: translateY(-2px); }
    .store-badge-sm { padding: 6px 12px; gap: 8px; border-radius: 10px; }

    /* SECTION ARCHIPEL MARQUEE */
    .archipel-wrap { padding: 0 24px 56px; max-width: 1360px; margin: 0 auto; }
    .archipel-box {
        background: var(--ink); border-radius: 34px; padding: 54px 40px;
        display: grid; grid-template-columns: 360px 1fr; gap: 40px; align-items: center;
        overflow: hidden; box-shadow: var(--shadow-lg);
    }
    .archipel-title { font-size: clamp(1.75rem, 2.8vw, 2.45rem); font-weight: 700; color: #fff; line-height: 1.12; letter-spacing: -0.02em; margin-bottom: 24px; }
    .marquee-viewport { position: relative; overflow: hidden; padding: 8px 0; }
    .marquee-track { display: flex; width: max-content; gap: 16px; animation: spliiitMarquee 32s linear infinite; }
    .marquee-viewport:hover .marquee-track { animation-play-state: paused; }
    .marquee-fade-l { position: absolute; top: 0; bottom: 0; left: 0; width: 42px; background: linear-gradient(to right, var(--ink), transparent); z-index: 5; pointer-events: none; }
    .marquee-fade-r { position: absolute; top: 0; bottom: 0; right: 0; width: 56px; background: linear-gradient(to left, var(--ink), transparent); z-index: 5; pointer-events: none; }

    .card-offer {
        width: 218px; flex-shrink: 0; background: #fff; border-radius: 22px; overflow: hidden;
        box-shadow: 0 12px 28px rgba(0, 0, 0, 0.22); transition: transform 0.2s ease;
    }
    .card-offer:hover { transform: translateY(-6px); }
    .upper-card-offer { position: relative; padding: 18px 16px 16px; overflow: hidden; color: #fff; }
    .card-glow { position: absolute; right: -24px; top: -24px; width: 92px; height: 92px; border-radius: 50%; opacity: 0.55; filter: blur(18px); pointer-events: none; }
    .stacked-circles { position: relative; z-index: 2; display: flex; align-items: center; margin-bottom: 14px; }
    .stacked-circle {
        width: 28px; height: 28px; border-radius: 50%; background: #fff; color: var(--ink); overflow: hidden;
        border: 2px solid #fff; display: flex; align-items: center; justify-content: center; font-size: 10px; font-weight: 700;
        margin-left: -6px;
    }
    .stacked-circle img { width: 100%; height: 100%; object-fit: cover; display: block; }
    .stacked-circle:first-child { margin-left: 0; }
    .tool-abo-title { position: relative; z-index: 2; font-size: 1rem; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .bottom-card-offer { padding: 16px; }
    .offer-price-row { display: flex; align-items: baseline; gap: 4px; margin-bottom: 12px; }
    .offer-price-val { font-family: 'JetBrains Mono', monospace; font-size: 1.25rem; font-weight: 700; color: var(--ink); }
    .offer-price-unit { font-size: 0.78rem; font-weight: 600; color: var(--ink-muted); }

    /* COMO É QUE FUNCIONA */
    .section-pad { max-width: 1140px; margin: 0 auto; padding: 56px 24px; }
    .section-head-center { text-align: center; max-width: 640px; margin: 0 auto 44px; }
    .section-h2 { font-size: clamp(1.8rem, 3vw, 2.6rem); font-weight: 700; letter-spacing: -0.025em; color: var(--ink); line-height: 1.12; }
    .section-desc { font-size: 1rem; font-weight: 600; color: var(--ink-muted); margin-top: 10px; }
    .ccm-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 24px; margin-bottom: 36px; }
    .ccm-card {
        background: var(--surface-card); border: 1px solid var(--border); border-radius: 28px; padding: 36px;
        display: flex; flex-direction: column; justify-content: space-between; gap: 28px;
        transition: transform 0.2s ease, box-shadow 0.2s ease;
    }
    .ccm-card:hover { transform: translateY(-4px); box-shadow: var(--shadow-md); }
    .ccm-kicker { font-size: 0.9rem; font-weight: 700; color: rgba(46, 40, 38, 0.4); margin-bottom: 10px; }
    .ccm-title { font-size: 1.8rem; font-weight: 700; line-height: 1.15; margin-bottom: 10px; }
    .ccm-mini-ui { background: #fff; border: 1px solid #E6E5EC; border-radius: 18px; padding: 18px 20px; display: flex; align-items: center; justify-content: space-between; gap: 12px; box-shadow: var(--shadow-sm); }

    /* DIVERSIDADE CATEGORIAS */
    .div-section { background: var(--bg-soft); border-top: 1px solid #EFEFF4; border-bottom: 1px solid #EFEFF4; padding: 60px 24px; }
    .div-grid { max-width: 1140px; margin: 36px auto 0; display: grid; grid-template-columns: repeat(4, 1fr); gap: 18px; }
    .div-card {
        border-radius: 24px; padding: 24px; border: 1px solid rgba(0,0,0,0.05); min-height: 220px;
        display: flex; flex-direction: column; justify-content: space-between; text-align: left;
        transition: transform 0.2s ease, box-shadow 0.2s ease; cursor: pointer;
    }
    .div-card:hover { transform: translateY(-5px); box-shadow: var(--shadow-md); }
    .div-tag { display: inline-block; padding: 5px 12px; border-radius: 999px; background: #fff; font-size: 0.75rem; font-weight: 700; margin-bottom: 14px; }

    /* FAQ ANIMADO */
    .faq-wrap { max-width: 900px; margin: 0 auto; padding: 64px 24px; }
    .faq-list { border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); margin-top: 28px; }
    .faq-item + .faq-item { border-top: 1px solid var(--border); }
    .faq-btn {
        width: 100%; background: transparent; border: none; padding: 20px 0; text-align: left; cursor: pointer;
        display: flex; align-items: center; justify-content: space-between; gap: 16px; font-family: inherit;
        font-size: 1.05rem; font-weight: 700; color: var(--ink); transition: color 0.15s;
    }
    .faq-btn:hover { color: var(--coral); }
    .faq-chevron { transition: transform 0.2s ease; flex-shrink: 0; }
    .faq-item.open .faq-chevron { transform: rotate(180deg); }
    .faq-ans-grid { display: grid; grid-template-rows: 0fr; transition: grid-template-rows 0.22s ease, opacity 0.22s ease; opacity: 0; }
    .faq-item.open .faq-ans-grid { grid-template-rows: 1fr; opacity: 1; }
    .faq-ans-inner { overflow: hidden; }
    .faq-ans-inner p { padding-bottom: 20px; color: var(--ink-sec); font-size: 0.95rem; line-height: 1.65; }

    /* MARKETPLACE SPLIIIT */
    .mkt-layout { display: grid; grid-template-columns: 270px 1fr; gap: 28px; align-items: start; }
    .mkt-layout > * { min-width: 0; }
    .mkt-sidebar { background: #fff; border: 1px solid var(--border); border-radius: 22px; padding: 20px; position: sticky; top: 92px; box-shadow: var(--shadow-sm); }
    .filter-label { display: block; font-size: 0.78rem; font-weight: 600; color: var(--ink-sec); margin-bottom: 8px; }
    .input, .select { width: 100%; padding: 11px 13px; border-radius: 12px; border: 1px solid var(--border-strong); background: var(--surface-card); color: var(--ink); font-size: 0.875rem; font-family: inherit; transition: border-color 0.15s, background 0.15s; }
    .input:focus, .select:focus { outline: none; border-color: var(--ink); background: #fff; }
    .cat-list { display: flex; flex-direction: column; gap: 4px; margin-top: 8px; }
    .cat-btn { text-align: left; padding: 10px 12px; border-radius: 12px; border: none; background: transparent; color: var(--ink-sec); font-size: 0.875rem; font-weight: 600; cursor: pointer; font-family: inherit; transition: background 0.15s, color 0.15s; }
    .cat-btn:hover { background: var(--surface-card); color: var(--ink); }
    .cat-btn.active { background: var(--ink); color: #fff; }
    .mkt-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 20px; }
    .sub-card { min-width: 0; background: #fff; border: 1px solid var(--border); border-radius: 22px; overflow: hidden; display: flex; flex-direction: column; justify-content: space-between; box-shadow: var(--shadow-sm); transition: transform 0.2s, box-shadow 0.2s; }
    .sub-card:hover { transform: translateY(-4px); box-shadow: var(--shadow-md); }
    .sub-card.esgotado { opacity: 0.65; }
    .sub-card.esgotado:hover { transform: none; box-shadow: var(--shadow-sm); }
    .sub-head { position: relative; padding: 20px; color: #fff; overflow: hidden; }
    .sub-head-top { position: relative; z-index: 2; display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 14px; }
    .sub-pill { padding: 4px 10px; border-radius: 999px; background: rgba(255,255,255,0.2); font-size: 0.72rem; font-weight: 600; color: #fff; }
    .sub-stock-pill { padding: 4px 10px; border-radius: 999px; background: #fff; font-size: 0.72rem; font-weight: 700; color: var(--ink); }
    .sub-stock-pill.out { color: var(--vermelho); }
    .sub-body { padding: 18px 20px; display: flex; flex-direction: column; justify-content: space-between; flex: 1; }
    .sub-footer { display: flex; align-items: flex-end; justify-content: space-between; gap: 12px; }

    /* PDP & CHECKOUT */
    .brand-icon-box { width: 52px; height: 52px; border-radius: 14px; border: 1px solid var(--border); overflow: hidden; display: flex; align-items: center; justify-content: center; font-weight: 800; font-size: 1rem; flex-shrink: 0; background: #fff; }
    .brand-icon-box img { width: 100%; height: 100%; object-fit: cover; }
    .pdp-grid { display: grid; grid-template-columns: 1.7fr 1fr; gap: 28px; align-items: start; }
    .pdp-sticky { position: sticky; top: 92px; }
    .step-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 16px; margin-top: 16px; }
    .step-box { background: var(--surface-card); border: 1px solid var(--border); border-radius: 16px; padding: 18px; }
    .step-row { display: flex; gap: 10px; font-size: 0.875rem; color: var(--ink-sec); margin-top: 10px; }
    .step-num { font-family: 'JetBrains Mono', monospace; font-weight: 700; color: var(--coral); flex-shrink: 0; }
    .codigo-input { width: 100%; text-align: center; font-family: 'JetBrains Mono', monospace; font-size: 1.75rem; font-weight: 700; letter-spacing: 0.4em; padding: 14px; border-radius: 14px; border: 1px solid var(--border-strong); text-transform: uppercase; }
    .codigo-input:focus { outline: none; border-color: var(--ink); }
    .pix-timer { display: inline-flex; align-items: center; gap: 6px; font-family: 'JetBrains Mono', monospace; font-size: 0.85rem; font-weight: 700; color: var(--amber); }
    .code-box { background: var(--surface-card); border: 1px solid var(--border); border-radius: 12px; padding: 12px; font-family: 'JetBrains Mono', monospace; font-size: 0.78rem; word-break: break-all; color: var(--ink-sec); max-height: 96px; overflow-y: auto; }
    .alert { padding: 12px 14px; border-radius: 12px; font-size: 0.85rem; font-weight: 500; margin-top: 14px; display: none; }
    .alert.show { display: block; }
    .alert-error { background: var(--vermelho-soft); border: 1px solid #FECACA; color: #991B1B; }
    .alert-warn { background: var(--amber-soft); border: 1px solid #FDE68A; color: #92400E; }
    .alert-success { background: var(--verde-soft); border: 1px solid #A7F3D0; color: #065F46; }

    /* MODAL VIDEO / PASSO A PASSO */
    .modal-backdrop { position: fixed; inset: 0; background: rgba(10, 9, 11, 0.7); backdrop-filter: blur(4px); z-index: 200; display: none; align-items: center; justify-content: center; padding: 16px; }
    .modal-backdrop.open { display: flex; }
    .modal-box { background: #fff; border-radius: 26px; max-width: 560px; width: 100%; padding: 28px; box-shadow: var(--shadow-lg); animation: spliiitFadeUp 0.25s ease; }

    /* FOOTER SPLIIIT */
    .footer { background: #fff; border-top: 1px solid #EFEFF4; padding: 52px 24px 36px; margin-top: auto; }
    .footer-inner { max-width: 1240px; margin: 0 auto; }
    .footer-top { display: grid; grid-template-columns: 1.4fr 1fr 1.1fr 1.1fr; gap: 36px; padding-bottom: 36px; border-bottom: 1px solid #EFEFF4; align-items: start; }
    .footer-col-title { font-size: 0.9rem; font-weight: 700; color: var(--ink); margin-bottom: 14px; }
    .footer-col a, .footer-col button.footer-link-btn {
        display: block; width: 100%; text-align: left; background: none; border: none; padding: 0; font-family: inherit;
        font-size: 0.86rem; color: var(--ink-sec); margin-bottom: 9px; cursor: pointer; transition: color 0.15s;
    }
    .footer-col a:hover, .footer-col button.footer-link-btn:hover { color: var(--coral); }
    .social-wrapper-footer { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
    .social-block-footer {
        width: 40px; height: 40px; border-radius: 9999px; background-color: #131313;
        color: #ffffff; display: inline-flex; align-items: center; justify-content: center;
        transition: background-color 0.15s ease; flex-shrink: 0;
    }
    .social-block-footer:hover { background-color: var(--coral); }
    .social-block-footer svg { width: 16px; height: 16px; display: block; }
    .footer-cats {
        display: flex; flex-wrap: wrap; gap: 10px 20px; padding: 22px 0; border-bottom: 1px solid #EFEFF4;
        font-size: 0.82rem; font-weight: 500; color: var(--ink-muted);
    }
    .footer-cats a:hover { color: var(--ink); }
    .footer-bottom { padding-top: 22px; font-size: 0.78rem; color: var(--ink-muted); line-height: 1.65; }
    .footer-bottom p + p { margin-top: 10px; }

    /* POPUP FLUTUANTE DE COOKIES (ESTILO AXEPTIO / SPLIIIT) */
    .cookie-float {
        position: fixed; bottom: 20px; left: 20px; width: calc(100% - 40px); max-width: 360px;
        background: #fff; border: 1px solid var(--border); border-radius: 22px; padding: 20px;
        box-shadow: 0 18px 48px rgba(46, 40, 38, 0.16); z-index: 160;
        animation: spliiitFadeUp 0.35s cubic-bezier(0.22, 1, 0.36, 1) both;
    }
    .cookie-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
    .cookie-icon { width: 36px; height: 36px; border-radius: 11px; background: var(--coral-soft); color: var(--coral); display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; }
    .cookie-actions { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 14px 0 12px; }
    .cookie-cert { border-top: 1px solid #F1F0F5; padding-top: 10px; font-size: 0.72rem; color: var(--ink-muted); display: flex; align-items: center; justify-content: center; gap: 6px; }

    .toast { position: fixed; bottom: -80px; left: 50%; transform: translateX(-50%); background: var(--ink); color: #fff; padding: 11px 20px; border-radius: 12px; font-size: 0.85rem; font-weight: 600; z-index: 9999; transition: bottom 0.25s ease; box-shadow: var(--shadow-md); }
    .toast.show { bottom: 24px; }
    .btn-whatsapp-float { position: fixed; bottom: 22px; right: 22px; width: 54px; height: 54px; border-radius: 50%; background: var(--verde); color: #fff; display: flex; align-items: center; justify-content: center; box-shadow: var(--shadow-md); z-index: 90; transition: transform 0.15s; }
    .btn-whatsapp-float:hover { transform: scale(1.07); }
    .loading { text-align: center; padding: 36px 16px; color: var(--ink-sec); font-size: 0.9rem; }
    .spinner { width: 28px; height: 28px; border: 3px solid var(--border); border-top-color: var(--coral); border-radius: 50%; animation: spin 0.8s linear infinite; margin: 0 auto 12px; }
    @keyframes spin { to { transform: rotate(360deg); } }
    .hidden { display: none !important; }

    @media (max-width: 1024px) {
        .archipel-box { grid-template-columns: 1fr; padding: 36px 24px; }
        .div-grid { grid-template-columns: repeat(2, 1fr); }
        .footer-top { grid-template-columns: repeat(2, 1fr); gap: 28px; }
        .mkt-layout, .pdp-grid { grid-template-columns: 1fr; }
        .mkt-sidebar, .pdp-sticky { position: static; }
        .mkt-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    }
    @media (max-width: 640px) {
        .container { padding: 20px 14px 56px; }
        .footer-top { grid-template-columns: 1fr; gap: 24px; }
        .cookie-float { left: 12px; right: 12px; bottom: 14px; width: auto; max-width: none; }
        .nav-inner { padding: 0 14px; gap: 10px; }
        .nav-menu { display: none; }
        .brand-logo { font-size: 1.2rem; overflow: hidden; text-overflow: ellipsis; }
        .nav-actions { gap: 6px; }
        .nav-actions .btn { padding: 8px 11px; font-size: 0.78rem; border-radius: 10px; }
        .nav-actions .btn svg { width: 16px; height: 16px; }
        .words-window, .words-item { height: 3.1rem; }
        .avatar-squircle { width: 64px; height: 64px; border-radius: 20px; }
        .ccm-grid, .div-grid, .step-grid { grid-template-columns: 1fr; }
        .mkt-layout { gap: 16px; }
        .mkt-sidebar { padding: 14px; border-radius: 16px; }
        .mkt-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
        .sub-card { border-radius: 16px; }
        .sub-head { padding: 12px; }
        .sub-head-top { flex-wrap: wrap; gap: 4px; margin-bottom: 8px; }
        .sub-pill, .sub-stock-pill { font-size: 0.65rem; padding: 3px 7px; }
        .sub-head h2 { font-size: 0.94rem !important; line-height: 1.25; }
        .sub-body { padding: 12px; }
        .sub-footer { flex-direction: column; align-items: stretch; gap: 8px; }
        .sub-card .offer-price-val { font-size: 1.05rem; }
        .sub-footer .btn { width: 100%; padding: 8px 10px; font-size: 0.8rem; border-radius: 10px; }
        .cat-list { flex-direction: row; overflow-x: auto; padding-bottom: 4px; }
        .cat-btn { white-space: nowrap; flex-shrink: 0; padding: 8px 12px; font-size: 0.8rem; }
    }
    @media (prefers-reduced-motion: reduce) {
        *, *::before, *::after { animation-duration: 0.01ms !important; animation-iteration-count: 1 !important; transition-duration: 0.01ms !important; }
    }
</style>
</head>
<body>
<div class="loading-bar"></div>

<?php if ($slug && $revenda): ?>
<header class="nav-fixed">
    <div class="nav-inner">
        <div class="nav-left">
            <a href="?slug=<?= $slug_url ?>" class="brand-logo"><?= esc($revenda['nome']) ?></a>
            <nav class="nav-menu" aria-label="Navegação principal">
                <a href="?slug=<?= $slug_url ?>" class="nav-link <?= in_array($page, ['home', 'landing', ''], true) ? 'active' : '' ?>">Início</a>
                <a href="?slug=<?= $slug_url ?>&page=marketplace" class="nav-link <?= in_array($page, ['marketplace', 'produto'], true) ? 'active' : '' ?>">Marketplace</a>
                <a href="?slug=<?= $slug_url ?>&page=minhas-contas" class="nav-link <?= $page === 'minhas-contas' ? 'active' : '' ?>">Minhas Compras</a>
                <a href="?slug=<?= $slug_url ?>&page=suporte" class="nav-link <?= $page === 'suporte' ? 'active' : '' ?>">Suporte</a>
            </nav>
        </div>
        <div class="nav-actions" id="topbar-auth-area">
            <a href="?slug=<?= $slug_url ?>&page=login" class="btn btn-stroke">
                <span>Iniciar sessão</span>
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none"><path d="M3.23773 19.5C4.56314 17.2892 7.46801 15.7762 12 15.7762C16.532 15.7762 19.4369 17.2892 20.7623 19.5M15.6 8.1C15.6 10.0882 13.9882 11.7 12 11.7C10.0118 11.7 8.40001 10.0882 8.40001 8.1C8.40001 6.11177 10.0118 4.5 12 4.5C13.9882 4.5 15.6 6.11177 15.6 8.1Z" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>
            </a>
            <a href="?slug=<?= $slug_url ?>&page=cadastro" class="btn btn-dark">
                <span>Registar-se</span>
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none"><path d="M3.23773 19.5C4.56314 17.2892 7.46801 15.7762 12 15.7762C16.532 15.7762 19.4369 17.2892 20.7623 19.5M15.6 8.1C15.6 10.0882 13.9882 11.7 12 11.7C10.0118 11.7 8.40001 10.0882 8.40001 8.1C8.40001 6.11177 10.0118 4.5 12 4.5C13.9882 4.5 15.6 6.11177 15.6 8.1Z" stroke="white" stroke-width="2" stroke-linecap="round"/></svg>
            </a>
        </div>
    </div>
</header>
<?php endif; ?>

<main class="main-wrap">

<?php if (!$slug || !$revenda): ?>

<div class="container-narrow">
    <div class="card" style="text-align:center; padding: 48px 28px;">
        <h1 style="font-size:1.7rem; font-weight:700; margin-bottom:10px;">Painel de Assinaturas Compartilhadas</h1>
        <p style="color:var(--ink-sec);">
            Acesse pelo link oficial da sua revenda informando <strong>?slug=sua_revenda</strong> na URL para visualizar os planos e realizar sua assinatura.
        </p>
    </div>
</div>

<?php elseif ($page === 'login'): ?>

<div class="container-narrow" style="max-width:460px;">
    <div class="card animate-fade-up" style="padding:34px;">
        <h1 style="font-size:1.6rem;font-weight:700;margin-bottom:6px;">Iniciar sessão</h1>
        <p style="font-size:0.9rem;color:var(--ink-sec);margin-bottom:22px;">Acesse as suas assinaturas compartilhadas ou assine novos planos.</p>
        <label class="filter-label" for="username">Usuário</label>
        <input type="text" id="username" class="input" placeholder="Seu usuário" autocomplete="username" style="margin-bottom:14px;">
        <label class="filter-label" for="senha">Senha</label>
        <input type="password" id="senha" class="input" placeholder="Sua senha" autocomplete="current-password" onkeydown="if(event.key==='Enter')fazerLogin()">
        <button type="button" class="btn btn-coral btn-lg btn-block" style="margin-top:20px;" onclick="fazerLogin()">Iniciar sessão</button>
        <div class="alert alert-error" id="login-alert"></div>
        <p style="text-align:center;margin-top:20px;font-size:0.875rem;color:var(--ink-sec);">
            Não tem conta? <a href="?slug=<?= $slug_url ?>&page=cadastro" style="font-weight:700;color:var(--coral);">Registar-se</a>
        </p>
    </div>
</div>

<?php elseif ($page === 'cadastro'): ?>

<div class="container-narrow" style="max-width:460px;">
    <div class="card animate-fade-up" style="padding:34px;">
        <h1 style="font-size:1.6rem;font-weight:700;margin-bottom:6px;">Criar a minha conta</h1>
        <p style="font-size:0.9rem;color:var(--ink-sec);margin-bottom:22px;">Registo rápido em menos de 1 minuto.</p>
        <label class="filter-label" for="username">Usuário</label>
        <input type="text" id="username" class="input" placeholder="Escolha um usuário" autocomplete="username" style="margin-bottom:14px;">
        <label class="filter-label" for="senha">Senha</label>
        <input type="password" id="senha" class="input" placeholder="Mínimo 4 caracteres" autocomplete="new-password" style="margin-bottom:14px;">
        <label class="filter-label" for="senha2">Confirmar senha</label>
        <input type="password" id="senha2" class="input" placeholder="Digite a senha novamente" autocomplete="new-password" onkeydown="if(event.key==='Enter')fazerCadastro()">
        <button type="button" class="btn btn-coral btn-lg btn-block" style="margin-top:20px;" onclick="fazerCadastro()">Criar Conta</button>
        <div class="alert alert-error" id="cadastro-alert"></div>
        <p style="text-align:center;margin-top:20px;font-size:0.875rem;color:var(--ink-sec);">
            Já tem conta? <a href="?slug=<?= $slug_url ?>&page=login" style="font-weight:700;color:var(--coral);">Iniciar sessão</a>
        </p>
    </div>
</div>

<?php elseif ($page === 'marketplace'): ?>

<div class="container">
    <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:16px;margin-bottom:26px;" class="animate-fade-up">
        <div>
            <h1 style="font-size:1.85rem;font-weight:700;letter-spacing:-0.02em;">Marketplace de Assinaturas</h1>
            <p style="color:var(--ink-sec);font-size:0.92rem;">Escolha a sua vaga compartilhada · Ativação instantânea via PIX</p>
        </div>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
            <?php if (!empty($link_grupo) && $link_grupo !== '#'): ?>
                <a href="<?= esc($link_grupo) ?>" target="_blank" class="btn btn-emerald">Grupo oficial</a>
            <?php endif; ?>
            <a href="?slug=<?= $slug_url ?>&page=suporte" class="btn btn-stroke">Suporte Automático</a>
        </div>
    </div>

    <div class="mkt-layout">
        <aside class="mkt-sidebar">
            <label class="filter-label" for="mkt-search">Buscar serviço</label>
            <input type="text" id="mkt-search" class="input" placeholder="Netflix, HBO, Prime..." oninput="filtrarMarketplace()">

            <div style="margin-top:18px;padding-top:14px;border-top:1px solid var(--border);">
                <span class="filter-label">Categorias</span>
                <div class="cat-list">
                    <button type="button" class="cat-btn active" data-cat="all" onclick="selecionarCategoria(this)">Todos os serviços</button>
                    <button type="button" class="cat-btn" data-cat="streaming" onclick="selecionarCategoria(this)">Filmes &amp; Séries</button>
                    <button type="button" class="cat-btn" data-cat="animes" onclick="selecionarCategoria(this)">Animes</button>
                    <button type="button" class="cat-btn" data-cat="tv" onclick="selecionarCategoria(this)">TV &amp; Esportes</button>
                    <button type="button" class="cat-btn" data-cat="available" onclick="selecionarCategoria(this)">Disponíveis agora</button>
                </div>
            </div>

            <div style="margin-top:18px;padding-top:14px;border-top:1px solid var(--border);">
                <label class="filter-label" for="mkt-sort">Ordenar por</label>
                <select id="mkt-sort" class="select" onchange="filtrarMarketplace()">
                    <option value="featured">Destaques</option>
                    <option value="price-asc">Menor preço</option>
                    <option value="price-desc">Maior preço</option>
                    <option value="stock-desc">Mais vagas</option>
                </select>
            </div>
        </aside>

        <div>
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;">
                <span id="mkt-count" style="font-size:0.82rem;color:var(--ink-muted);" class="tabular-nums"><?= count($produtos) ?> ofertas</span>
            </div>
            <div class="mkt-grid" id="mkt-grid">
                <?php if (empty($produtos)): ?>
                    <div class="card" style="grid-column:1/-1;text-align:center;color:var(--ink-muted);">Nenhum produto disponível no momento.</div>
                <?php else: ?>
                    <?php foreach ($produtos as $idx => $p): ?>
                        <?php
                        $p_id = (string)($p['id'] ?? '');
                        $meta = servico_meta($p_id);
                        $preco_num = (float)($p['preco'] ?? 0);
                        $est_info = $estoque_todos[$p_id] ?? null;
                        $est_qtd  = $est_info['quantidade'] ?? -1;
                        $est_disp = $est_info['disponivel'] ?? true;
                        $esgotado = ($est_info !== null && (!$est_disp || $est_qtd === 0));
                        ?>
                        <article class="sub-card animate-fade-up <?= $esgotado ? 'esgotado' : '' ?>"
                                 style="animation-delay: <?= min($idx * 50, 300) ?>ms;"
                                 data-pid="<?= esc($p_id) ?>"
                                 data-nome="<?= esc(strtolower($p['nome'] ?? '')) ?>"
                                 data-cat="<?= esc($meta['cat']) ?>"
                                 data-avail="<?= $esgotado ? '0' : '1' ?>"
                                 data-price="<?= number_format($preco_num, 2, '.', '') ?>"
                                 data-stock="<?= (int)$est_qtd ?>">
                            <div class="sub-head" style="background:<?= esc($meta['card_bg']) ?>;">
                                <div class="card-glow" style="background:<?= esc($meta['card_glow']) ?>;"></div>
                                <div class="sub-head-top">
                                    <span class="sub-pill"><?= esc($meta['cat_label']) ?></span>
                                    <?php if ($esgotado): ?>
                                        <span class="sub-stock-pill out">Esgotado</span>
                                    <?php elseif ($est_qtd > 0): ?>
                                        <span class="sub-stock-pill"><?= (int)$est_qtd ?> <?= $est_qtd === 1 ? 'vaga' : 'vagas' ?></span>
                                    <?php else: ?>
                                        <span class="sub-stock-pill">Disponível</span>
                                    <?php endif; ?>
                                </div>
                                <h2 style="position:relative;z-index:2;font-size:1.12rem;font-weight:700;"><?= esc($p['nome'] ?? '') ?></h2>
                                <div style="position:relative;z-index:2;font-size:0.78rem;opacity:0.88;margin-top:3px;"><?= esc($meta['modo']) ?></div>
                            </div>
                            <div class="sub-body">
                                <div class="sub-footer">
                                    <div>
                                        <span class="offer-price-val"><?= esc($p['preco_formatado'] ?? '') ?></span>
                                        <span class="offer-price-unit">/mês</span>
                                    </div>
                                    <?php if ($esgotado): ?>
                                        <span class="btn btn-soft" style="opacity:0.6;cursor:not-allowed;">Esgotado</span>
                                    <?php else: ?>
                                        <a href="?slug=<?= $slug_url ?>&page=produto&pid=<?= urlencode($p_id) ?>" class="btn btn-dark" onclick="return verificarAntesDeJuntar(event, '<?= esc($p_id) ?>', this)">Juntar-se</a>
                                    <?php endif; ?>
                                </div>
                            </div>
                        </article>
                    <?php endforeach; ?>
                <?php endif; ?>
            </div>
        </div>
    </div>
</div>

<?php elseif ($page === 'produto' && $produto_atual): ?>

<?php
$p_id = (string)$produto_atual['id'];
$is_netflix_prod = str_starts_with(strtolower($p_id), 'netflix');
$meta = servico_meta($p_id);
$est_qtd  = $estoque_info['quantidade'] ?? -1;
$est_disp = $estoque_info['disponivel'] ?? true;
$esgotado = (!$est_disp || $est_qtd === 0);
$perfis_donos = [
    ['name' => 'Lucas Martins', 'since' => '12 de março de 2026', 'score' => 50, 'bg' => '#FFE5EA', 'fg' => '#9F1239', 'avatar' => 'assets/avatars/anime_1.jpg'],
    ['name' => 'Mariana Silva', 'since' => '04 de janeiro de 2026', 'score' => 50, 'bg' => '#EBE7FF', 'fg' => '#5B21B6', 'avatar' => 'assets/avatars/anime_2.jpg'],
    ['name' => 'Rafael Oliveira', 'since' => '22 de agosto de 2026', 'score' => 49, 'bg' => '#DFF4FF', 'fg' => '#075985', 'avatar' => 'assets/avatars/anime_3.jpg'],
    ['name' => 'Camila Pereira', 'since' => '09 de novembro de 2026', 'score' => 50, 'bg' => '#E2FCEB', 'fg' => '#166534', 'avatar' => 'assets/avatars/anime_4.jpg'],
    ['name' => 'Caio Santana', 'since' => '16 de junho de 2026', 'score' => 50, 'bg' => '#E2E8F0', 'fg' => '#1E293B', 'avatar' => null],
    ['name' => 'Bruno Costa', 'since' => '18 de fevereiro de 2026', 'score' => 50, 'bg' => '#FEF3C7', 'fg' => '#92400E', 'avatar' => 'assets/avatars/anime_5.jpg'],
    ['name' => 'Juliana Ribeiro', 'since' => '27 de abril de 2026', 'score' => 49, 'bg' => '#FCE7F3', 'fg' => '#9D174D', 'avatar' => 'assets/avatars/anime_6.jpg'],
    ['name' => 'Renata Azevedo', 'since' => '14 de julho de 2026', 'score' => 50, 'bg' => '#FFE4E6', 'fg' => '#9F1239', 'avatar' => null],
    ['name' => 'Matheus Almeida', 'since' => '03 de maio de 2026', 'score' => 50, 'bg' => '#E0E7FF', 'fg' => '#3730A3', 'avatar' => 'assets/avatars/anime_7.jpg'],
    ['name' => 'Fernanda Lima', 'since' => '19 de janeiro de 2026', 'score' => 50, 'bg' => '#D1FAE5', 'fg' => '#065F46', 'avatar' => 'assets/avatars/anime_8.jpg'],
    ['name' => 'Gabriel Teixeira', 'since' => '30 de setembro de 2026', 'score' => 50, 'bg' => '#DCFCE7', 'fg' => '#166534', 'avatar' => 'assets/avatars/anime_9.jpg'],
    ['name' => 'Larissa Barbosa', 'since' => '11 de outubro de 2026', 'score' => 49, 'bg' => '#F3E8FF', 'fg' => '#6B21A8', 'avatar' => 'assets/avatars/anime_13.jpg'],
    ['name' => 'Daniel Pereira', 'since' => '05 de janeiro de 2026', 'score' => 50, 'bg' => '#E0E7FF', 'fg' => '#312E81', 'avatar' => null],
    ['name' => 'Rodrigo Vieira', 'since' => '25 de março de 2026', 'score' => 50, 'bg' => '#FFEDD5', 'fg' => '#9A3412', 'avatar' => 'assets/avatars/anime_10.jpg'],
    ['name' => 'Beatriz Ferreira', 'since' => '08 de abril de 2026', 'score' => 50, 'bg' => '#FCE7F3', 'fg' => '#9D174D', 'avatar' => 'assets/avatars/anime_14.jpg'],
    ['name' => 'Amanda Gomes', 'since' => '21 de maio de 2026', 'score' => 49, 'bg' => '#DCFCE7', 'fg' => '#14532D', 'avatar' => null],
    ['name' => 'Thiago Nascimento', 'since' => '15 de fevereiro de 2026', 'score' => 50, 'bg' => '#E0F2FE', 'fg' => '#0369A1', 'avatar' => 'assets/avatars/anime_11.jpg'],
    ['name' => 'Patrícia Cardoso', 'since' => '02 de agosto de 2026', 'score' => 50, 'bg' => '#E0F2FE', 'fg' => '#075985', 'avatar' => 'assets/avatars/anime_15.jpg'],
    ['name' => 'Felipe Duarte', 'since' => '17 de novembro de 2026', 'score' => 50, 'bg' => '#FEF9C3', 'fg' => '#854D0E', 'avatar' => 'assets/avatars/anime_12.jpg'],
    ['name' => 'Carolina Mendes', 'since' => '29 de junho de 2026', 'score' => 50, 'bg' => '#FFE4E6', 'fg' => '#BE123C', 'avatar' => 'assets/avatars/anime_16.jpg'],
    ['name' => 'Leandro Farias', 'since' => '10 de janeiro de 2026', 'score' => 49, 'bg' => '#FEF3C7', 'fg' => '#92400E', 'avatar' => null],
    ['name' => 'Gustavo Henrique', 'since' => '24 de julho de 2026', 'score' => 50, 'bg' => '#D1FAE5', 'fg' => '#065F46', 'avatar' => 'assets/avatars/anime_17.jpg'],
    ['name' => 'Vanessa Carvalho', 'since' => '06 de março de 2026', 'score' => 50, 'bg' => '#FEF3C7', 'fg' => '#78350F', 'avatar' => 'assets/avatars/anime_18.jpg'],
    ['name' => 'Bianca Guimarães', 'since' => '13 de outubro de 2026', 'score' => 50, 'bg' => '#E2E8F0', 'fg' => '#0F172A', 'avatar' => null],
    ['name' => 'Diego Rocha', 'since' => '20 de abril de 2026', 'score' => 49, 'bg' => '#E0E7FF', 'fg' => '#3730A3', 'avatar' => 'assets/avatars/anime_19.jpg'],
    ['name' => 'Natália Pinto', 'since' => '07 de setembro de 2026', 'score' => 50, 'bg' => '#FFE5EA', 'fg' => '#9F1239', 'avatar' => 'assets/avatars/anime_20.jpg'],
    ['name' => 'Marcelo Siqueira', 'since' => '18 de maio de 2026', 'score' => 50, 'bg' => '#E0E7FF', 'fg' => '#3730A3', 'avatar' => null],
    ['name' => 'Tatiane Campos', 'since' => '01 de junho de 2026', 'score' => 50, 'bg' => '#DCFCE7', 'fg' => '#166534', 'avatar' => null],
];
$dono_perfil = $perfis_donos[array_rand($perfis_donos)];
$dono_partes = preg_split('/\s+/', trim((string)$dono_perfil['name']));
$dono_iniciais = count($dono_partes) <= 1
    ? strtoupper(substr($dono_partes[0] ?? '', 0, 2))
    : strtoupper(($dono_partes[0][0] ?? '') . ($dono_partes[count($dono_partes) - 1][0] ?? ''));
?>
<div class="container">
    <a href="?slug=<?= $slug_url ?>&page=marketplace" style="display:inline-block;margin-bottom:20px;font-weight:600;color:var(--ink-sec);font-size:0.9rem;">← Voltar ao Marketplace</a>

    <div class="pdp-grid">
        <div>
            <div class="card animate-fade-up">
                <!-- Spliiit Juntar-se & Owner Strip -->
                <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:14px;padding-bottom:18px;border-bottom:1px solid var(--border);">
                    <div style="display:flex;align-items:center;gap:12px;">
                        <div class="avatar-ring-wrap">
                            <svg class="avatar-ring-svg" viewBox="0 0 56 56" aria-hidden="true">
                                <circle cx="28" cy="28" r="25" fill="none" stroke="#EFEFF4" stroke-width="3" />
                                <circle cx="28" cy="28" r="25" fill="none" stroke="#FF5B69" stroke-width="3" stroke-linecap="round" stroke-dasharray="62 96" class="animate-avatar-ring" />
                            </svg>
                            <?php if (!empty($dono_perfil['avatar'])): ?>
                                <img src="<?= esc($dono_perfil['avatar']) ?>" alt="<?= esc($dono_perfil['name']) ?>" style="width:100%;height:100%;border-radius:999px;object-fit:cover;display:block;box-shadow:0 2px 8px rgba(46,40,38,0.10);" onerror="this.style.display='none';this.nextElementSibling.style.display='flex';">
                                <div style="display:none;width:100%;height:100%;border-radius:999px;background:<?= esc($dono_perfil['bg']) ?>;color:<?= esc($dono_perfil['fg']) ?>;align-items:center;justify-content:center;font-weight:700;font-size:0.875rem;letter-spacing:-0.02em;user-select:none;"><?= esc($dono_iniciais) ?></div>
                            <?php else: ?>
                                <div style="width:100%;height:100%;border-radius:999px;background:<?= esc($dono_perfil['bg']) ?>;color:<?= esc($dono_perfil['fg']) ?>;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:0.875rem;letter-spacing:-0.02em;user-select:none;" aria-label="<?= esc($dono_perfil['name']) ?>"><?= esc($dono_iniciais) ?></div>
                            <?php endif; ?>
                        </div>
                        <div>
                            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                                <span style="padding:2px 9px;border-radius:999px;background:#FFF0F2;color:var(--coral);font-size:0.7rem;font-weight:700;">Juntar-se</span>
                                <strong style="font-size:0.98rem;color:var(--ink);"><?= esc($dono_perfil['name']) ?></strong>
                            </div>
                            <div style="font-size:0.78rem;color:var(--ink-muted);margin-top:2px;">Na <?= esc($revenda['nome']) ?> desde <?= esc($dono_perfil['since']) ?></div>
                        </div>
                    </div>
                    <div style="display:inline-flex;align-items:center;gap:6px;padding:5px 11px;border-radius:999px;background:var(--verde-soft);border:1px solid #A7F3D0;color:#065F46;font-family:'JetBrains Mono',monospace;font-size:0.82rem;font-weight:700;">
                        <span>★ <?= (int)$dono_perfil['score'] ?></span>
                    </div>
                </div>

                <!-- Service Identity & Disclaimer -->
                <div style="padding:20px 0;border-bottom:1px solid var(--border);">
                    <div style="display:flex;align-items:center;gap:16px;">
                        <?= brand_box_html($p_id, (string)$produto_atual['nome'], $MAPA_IMAGENS) ?>
                        <div>
                            <div style="font-size:0.78rem;color:var(--ink-muted);font-weight:600;"><?= esc($meta['cat_label']) ?></div>
                            <h1 style="font-size:1.65rem;font-weight:700;margin-top:2px;"><?= esc($produto_atual['nome']) ?></h1>
                        </div>
                    </div>

                    <p style="font-size:0.78rem;color:var(--ink-muted);line-height:1.55;margin-top:14px;">
                        A <?= esc($revenda['nome']) ?> não é afiliada, parceira nem mandatada pelo fornecedor deste serviço. Consulta as condições gerais de utilização do respetivo fornecedor.
                    </p>

                    <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:14px;">
                        <span style="display:inline-flex;align-items:center;gap:6px;padding:6px 11px;border-radius:11px;background:var(--surface-card);border:1px solid var(--border-strong);font-size:0.78rem;font-weight:600;color:var(--ink);">
                            <?= $is_netflix_prod ? 'Por link de convite (PHONE / TV)' : 'Por link de convite / Código TV' ?>
                        </span>
                        <span style="display:inline-flex;align-items:center;gap:6px;padding:6px 11px;border-radius:11px;background:var(--verde-soft);border:1px solid #A7F3D0;font-size:0.78rem;font-weight:700;color:#008C5E;">
                            ⚡ Aceitação instantânea
                        </span>
                    </div>
                </div>

                <!-- A ter em conta -->
                <div style="margin:20px 0;padding:16px 18px;border-radius:18px;background:var(--bg-soft);border:1px solid var(--border);">
                    <div style="font-weight:700;font-size:0.9rem;color:var(--ink);margin-bottom:6px;">A ter em conta:</div>
                    <?php if ($is_netflix_prod): ?>
                        <p style="font-size:0.84rem;color:var(--ink-sec);margin-bottom:10px;line-height:1.5;">
                            É necessário utilizar os links exclusivos de ativação (PHONE para celular ou TV para Smart TV) após a confirmação do pagamento.
                        </p>
                        <div style="font-size:0.84rem;color:#065F46;font-weight:600;margin-bottom:5px;">✅ Smart TV, box Internet, celular (Android/iPhone) e tablet.</div>
                        <div style="font-size:0.84rem;color:#991B1B;font-weight:600;">❌ Criar perfis extras, alterar e-mail ou modificar a senha da conta.</div>
                    <?php else: ?>
                        <p style="font-size:0.84rem;color:var(--ink-sec);margin-bottom:10px;line-height:1.5;">
                            É necessário utilizar um dispositivo que possa ser ativado através do código TV.
                        </p>
                        <div style="font-size:0.84rem;color:#065F46;font-weight:600;margin-bottom:5px;">✅ Smart TV, box Internet, leitores multimédia e consolas.</div>
                        <div style="font-size:0.84rem;color:#991B1B;font-weight:600;">❌ Computador, smartphone e tablet.</div>
                    <?php endif; ?>
                </div>

                <div style="padding-top:4px;">
                    <h2 style="font-size:1.1rem;font-weight:700;">Como funciona a ativação</h2>
                    <p style="font-size:0.9rem;color:var(--ink-sec);margin-top:4px;">
                        Confira os detalhes antes de finalizar. Após a ativação não há reembolso.
                    </p>

                    <?php if ($is_netflix_prod): ?>
                    <div class="step-grid">
                        <div class="step-box">
                            <div style="font-weight:700;font-size:0.95rem;margin-bottom:6px;">No Celular (Link PHONE)</div>
                            <div class="step-row"><span class="step-num">01</span><span>Desinstale e reinstale o app Netflix (não abra ainda).</span></div>
                            <div class="step-row"><span class="step-num">02</span><span>Após pagar, copie o link <strong>PHONE</strong> exibido no site.</span></div>
                            <div class="step-row"><span class="step-num">03</span><span>Cole no Chrome (Android) ou Safari (iPhone).</span></div>
                            <div class="step-row"><span class="step-num">04</span><span>Toque em Abrir app e aguarde carregar.</span></div>
                        </div>
                        <div class="step-box">
                            <div style="font-weight:700;font-size:0.95rem;margin-bottom:6px;">Na Smart TV (Link TV)</div>
                            <div class="step-row"><span class="step-num">01</span><span>Após pagar, abra o link <strong>TV</strong> exibido aqui no site.</span></div>
                            <div class="step-row"><span class="step-num">02</span><span>Aguarde o carregamento da página de pareamento.</span></div>
                            <div class="step-row"><span class="step-num">03</span><span>Digite o código de 6 dígitos exibido na sua Smart TV.</span></div>
                            <div class="step-row"><span class="step-num">04</span><span>Sua TV será conectada automaticamente.</span></div>
                        </div>
                    </div>
                    <?php else: ?>
                    <div class="step-box" style="margin-top:16px;">
                        <div style="font-weight:700;font-size:0.95rem;margin-bottom:6px;">Ativação por código de 6 dígitos na TV</div>
                        <div class="step-row"><span class="step-num">01</span><span>Gere e pague o PIX na próxima etapa.</span></div>
                        <div class="step-row"><span class="step-num">02</span><span>Abra o aplicativo na sua TV e selecione <strong>Entrar com código</strong>.</span></div>
                        <div class="step-row"><span class="step-num">03</span><span>Digite o código de 6 dígitos exibido na TV no checkout.</span></div>
                        <div class="step-row"><span class="step-num">04</span><span>Clique em <strong>Já Paguei</strong> para ativar na hora.</span></div>
                    </div>
                    <?php endif; ?>

                    <div style="margin-top:20px;padding:14px 16px;border-radius:14px;background:var(--amber-soft);border:1px solid #FDE68A;font-size:0.85rem;color:#78350F;">
                        <strong>Regras do grupo:</strong> Não crie perfis adicionais, não altere e-mail e não modifique a senha da conta.
                    </div>
                </div>
            </div>

            <?php if ($video_compra_ok): ?>
            <div class="card" style="margin-top:20px;">
                <h3 style="font-size:1rem;font-weight:700;margin-bottom:12px;">Vídeo demonstrativo</h3>
                <video controls playsinline preload="metadata" <?= file_exists(__DIR__ . '/' . $thumb_compra) ? 'poster="' . esc($thumb_compra) . '"' : '' ?> style="width:100%;border-radius:14px;background:#000;">
                    <source src="<?= esc($video_compra) ?>" type="video/mp4">
                </video>
            </div>
            <?php endif; ?>
        </div>

        <aside class="pdp-sticky">
            <div class="card">
                <div style="display:flex;justify-content:space-between;align-items:baseline;padding-bottom:14px;border-bottom:1px solid var(--border);">
                    <div>
                        <span style="font-size:0.78rem;color:var(--ink-muted);display:block;">Valor da vaga</span>
                        <span class="font-mono" style="font-size:1.95rem;font-weight:700;"><?= esc($produto_atual['preco_formatado']) ?></span>
                        <span style="font-size:0.8rem;color:var(--ink-muted);">/ 30 dias</span>
                    </div>
                    <div style="font-size:0.82rem;" id="pdp-stock-badge">
                        <?php if ($est_qtd === -1): ?>
                            <span style="color:var(--verde);font-weight:700;">Em estoque</span>
                        <?php elseif ($esgotado): ?>
                            <span style="color:var(--vermelho);font-weight:700;">Esgotado</span>
                        <?php elseif ($est_qtd <= 3): ?>
                            <span style="color:var(--amber);font-weight:700;">Últimas <?= (int)$est_qtd ?> vagas</span>
                        <?php else: ?>
                            <span style="color:var(--verde);font-weight:700;"><?= (int)$est_qtd ?> vagas disponíveis</span>
                        <?php endif; ?>
                    </div>
                </div>

                <ul style="list-style:none;margin:18px 0;font-size:0.88rem;color:var(--ink-sec);display:flex;flex-direction:column;gap:8px;">
                    <li>✓ Ativação imediata após pagamento PIX</li>
                    <li>✓ Garantia integral de 30 dias</li>
                    <li>✓ Suporte automático via ID da compra</li>
                    <li style="color:#92400E;font-weight:600;">⚠ Atenção: algumas contas podem ter filas</li>
                </ul>

                <button type="button" id="pdp-buy-btn" class="btn btn-coral btn-lg btn-block" onclick="iniciarCompra('<?= esc($p_id) ?>', event)" <?= $esgotado ? 'disabled' : '' ?>>
                    <?= $esgotado ? 'Vagas esgotadas' : 'Assinar vaga via PIX' ?>
                </button>

                <div style="margin-top:16px;padding-top:14px;border-top:1px solid var(--border);display:flex;align-items:center;gap:8px;font-size:0.78rem;color:var(--ink-muted);">
                    <span>Plano compartilhado por <strong style="color:var(--ink);"><?= esc($dono_perfil['name']) ?></strong></span>
                </div>
            </div>
        </aside>
    </div>
</div>

<?php elseif ($page === 'pagamento'): ?>

<div class="container-narrow">
    <div id="pag-content"><div class="loading"><div class="spinner"></div>Carregando pagamento...</div></div>
</div>

<?php elseif ($page === 'sucesso'): ?>

<div class="container-narrow">
    <div id="sucesso-content"><div class="loading"><div class="spinner"></div>Carregando ativação...</div></div>
</div>

<?php elseif ($page === 'minhas-contas'): ?>

<div class="container-narrow" style="max-width:860px;">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:16px;margin-bottom:24px;flex-wrap:wrap;">
        <div>
            <h1 style="font-size:1.7rem;font-weight:700;">Minhas Compras</h1>
            <p style="color:var(--ink-sec);font-size:0.92rem;">As suas assinaturas ativas, garantia e links de acesso.</p>
        </div>
        <a href="?slug=<?= $slug_url ?>&page=marketplace" class="btn btn-coral">Explorar Marketplace</a>
    </div>
    <div id="minhas-contas-content"><div class="loading"><div class="spinner"></div>Carregando compras...</div></div>
</div>

<?php elseif ($page === 'suporte'): ?>

<div class="container-narrow">
    <a href="?slug=<?= $slug_url ?>&page=marketplace" style="display:inline-block;margin-bottom:18px;font-weight:600;color:var(--ink-sec);font-size:0.9rem;">← Voltar ao Marketplace</a>
    <div class="card" style="padding:28px;">
        <h1 style="font-size:1.6rem;font-weight:700;">Suporte Automático</h1>
        <p style="color:var(--ink-sec);font-size:0.92rem;margin-top:4px;margin-bottom:18px;">Consulte o status ou reative a sua conta informando a ID da compra.</p>
        <?php if ($video_suporte_ok): ?>
        <div style="margin:18px 0;">
            <video controls playsinline preload="metadata" <?= file_exists(__DIR__ . '/' . $thumb_suporte) ? 'poster="' . esc($thumb_suporte) . '"' : '' ?> style="width:100%;border-radius:14px;background:#000;">
                <source src="<?= esc($video_suporte) ?>" type="video/mp4">
            </video>
        </div>
        <?php endif; ?>
        <label class="filter-label" for="sup-uid">ID da compra</label>
        <input type="text" id="sup-uid" class="input font-mono" placeholder="Ex: c50ee8c18a758" autocomplete="off" spellcheck="false" value="<?= esc($uid ?? '') ?>" style="margin-bottom:14px;">

        <label class="filter-label" for="sup-codigo">Novo código da TV (deixe em branco se for Netflix)</label>
        <input type="text" id="sup-codigo" class="codigo-input" maxlength="6" placeholder="000000" autocomplete="off"
               oninput="this.value = this.value.replace(/[^a-zA-Z0-9]/g, '').toUpperCase()">

        <button type="button" class="btn btn-coral btn-lg btn-block" id="sup-btn" style="margin-top:18px;" onclick="consultarContaAuto()">Consultar Conta</button>
        <div class="alert" id="sup-alert"></div>
    </div>
    <div id="sup-resultado" style="margin-top:20px;"></div>
</div>

<?php else: ?>
<!-- LANDING PAGE ESTILO SPLIIIT.COM/PT (IDÊNTICA COM ANIMAÇÕES E FONTES ROBOTO) -->
<section class="hero-spliiit animate-fade-up">
    <h1 class="hero-h1">Partilhe o custo de</h1>
    <div class="words-window">
        <div class="words-track">
            <?php foreach ($roller_words as $w): ?>
                <div class="words-item"><?= esc($w) ?></div>
            <?php endforeach; ?>
        </div>
        <div class="words-fade-top"></div>
        <div class="words-fade-bot"></div>
    </div>

    <p class="hero-sub">
        Poupe nas suas assinaturas integrando a maior comunidade de co-assinatura em <?= esc($revenda['nome']) ?> com ativação via PIX.
    </p>

    <!-- 5 Avatares Flutuantes Animados (estilo moderno) -->
    <div class="avatars-row">
        <div class="avatar-squircle" style="background:#FFE5EA;animation-delay:0s;" title="Leitura & Séries">
            <img src="assets/avatars/anime_1.jpg" alt="Leitura & Séries" loading="lazy">
        </div>
        <div class="avatar-squircle" style="background:#EBE7FF;animation-delay:0.35s;" title="Música & Cinema">
            <img src="assets/avatars/anime_2.jpg" alt="Música & Cinema" loading="lazy">
        </div>
        <div class="avatar-squircle" style="background:#DFF4FF;animation-delay:0.7s;" title="Educação & Cultura">
            <img src="assets/avatars/anime_3.jpg" alt="Educação & Cultura" loading="lazy">
        </div>
        <div class="avatar-squircle" style="background:#E2FCEB;animation-delay:1.05s;" title="Streaming & TV">
            <img src="assets/avatars/anime_4.jpg" alt="Streaming & TV" loading="lazy">
        </div>
        <div class="avatar-squircle" style="background:#FFF2D6;animation-delay:1.4s;" title="Jogos & 4K">
            <img src="assets/avatars/anime_6.jpg" alt="Jogos & 4K" loading="lazy">
        </div>
    </div>

    <div class="hero-cta-row">
        <a href="?slug=<?= $slug_url ?>&page=marketplace" class="btn btn-coral btn-lg">
            <span>Explorar assinaturas</span>
            <svg width="13" height="13" viewBox="0 0 12 12" fill="none"><path d="M6.83333 1.625L11 6M11 6L6.83333 10.375M11 6L1 6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
        </a>
        <a href="?slug=<?= $slug_url ?>&page=login" class="btn btn-stroke btn-lg">Iniciar sessão</a>
    </div>

    <div class="trust-strip">
        <span>Veja as nossas avaliações</span>
        <span class="tp-stars">
            <span class="tp-star">★</span><span class="tp-star">★</span><span class="tp-star">★</span><span class="tp-star">★</span><span class="tp-star">★</span>
        </span>
        <strong style="color:var(--ink);" class="tabular-nums">4.6 / 5</strong>
        <span style="color:var(--ink-muted);">· Garantia de 30 dias</span>
    </div>

    <div class="store-row">
        <a href="?slug=<?= $slug_url ?>&page=marketplace" class="store-badge" aria-label="Explorar loja na App Store">
            <svg width="20" height="24" viewBox="0 0 384 512" fill="currentColor"><path d="M318.7 268.7c-.2-36.7 16.4-64.4 50-84.8-18.8-26.9-47.2-41.7-84.7-44.6-35.5-2.8-74.3 20.7-88.5 20.7-15 0-49.4-19.7-76.4-19.7C63.3 141.2 4 184.8 4 273.5q0 39.3 14.4 81.2c12.8 36.7 59 126.7 107.2 125.2 25.2-.6 43-17.9 75.8-17.9 31.8 0 48.3 17.9 76.4 17.9 48.6-.7 90.4-82.5 102.6-119.3-65.2-30.7-61.7-90-61.7-91.9zm-56.6-164.2c27.3-32.4 24.8-61.9 24-72.5-24.1 1.4-52 16.4-67.9 34.9-17.5 19.8-27.8 44.3-25.6 71.9 26.1 2 49.9-11.4 69.5-34.3z"/></svg>
            <span style="text-align:left;line-height:1.15;">
                <span style="display:block;font-size:9px;opacity:0.8;">Disponível na</span>
                <strong style="display:block;font-size:14px;">App Store</strong>
            </span>
        </a>
        <a href="?slug=<?= $slug_url ?>&page=marketplace" class="store-badge" aria-label="Explorar loja no Google Play">
            <svg width="20" height="22" viewBox="0 0 24 24"><path d="M3.6 1.8c-.4.4-.6 1-.6 1.8v16.8c0 .8.2 1.4.6 1.8l.1.1 9.4-9.4v-.2L3.7 1.7l-.1.1z" fill="#00D2FF"/><path d="M16.2 15.1l-3.1-3.1v-.2l3.1-3.1.1.1 3.7 2.1c1.1.6 1.1 1.6 0 2.2l-3.7 2.1-.1-.1z" fill="#FFCE00"/><path d="M16.3 15l-3.2-3.1L3.6 21.4c.4.4 1 .4 1.8 0l10.9-6.4z" fill="#FF3A44"/><path d="M16.3 9L5.4 2.6c-.8-.4-1.4-.4-1.8 0l9.5 9.5L16.3 9z" fill="#00F076"/></svg>
            <span style="text-align:left;line-height:1.15;">
                <span style="display:block;font-size:9px;opacity:0.8;text-transform:uppercase;letter-spacing:0.04em;">Disponível no</span>
                <strong style="display:block;font-size:14px;">Google Play</strong>
            </span>
        </a>
    </div>
</section>

<!-- ARCHIPEL MARQUEE -->
<section class="archipel-wrap">
    <div class="archipel-box">
        <div style="z-index:2;">
            <h2 class="archipel-title">Mais assinaturas partilháveis para si</h2>
            <a href="?slug=<?= $slug_url ?>&page=marketplace" class="btn btn-white btn-lg">Ver todas as assinaturas</a>
        </div>
        <div class="marquee-viewport">
            <div class="marquee-fade-l"></div>
            <div class="marquee-fade-r"></div>
            <?php if (empty($marquee_items)): ?>
                <div style="color:rgba(255,255,255,0.7);padding:24px 0;">Catálogo sendo carregado...</div>
            <?php else: ?>
                <?php
                $marquee_avatars = [
                    'assets/avatars/anime_1.jpg',
                    'assets/avatars/anime_2.jpg',
                    'assets/avatars/anime_3.jpg',
                    'assets/avatars/anime_4.jpg',
                    'assets/avatars/anime_5.jpg',
                    'assets/avatars/anime_6.jpg',
                    'assets/avatars/anime_7.jpg',
                    'assets/avatars/anime_8.jpg',
                ];
                $m_total = count($marquee_avatars);
                ?>
                <div class="marquee-track">
                    <?php foreach ($marquee_items as $m_idx => $p): ?>
                        <?php
                        $p_id = (string)($p['id'] ?? '');
                        $meta = servico_meta($p_id);
                        ?>
                        <div class="card-offer">
                            <div class="upper-card-offer" style="background:<?= esc($meta['card_bg']) ?>;">
                                <div class="card-glow" style="background:<?= esc($meta['card_glow']) ?>;"></div>
                                <div class="stacked-circles">
                                    <?php for ($av_off = 0; $av_off < 3; $av_off++): ?>
                                        <span class="stacked-circle"><img src="<?= esc($marquee_avatars[($m_idx * 3 + $av_off) % $m_total]) ?>" alt="" loading="lazy"></span>
                                    <?php endfor; ?>
                                </div>
                                <p class="tool-abo-title"><?= esc($p['nome'] ?? '') ?></p>
                            </div>
                            <div class="bottom-card-offer">
                                <div class="offer-price-row">
                                    <span class="offer-price-val"><?= esc($p['preco_formatado'] ?? '') ?></span>
                                    <span class="offer-price-unit">/mês</span>
                                </div>
                                <a href="?slug=<?= $slug_url ?>&page=produto&pid=<?= urlencode($p_id) ?>" class="btn btn-dark btn-block" onclick="return verificarAntesDeJuntar(event, '<?= esc($p_id) ?>', this)">Juntar-se</a>
                            </div>
                        </div>
                    <?php endforeach; ?>
                </div>
            <?php endif; ?>
        </div>
    </div>
</section>

<!-- COMO É QUE FUNCIONA -->
<section class="section-pad" id="como-funciona">
    <div class="section-head-center">
        <h2 class="section-h2">Como é que funciona?</h2>
        <p class="section-desc">Juntamos proprietários de assinaturas com assinantes à procura de vagas disponíveis, garantindo a segurança das transações.</p>
    </div>

    <div class="ccm-grid">
        <div class="ccm-card">
            <div>
                <div class="ccm-kicker">Proprietários</div>
                <h3 class="ccm-title">Proponha as suas vagas</h3>
                <p style="font-weight:600;color:var(--ink-sec);">Asseguramos os pagamentos dos seus co-assinantes.</p>
            </div>
            <div style="width:100%;background:#fff;border:1px solid #E6E5EC;border-radius:22px;padding:18px 20px;box-shadow:0 8px 24px rgba(46,40,38,0.05);">
                <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;">
                    <div style="display:flex;align-items:center;gap:12px;">
                        <img src="assets/avatars/anime_5.jpg" alt="Proprietário da subscrição" loading="lazy" style="width:48px;height:48px;border-radius:999px;object-fit:cover;border:2px solid #FFE5EA;display:block;flex-shrink:0;">
                        <div>
                            <strong style="font-size:0.95rem;display:block;">Proprietário da subscrição</strong>
                            <span style="font-size:0.75rem;font-weight:700;color:var(--verde);">Pagamentos assegurados</span>
                        </div>
                    </div>
                    <span class="font-mono" style="background:var(--ink);color:#fff;padding:6px 12px;border-radius:12px;font-size:0.75rem;font-weight:700;flex-shrink:0;">PIX ✓</span>
                </div>
                <div style="margin-top:14px;padding-top:12px;border-top:1px solid #F1F0F5;display:flex;align-items:center;justify-content:space-between;gap:10px;">
                    <div style="display:flex;align-items:center;">
                        <img src="assets/avatars/anime_1.jpg" alt="" loading="lazy" style="width:32px;height:32px;border-radius:999px;object-fit:cover;border:2px solid #fff;">
                        <img src="assets/avatars/anime_2.jpg" alt="" loading="lazy" style="width:32px;height:32px;border-radius:999px;object-fit:cover;border:2px solid #fff;margin-left:-8px;">
                        <img src="assets/avatars/anime_4.jpg" alt="" loading="lazy" style="width:32px;height:32px;border-radius:999px;object-fit:cover;border:2px solid #fff;margin-left:-8px;">
                    </div>
                    <span style="font-size:0.75rem;font-weight:600;color:var(--ink-sec);" class="tabular-nums">3 co-assinantes ativos</span>
                </div>
            </div>
        </div>

        <div class="ccm-card">
            <div>
                <div class="ccm-kicker">Co-assinantes</div>
                <h3 class="ccm-title">Junte-se a uma assinatura</h3>
                <p style="font-weight:600;color:var(--ink-sec);">Aceda às assinaturas e desfrute sem fidelização.</p>
            </div>
            <div style="width:100%;background:#fff;border:1px solid #E6E5EC;border-radius:22px;padding:18px 20px;box-shadow:0 8px 24px rgba(46,40,38,0.05);">
                <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;">
                    <div style="display:flex;align-items:center;gap:12px;">
                        <img src="assets/avatars/anime_6.jpg" alt="Co-assinante de uma assinatura" loading="lazy" style="width:48px;height:48px;border-radius:999px;object-fit:cover;border:2px solid #DFF4FF;display:block;flex-shrink:0;">
                        <div>
                            <strong style="font-size:0.95rem;display:block;">Acesso imediato à assinatura</strong>
                            <span style="font-size:0.75rem;font-weight:700;color:var(--coral);">Sem fidelização</span>
                        </div>
                    </div>
                    <span class="font-mono" style="background:var(--coral-soft);color:var(--coral);padding:6px 12px;border-radius:12px;font-size:0.75rem;font-weight:700;flex-shrink:0;">30 DIAS</span>
                </div>
                <div style="margin-top:14px;padding-top:12px;border-top:1px solid #F1F0F5;display:flex;align-items:center;justify-content:space-between;gap:10px;">
                    <div style="display:flex;align-items:center;">
                        <img src="assets/avatars/anime_3.jpg" alt="" loading="lazy" style="width:32px;height:32px;border-radius:999px;object-fit:cover;border:2px solid #fff;">
                        <img src="assets/avatars/anime_7.jpg" alt="" loading="lazy" style="width:32px;height:32px;border-radius:999px;object-fit:cover;border:2px solid #fff;margin-left:-8px;">
                        <img src="assets/avatars/anime_8.jpg" alt="" loading="lazy" style="width:32px;height:32px;border-radius:999px;object-fit:cover;border:2px solid #fff;margin-left:-8px;">
                    </div>
                    <span style="font-size:0.75rem;font-weight:600;color:var(--ink-sec);">Ativação automática 24/7</span>
                </div>
            </div>
        </div>
    </div>

    <div style="text-align:center;">
        <button type="button" class="btn btn-dark btn-lg" onclick="abrirModalVideo()">
            <svg width="13" height="15" viewBox="0 0 16 20" fill="none"><path d="M13.9733 8.93735C15.3397 9.69884 15.3447 10.6568 13.9733 11.5177L3.37627 18.6645C2.04478 19.3751 1.14046 18.9556 1.04553 17.418L1.00057 2.45982C0.970588 1.04355 2.13721 0.643399 3.24887 1.32244L13.9733 8.93735Z" stroke="white" stroke-width="2"/></svg>
            <span>Ver o vídeo</span>
        </button>
    </div>
</section>

<!-- VARIEDADE DE ASSINATURAS -->
<section class="div-section">
    <div style="max-width:1140px;margin:0 auto;">
        <h2 class="section-h2" style="max-width:680px;">Uma variedade de assinaturas para todas as suas necessidades</h2>
    </div>
    <div class="div-grid">
        <a href="?slug=<?= $slug_url ?>&page=marketplace" class="div-card" style="background:#FFF1F3;">
            <div>
                <span class="div-tag" style="color:#E50914;">Filmes e séries</span>
                <h3 style="font-size:1.15rem;font-weight:700;margin-bottom:8px;">Netflix, Max, Prime Video...</h3>
                <p style="font-size:0.88rem;color:var(--ink-sec);">Assista a filmes, séries e lançamentos em HD e 4K.</p>
            </div>
            <span style="font-size:0.8rem;font-weight:700;margin-top:16px;">Explorar →</span>
        </a>
        <a href="?slug=<?= $slug_url ?>&page=marketplace" class="div-card" style="background:#FFF4EB;">
            <div>
                <span class="div-tag" style="color:#F47521;">Animes</span>
                <h3 style="font-size:1.15rem;font-weight:700;margin-bottom:8px;">Crunchyroll...</h3>
                <p style="font-size:0.88rem;color:var(--ink-sec);">Episódios simultâneos sem anúncios e em alta qualidade.</p>
            </div>
            <span style="font-size:0.8rem;font-weight:700;margin-top:16px;">Explorar →</span>
        </a>
        <a href="?slug=<?= $slug_url ?>&page=marketplace" class="div-card" style="background:#EEF4FF;">
            <div>
                <span class="div-tag" style="color:#0C2BB6;">TV &amp; Esportes</span>
                <h3 style="font-size:1.15rem;font-weight:700;margin-bottom:8px;">Claro TV+, Premiere...</h3>
                <p style="font-size:0.88rem;color:var(--ink-sec);">Canais ao vivo e transmissões esportivas na sua TV.</p>
            </div>
            <span style="font-size:0.8rem;font-weight:700;margin-top:16px;">Explorar →</span>
        </a>
        <a href="?slug=<?= $slug_url ?>&page=suporte" class="div-card" style="background:#ECFDF5;">
            <div>
                <span class="div-tag" style="color:#00B67A;">Suporte 24/7</span>
                <h3 style="font-size:1.15rem;font-weight:700;margin-bottom:8px;">Reativação Automática</h3>
                <p style="font-size:0.88rem;color:var(--ink-sec);">Consulte o status e reative na hora com a ID da compra.</p>
            </div>
            <span style="font-size:0.8rem;font-weight:700;margin-top:16px;">Abrir suporte →</span>
        </a>
    </div>
</section>

<!-- PERGUNTAS E RESPOSTAS -->
<section class="faq-wrap">
    <h2 class="section-h2">Perguntas e respostas</h2>
    <div class="faq-list">
        <div class="faq-item open">
            <button type="button" class="faq-btn" onclick="this.parentElement.classList.toggle('open')">
                <span>Porque é que as assinaturas são tão baratas?</span>
                <svg class="faq-chevron" width="18" height="18" viewBox="0 0 24 24" fill="none"><path d="M6 9l6 6 6-6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
            </button>
            <div class="faq-ans-grid"><div class="faq-ans-inner"><p>As assinaturas são mais baratas porque partilha o custo com outros utilizadores em grupos gerenciados. Em vez de pagar um plano inteiro sozinho, paga apenas pela sua vaga com a mesma qualidade e segurança.</p></div></div>
        </div>
        <div class="faq-item">
            <button type="button" class="faq-btn" onclick="this.parentElement.classList.toggle('open')">
                <span>Como funciona a ativação após o pagamento?</span>
                <svg class="faq-chevron" width="18" height="18" viewBox="0 0 24 24" fill="none"><path d="M6 9l6 6 6-6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
            </button>
            <div class="faq-ans-grid"><div class="faq-ans-inner"><p>Para Netflix você recebe links diretos (Celular e Smart TV). Para Max (HBO), Prime Video, Crunchyroll e Claro TV+, basta informar o código de 6 dígitos exibido na sua TV no checkout.</p></div></div>
        </div>
        <div class="faq-item">
            <button type="button" class="faq-btn" onclick="this.parentElement.classList.toggle('open')">
                <span>E se eu precisar reativar durante os 30 dias?</span>
                <svg class="faq-chevron" width="18" height="18" viewBox="0 0 24 24" fill="none"><path d="M6 9l6 6 6-6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
            </button>
            <div class="faq-ans-grid"><div class="faq-ans-inner"><p>Acesse a aba Suporte, informe a ID da sua compra (disponível também em Minhas Compras) e o sistema verifica e reativa automaticamente em segundos.</p></div></div>
        </div>
        <div class="faq-item">
            <button type="button" class="faq-btn" onclick="this.parentElement.classList.toggle('open')">
                <span>Posso criar perfis extras ou alterar a senha da conta?</span>
                <svg class="faq-chevron" width="18" height="18" viewBox="0 0 24 24" fill="none"><path d="M6 9l6 6 6-6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
            </button>
            <div class="faq-ans-grid"><div class="faq-ans-inner"><p>Não. Para preservar o grupo compartilhado, não é permitido criar perfis adicionais ou alterar e-mail e senha da conta.</p></div></div>
        </div>
    </div>
</section>

<!-- MODAL VÍDEO / GUIA -->
<div class="modal-backdrop" id="video-modal" onclick="if(event.target===this)fecharModalVideo()">
    <div class="modal-box">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;">
            <h3 style="font-size:1.25rem;font-weight:700;">Como funciona em 3 passos</h3>
            <button type="button" onclick="fecharModalVideo()" style="background:#F5F5F7;border:none;width:36px;height:36px;border-radius:50%;cursor:pointer;font-weight:700;">✕</button>
        </div>
        <?php if ($video_compra_ok): ?>
            <video id="modal-video-el" controls playsinline preload="metadata" <?= file_exists(__DIR__ . '/' . $thumb_compra) ? 'poster="' . esc($thumb_compra) . '"' : '' ?> style="width:100%;border-radius:14px;background:#000;margin-bottom:14px;">
                <source src="<?= esc($video_compra) ?>" type="video/mp4">
            </video>
        <?php endif; ?>
        <div style="display:flex;flex-direction:column;gap:10px;font-size:0.9rem;color:var(--ink-sec);">
            <div style="background:var(--surface-card);padding:12px 14px;border-radius:12px;"><strong style="color:var(--ink);">1. Escolha o plano:</strong> Clique em "Juntar-se" no Marketplace e gere o PIX.</div>
            <div style="background:var(--surface-card);padding:12px 14px;border-radius:12px;"><strong style="color:var(--ink);">2. Ative na hora:</strong> Receba links (Netflix) ou digite o código de 6 dígitos da TV.</div>
            <div style="background:var(--surface-card);padding:12px 14px;border-radius:12px;"><strong style="color:var(--ink);">3. Garantia total:</strong> Use o Suporte Automático sempre que precisar.</div>
        </div>
        <a href="?slug=<?= $slug_url ?>&page=marketplace" class="btn btn-coral btn-lg btn-block" style="margin-top:18px;">Ir para o Marketplace</a>
    </div>
</div>
<?php endif; ?>

</main>

<footer class="footer">
    <div class="footer-inner">
        <div class="footer-top">
            <div>
                <div class="brand-logo" style="margin-bottom:10px;"><?= $revenda ? esc($revenda['nome']) : 'Spliiit' ?></div>
                <p style="font-size:0.86rem;color:var(--ink-muted);max-width:300px;margin-bottom:14px;">
                    Partilhe e reduza o custo das suas assinaturas digitais com ativação imediata via PIX e suporte automático.
                </p>
                <div class="social-wrapper-footer">
                    <a aria-label="Facebook" href="https://www.facebook.com/" target="_blank" rel="noreferrer" class="social-block-footer">
                        <svg viewBox="0 0 20 36" fill="none" aria-hidden="true"><path d="M18.0569 20.125L19.0765 13.6526H12.7958V9.4456C12.7958 7.67581 13.6727 5.94648 16.4765 5.94648H19.3722V0.434862C17.6859 0.166199 15.982 0.0208539 14.2742 0C9.10492 0 5.73009 3.10471 5.73009 8.71746V13.6526H0V20.125H5.73009V35.78H12.7958V20.125H18.0569Z" fill="currentColor"/></svg>
                    </a>
                    <a aria-label="Instagram" href="https://www.instagram.com/" target="_blank" rel="noreferrer" class="social-block-footer">
                        <svg viewBox="0 0 41 40" fill="none" aria-hidden="true"><path d="M13.3424 20C13.3424 16.3182 16.328 13.3328 20.012 13.3328C23.696 13.3328 26.6832 16.3182 26.6832 20C26.6832 23.6818 23.696 26.6672 20.012 26.6672C16.328 26.6672 13.3424 23.6818 13.3424 20ZM9.73608 20C9.73608 25.672 14.3366 30.2698 20.012 30.2698C25.6874 30.2698 30.2879 25.672 30.2879 20C30.2879 14.328 25.6874 9.73024 20.012 9.73024C14.3366 9.73024 9.73608 14.328 9.73608 20ZM28.2933 9.32304C28.2931 9.79772 28.4338 10.2618 28.6975 10.6566C28.9612 11.0514 29.3361 11.3591 29.7748 11.5409C30.2136 11.7228 30.6964 11.7705 31.1623 11.6781C31.6282 11.5857 32.0561 11.3572 32.3921 11.0217C32.7281 10.6862 32.957 10.2587 33.0498 9.79316C33.1427 9.32764 33.0953 8.84506 32.9137 8.40645C32.7321 7.96783 32.4245 7.59288 32.0297 7.32901C31.6349 7.06513 31.1706 6.92419 30.6957 6.924H30.6947C30.0581 6.9243 29.4476 7.17712 28.9973 7.62693C28.5471 8.07675 28.2938 8.68678 28.2933 9.32304V9.32304ZM11.9272 36.2795C9.97606 36.1907 8.91559 35.8659 8.21084 35.5915C7.27652 35.228 6.60988 34.795 5.90898 34.0955C5.20808 33.396 4.77422 32.7304 4.41209 31.7966C4.13736 31.0926 3.81237 30.0325 3.72367 28.0826C3.62665 25.9744 3.60728 25.3411 3.60728 20.0002C3.60728 14.6592 3.62826 14.0277 3.72367 11.9178C3.81253 9.96784 4.13992 8.90976 4.41209 8.20368C4.77582 7.26992 5.20904 6.60368 5.90898 5.9032C6.60892 5.20272 7.27492 4.76912 8.21084 4.4072C8.91527 4.13264 9.97606 3.80784 11.9272 3.7192C14.0366 3.62224 14.6702 3.60288 20.012 3.60288C25.3538 3.60288 25.9881 3.62384 28.0992 3.7192C30.0503 3.808 31.1091 4.1352 31.8156 4.4072C32.7499 4.76912 33.4165 5.20368 34.1174 5.9032C34.8183 6.60272 35.2506 7.26992 35.6143 8.20368C35.889 8.90768 36.214 9.96784 36.3027 11.9178C36.3997 14.0277 36.4191 14.6592 36.4191 20.0002C36.4191 25.3411 36.3997 25.9726 36.3027 28.0826C36.2139 30.0325 35.8873 31.0923 35.6143 31.7966C35.2506 32.7304 34.8174 33.3966 34.1174 34.0955C33.4175 34.7944 32.7499 35.228 31.8156 35.5915C31.1111 35.8661 30.0503 36.1909 28.0992 36.2795C25.9898 36.3765 25.3562 36.3958 20.012 36.3958C14.6678 36.3958 14.0359 36.3765 11.9272 36.2795V36.2795ZM11.7615 0.12112C9.63105 0.21808 8.1753 0.55568 6.90398 1.05008C5.58735 1.56064 4.47276 2.2456 3.35897 3.35696C2.24519 4.46832 1.56158 5.584 1.05071 6.89984C0.556013 8.1712 0.218211 9.62528 0.121193 11.7544C0.0225735 13.8869 0 14.5686 0 20C0 25.4314 0.0225735 26.1131 0.121193 28.2456C0.218211 30.3749 0.556013 31.8288 1.05071 33.1002C1.56158 34.4152 2.24535 35.5322 3.35897 36.643C4.4726 37.7539 5.58735 38.4379 6.90398 38.9499C8.1777 39.4443 9.63105 39.7819 11.7615 39.8789C13.8963 39.9758 14.5774 40 20.012 40C25.4466 40 26.1288 39.9774 28.2625 39.8789C30.3931 39.7819 31.8479 39.4443 33.12 38.9499C34.4358 38.4379 35.5512 37.7544 36.665 36.643C37.7788 35.5317 38.461 34.4152 38.9733 33.1002C39.468 31.8288 39.8074 30.3747 39.9028 28.2456C39.9998 26.1115 40.0224 25.4314 40.0224 20C40.0224 14.5686 39.9998 13.8869 39.9028 11.7544C39.8058 9.62512 39.468 8.1704 38.9733 6.89984C38.461 5.5848 37.777 4.47008 36.665 3.35696C35.553 2.24384 34.4358 1.56064 33.1216 1.05008C31.8479 0.55568 30.3929 0.21648 28.2641 0.12112C26.1304 0.02416 25.4482 0 20.0136 0C14.579 0 13.8963 0.02256 11.7615 0.12112Z" fill="currentColor"/></svg>
                    </a>
                    <a aria-label="TikTok" href="https://www.tiktok.com/" target="_blank" rel="noreferrer" class="social-block-footer">
                        <svg viewBox="0 0 33 38" fill="none" aria-hidden="true"><path d="M28.8335 8.12684C28.577 7.99429 28.3274 7.84897 28.0854 7.69145C27.3819 7.22633 26.7368 6.67829 26.1641 6.05911C24.7313 4.41965 24.1962 2.75645 23.999 1.59196H24.007C23.8423 0.625386 23.9104 0 23.9207 0H17.3945V25.2355C17.3945 25.5743 17.3945 25.9092 17.3803 26.2401C17.3803 26.2812 17.3763 26.3192 17.3739 26.3636C17.3739 26.3818 17.3739 26.4008 17.37 26.4198C17.37 26.4245 17.37 26.4293 17.37 26.434C17.3012 27.3395 17.0109 28.2141 16.5248 28.9811C16.0386 29.748 15.3714 30.3837 14.5819 30.8323C13.759 31.3004 12.8283 31.546 11.8816 31.5448C8.84098 31.5448 6.37664 29.0654 6.37664 26.0034C6.37664 22.9414 8.84098 20.462 11.8816 20.462C12.4572 20.4614 13.0292 20.552 13.5765 20.7303L13.5844 14.0854C11.9231 13.8708 10.2353 14.0029 8.62753 14.4732C7.01978 14.9435 5.52694 15.742 4.24321 16.8181C3.11836 17.7955 2.17269 18.9616 1.44877 20.2641C1.17328 20.739 0.133873 22.6477 0.00800482 25.7453C-0.0711579 27.5035 0.456857 29.325 0.708595 30.0779V30.0937C0.86692 30.537 1.48043 32.0498 2.48026 33.3251C3.28648 34.3481 4.239 35.2468 5.30715 35.9921V35.9763L5.32299 35.9921C8.48237 38.139 11.9853 37.9981 11.9853 37.9981C12.5917 37.9736 14.623 37.9981 16.9298 36.9049C19.4884 35.6929 20.945 33.8872 20.945 33.8872C21.8755 32.8083 22.6154 31.5787 23.133 30.2512C23.7236 28.6989 23.9207 26.837 23.9207 26.0928V12.7048C23.9998 12.7523 25.0543 13.4497 25.0543 13.4497C25.0543 13.4497 26.5734 14.4234 28.9435 15.0575C30.644 15.5088 32.9349 15.6038 32.9349 15.6038V9.12509C32.1322 9.21217 30.5023 8.95884 28.8335 8.12684Z" fill="currentColor"/></svg>
                    </a>
                    <a aria-label="X" href="https://x.com/" target="_blank" rel="noreferrer" class="social-block-footer">
                        <svg viewBox="0 0 32 29" fill="none" aria-hidden="true"><path d="M25.2019 0H30.1087L19.3887 12.2524L32 28.925H22.1254L14.3913 18.8131L5.54174 28.925H0.631901L12.0981 15.8198L0 0H10.1252L17.1162 9.24266L25.2019 0ZM23.4797 25.988H26.1987L8.64785 2.78274H5.73013L23.4797 25.988Z" fill="currentColor"/></svg>
                    </a>
                    <a aria-label="LinkedIn" href="https://www.linkedin.com/" target="_blank" rel="noreferrer" class="social-block-footer">
                        <svg viewBox="0 0 30 29" fill="none" aria-hidden="true"><path d="M6.80031 28.6593V9.32179H0.378522V28.6593H6.80099H6.80031ZM3.59076 6.68203C5.8297 6.68203 7.2236 5.19713 7.2236 3.34143C7.18169 1.44345 5.8297 0 3.63334 0C1.43547 0 0 1.44345 0 3.34127C0 5.19697 1.39339 6.68186 3.54868 6.68186H3.59026L3.59076 6.68203ZM10.3549 28.6593H16.7762V17.8615C16.7762 17.2844 16.8181 16.7057 16.9877 16.2934C17.4517 15.1382 18.5083 13.9424 20.2828 13.9424C22.6059 13.9424 23.5357 15.7156 23.5357 18.3154V28.6593H29.9569V17.5718C29.9569 11.6324 26.7892 8.86843 22.5643 8.86843C19.1004 8.86843 17.5791 10.8062 16.7339 12.126H16.7767V9.32246H10.3552C10.439 11.1366 10.3547 28.66 10.3547 28.66L10.3549 28.6593Z" fill="currentColor"/></svg>
                    </a>
                </div>
                <span style="display:inline-flex;align-items:center;gap:6px;padding:6px 12px;border-radius:12px;border:1px solid var(--border-strong);background:var(--bg-soft);font-size:0.78rem;font-weight:600;color:var(--ink);">
                    🇵🇹 Português
                </span>
                <div style="margin-top:16px;">
                    <div style="font-size:0.78rem;font-weight:700;color:var(--ink);margin-bottom:8px;">É ainda melhor com a aplicação!</div>
                    <div style="display:flex;flex-wrap:wrap;gap:8px;">
                        <div class="store-badge store-badge-sm" aria-label="App Store">
                            <svg width="14" height="17" viewBox="0 0 384 512" fill="currentColor"><path d="M318.7 268.7c-.2-36.7 16.4-64.4 50-84.8-18.8-26.9-47.2-41.7-84.7-44.6-35.5-2.8-74.3 20.7-88.5 20.7-15 0-49.4-19.7-76.4-19.7C63.3 141.2 4 184.8 4 273.5q0 39.3 14.4 81.2c12.8 36.7 59 126.7 107.2 125.2 25.2-.6 43-17.9 75.8-17.9 31.8 0 48.3 17.9 76.4 17.9 48.6-.7 90.4-82.5 102.6-119.3-65.2-30.7-61.7-90-61.7-91.9zm-56.6-164.2c27.3-32.4 24.8-61.9 24-72.5-24.1 1.4-52 16.4-67.9 34.9-17.5 19.8-27.8 44.3-25.6 71.9 26.1 2 49.9-11.4 69.5-34.3z"/></svg>
                            <strong style="font-size:11px;">App Store</strong>
                        </div>
                        <div class="store-badge store-badge-sm" aria-label="Google Play">
                            <svg width="14" height="16" viewBox="0 0 24 24"><path d="M3.6 1.8c-.4.4-.6 1-.6 1.8v16.8c0 .8.2 1.4.6 1.8l.1.1 9.4-9.4v-.2L3.7 1.7l-.1.1z" fill="#00D2FF"/><path d="M16.2 15.1l-3.1-3.1v-.2l3.1-3.1.1.1 3.7 2.1c1.1.6 1.1 1.6 0 2.2l-3.7 2.1-.1-.1z" fill="#FFCE00"/><path d="M16.3 15l-3.2-3.1L3.6 21.4c.4.4 1 .4 1.8 0l10.9-6.4z" fill="#FF3A44"/><path d="M16.3 9L5.4 2.6c-.8-.4-1.4-.4-1.8 0l9.5 9.5L16.3 9z" fill="#00F076"/></svg>
                            <strong style="font-size:11px;">Google Play</strong>
                        </div>
                    </div>
                </div>
            </div>

            <div class="footer-col">
                <div class="footer-col-title">Sobre nós</div>
                <?php if ($slug && $revenda): ?>
                    <a href="?slug=<?= $slug_url ?>&page=suporte">Centro de ajuda</a>
                <?php else: ?>
                    <button type="button" class="footer-link-btn" onclick="abrirInfoFooter('guia')">Centro de ajuda</button>
                <?php endif; ?>
                <button type="button" class="footer-link-btn" onclick="abrirInfoFooter('blog')">Blog</button>
                <button type="button" class="footer-link-btn" onclick="abrirInfoFooter('noticias')">Notícias</button>
                <button type="button" class="footer-link-btn" onclick="abrirInfoFooter('guia')">Guia de partilha</button>
                <button type="button" class="footer-link-btn" onclick="abrirInfoFooter('imprensa')">Sala de imprensa</button>
            </div>

            <div class="footer-col">
                <div class="footer-col-title">Legal</div>
                <button type="button" class="footer-link-btn" onclick="abrirInfoFooter('termos')">Termos e condições de utilização</button>
                <button type="button" class="footer-link-btn" onclick="abrirInfoFooter('privacidade')">Política de privacidade</button>
                <button type="button" class="footer-link-btn" onclick="abrirInfoFooter('juridico')">Informação jurídica</button>
                <button type="button" class="footer-link-btn" onclick="abrirCookies()">Cookies</button>
            </div>

            <div class="footer-col">
                <div class="footer-col-title">Atendimento ao cliente</div>
                <?php if ($revenda && !empty($revenda['link_suporte'])): ?>
                    <a href="<?= esc($revenda['link_suporte']) ?>" target="_blank" class="btn btn-soft" style="display:inline-flex;border-color:var(--border-strong);width:auto;margin-bottom:10px;">💬 Contactar-nos</a>
                <?php elseif ($slug && $revenda): ?>
                    <a href="?slug=<?= $slug_url ?>&page=suporte" class="btn btn-soft" style="display:inline-flex;border-color:var(--border-strong);width:auto;margin-bottom:10px;">💬 Contactar-nos</a>
                <?php else: ?>
                    <button type="button" class="btn btn-soft" style="border-color:var(--border-strong);margin-bottom:10px;" onclick="abrirInfoFooter('guia')">💬 Contactar-nos</button>
                <?php endif; ?>
                <?php if ($revenda && !empty($revenda['link_grupo']) && $revenda['link_grupo'] !== '#'): ?>
                    <a href="<?= esc($revenda['link_grupo']) ?>" target="_blank" style="font-size:0.8rem;color:var(--ink-muted);">Grupo oficial →</a>
                <?php endif; ?>
            </div>
        </div>

        <div class="footer-cats">
            <?php
            $mkt_href = ($slug && $revenda) ? "?slug={$slug_url}&page=marketplace" : "#";
            $cats_footer = [
                'Filmes e séries', 'Entrega', 'Revista', 'Imprensa e leitura',
                'Segurança e VPN', 'Música', 'Jogos', 'Produtividade',
                'Bem-estar e desporto', 'Educação', 'Nuvem', 'Inteligência artificial', 'Banca'
            ];
            foreach ($cats_footer as $cf): ?>
                <a href="<?= $mkt_href ?>"><?= esc($cf) ?></a>
            <?php endforeach; ?>
        </div>

        <div class="footer-bottom">
            <p style="font-weight:600;color:var(--ink-sec);">Copyright 2019-2025 SPLIIIT SAS - Todos os direitos reservados</p>
            <p>
                Spliiit está registado com o número 83716 pela Autoridade de Controlo e Resolução (ACPR) como agente prestador de serviços de pagamento da Lemonway (instituição de pagamento com sede social em 8 rue du Sentier, 75002 Paris, autorizada pela ACPR com o número 16568) - <a href="https://cleanclac.com" target="_blank" style="text-decoration:underline;">Cleanclac</a>
            </p>
        </div>
    </div>
</footer>

<!-- POPUP FLUTUANTE DE COOKIES -->
<aside id="cookie-banner" class="cookie-float hidden" aria-label="A sua privacidade">
    <div class="cookie-head">
        <div style="display:flex;align-items:center;gap:10px;">
            <div class="cookie-icon" aria-hidden="true">🍪</div>
            <strong style="font-size:0.98rem;color:var(--ink);">A sua privacidade</strong>
        </div>
        <button type="button" onclick="definirCookies('declined')" aria-label="Fechar" style="background:none;border:none;font-size:1rem;color:var(--ink-muted);cursor:pointer;padding:4px;">✕</button>
    </div>
    <p style="font-size:0.83rem;color:var(--ink-sec);line-height:1.5;margin-bottom:10px;">
        Usamos cookies para oferecer uma melhor experiência aos Spliiiters.
    </p>
    <button type="button" onclick="abrirInfoFooter('privacidade')" style="background:none;border:none;padding:0;font-family:inherit;font-size:0.8rem;font-weight:600;color:var(--ink);text-decoration:underline;cursor:pointer;">
        Leia nossa política de privacidade
    </button>
    <div class="cookie-actions">
        <button type="button" class="btn btn-stroke" style="padding:9px 12px;font-size:0.82rem;border-radius:12px;" onclick="definirCookies('declined')">Recusar</button>
        <button type="button" class="btn btn-dark" style="padding:9px 12px;font-size:0.82rem;border-radius:12px;" onclick="definirCookies('accepted')">✓ Aceitar</button>
    </div>
    <div class="cookie-cert">
        <span>Consentimentos certificados por</span>
        <strong style="color:var(--ink);">Axeptio</strong>
    </div>
</aside>

<!-- MODAL INFORMAÇÕES / LEGAL -->
<div class="modal-backdrop" id="info-footer-modal" onclick="if(event.target===this)fecharInfoFooter()">
    <div class="modal-box">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:14px;">
            <div>
                <h3 id="info-modal-title" style="font-size:1.2rem;font-weight:700;color:var(--ink);"></h3>
                <div id="info-modal-sub" style="font-size:0.78rem;color:var(--ink-muted);margin-top:2px;"></div>
            </div>
            <button type="button" onclick="fecharInfoFooter()" style="background:#F5F5F7;border:none;width:36px;height:36px;border-radius:50%;cursor:pointer;font-weight:700;flex-shrink:0;">✕</button>
        </div>
        <div id="info-modal-body" style="display:flex;flex-direction:column;gap:10px;font-size:0.9rem;color:var(--ink-sec);line-height:1.6;"></div>
        <button type="button" class="btn btn-dark btn-lg btn-block" style="margin-top:20px;" onclick="fecharInfoFooter()">Fechar</button>
    </div>
</div>

<?php if ($revenda && !empty($revenda['link_suporte'])): ?>
<a href="<?= esc($revenda['link_suporte']) ?>" target="_blank" class="btn-whatsapp-float" title="Falar com o Suporte">
    <svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor"><path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413Z"/></svg>
</a>
<?php endif; ?>

<script>
window.addEventListener('beforeunload', () => document.body.classList.add('carregando'));
window.addEventListener('pageshow', () => document.body.classList.remove('carregando'));

const SLUG = <?= json_encode((string)($slug ?? ''), JSON_HEX_TAG | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_HEX_AMP) ?>;
const SLUG_PARAM = encodeURIComponent(SLUG);
const API = "?api=";

function getToken() {
    const t = localStorage.getItem('token');
    return (t && t !== 'undefined' && t !== 'null') ? t : null;
}
function getUser() {
    try { return JSON.parse(localStorage.getItem('user') || 'null'); }
    catch { return null; }
}
function setSessao(token, user) {
    if (!token || !user) return;
    localStorage.setItem('token', token);
    localStorage.setItem('user', JSON.stringify(user));
}
function limparSessao() {
    localStorage.removeItem('token');
    localStorage.removeItem('user');
}

async function apiCall(path, method = 'GET', body = null, timeoutMs = 60000) {
    const token = getToken();
    const headers = { 'Content-Type': 'application/json' };
    if (token) {
        headers['Authorization'] = 'Bearer ' + token;
        headers['X-Auth-Token'] = token;
    }

    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

    try {
        const r = await fetch(API + encodeURIComponent(path), {
            method: method,
            headers: headers,
            body: body ? JSON.stringify(body) : null,
            signal: controller.signal
        });
        clearTimeout(timeoutId);
        try { return await r.json(); }
        catch (e) { return { success: false, error: 'resposta_invalida' }; }
    } catch (err) {
        clearTimeout(timeoutId);
        if (err.name === 'AbortError') return { success: false, error: 'timeout', msg: 'Tempo limite excedido.' };
        return { success: false, error: 'network' };
    }
}

function mostrarAlerta(id, msg, tipo = 'error') {
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = msg;
    el.className = 'alert alert-' + tipo + ' show';
}
function esconderAlerta(id) {
    const el = document.getElementById(id);
    if (el) el.className = 'alert';
}
function esc(str) {
    return String(str == null ? '' : str)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function toast(msg) {
    let el = document.getElementById('toast-notify');
    if (!el) {
        el = document.createElement('div');
        el.id = 'toast-notify';
        el.className = 'toast';
        document.body.appendChild(el);
    }
    el.textContent = msg;
    el.classList.add('show');
    setTimeout(() => el.classList.remove('show'), 2500);
}

function copiarTexto(texto) {
    navigator.clipboard.writeText(texto).then(() => toast('Copiado com sucesso'))
    .catch(() => toast('Não foi possível copiar'));
}

function abrirModalVideo() {
    const m = document.getElementById('video-modal');
    if (m) m.classList.add('open');
}
function fecharModalVideo() {
    const m = document.getElementById('video-modal');
    if (m) m.classList.remove('open');
    const v = document.getElementById('modal-video-el');
    if (v && typeof v.pause === 'function') v.pause();
}

const INFO_FOOTER_DATA = {
    blog: {
        title: 'Blog & Dicas de Economia',
        sub: 'Como reduzir custos mensais com assinaturas compartilhadas',
        body: [
            'A partilha de assinaturas digitais permite dividir o valor integral de planos familiares e multi-telas de forma organizada, segura e transparente.',
            'Ao utilizar planos partilhados com ativação imediata via PIX e suporte automático, você economiza até 70% todos os meses.'
        ]
    },
    noticias: {
        title: 'Notícias da Plataforma',
        sub: 'Novidades e atualizações recentes',
        body: [
            'Implementámos verificação automática de disponibilidade em tempo real no Marketplace e suporte automatizado via ID da compra 24 horas por dia.',
            'As ativações por código TV de 6 dígitos e links diretos PHONE/TV agora contam com acompanhamento instantâneo após o pagamento.'
        ]
    },
    guia: {
        title: 'Guia de Partilha',
        sub: 'Boas práticas para uma experiência tranquila no grupo',
        body: [
            '1. Escolha o serviço no Marketplace e confira o método de ativação (Código TV de 6 dígitos ou links PHONE/TV).',
            '2. Após pagar via PIX, aguarde a confirmação instantânea e utilize apenas o acesso liberado para si.',
            '3. Para manter a estabilidade durante os 30 dias, nunca crie perfis extras nem altere e-mail ou senha da conta.'
        ]
    },
    imprensa: {
        title: 'Sala de Imprensa',
        sub: 'Comunicação oficial e informações institucionais',
        body: [
            'A plataforma conecta vagas disponíveis a assinantes interessados com garantia integral de 30 dias e suporte automatizado.',
            'Para solicitações de atendimento ou informações adicionais, utilize o botão Contactar-nos no rodapé.'
        ]
    },
    termos: {
        title: 'Termos e condições de utilização',
        sub: 'Regras de uso das assinaturas compartilhadas',
        body: [
            'Ao aderir a uma vaga compartilhada, o utilizador compromete-se a respeitar os limites do dispositivo contratado e a não modificar credenciais de acesso.',
            'Cada assinatura inclui garantia integral de 30 dias com reativação automática pelo painel de Suporte utilizando a ID da compra.'
        ]
    },
    privacidade: {
        title: 'Política de privacidade',
        sub: 'Tratamento de dados e proteção da sua conta',
        body: [
            'Recolhemos apenas os dados necessários para autenticar a sua conta, processar pedidos via PIX, exibir o histórico em Minhas Compras e prestar suporte automático.',
            'Os seus dados não são comercializados com terceiros. Utilizamos cookies essenciais para manter as preferências de privacidade e a navegação contínua.'
        ]
    },
    juridico: {
        title: 'Informação jurídica',
        sub: 'Esclarecimentos legais e conformidade',
        body: [
            'A plataforma não é afiliada, parceira nem mandatada pelos fornecedores dos serviços listados. Todas as marcas mencionadas pertencem aos respetivos titulares.',
            'Todas as transações são processadas com verificação de pagamento e histórico rastreável por ID única de pedido.'
        ]
    }
};

function abrirInfoFooter(chave) {
    const info = INFO_FOOTER_DATA[chave];
    if (!info) return;
    document.getElementById('info-modal-title').textContent = info.title;
    document.getElementById('info-modal-sub').textContent = info.sub;
    document.getElementById('info-modal-body').innerHTML = info.body.map(p => `<p>${esc(p)}</p>`).join('');
    document.getElementById('info-footer-modal').classList.add('open');
}
function fecharInfoFooter() {
    const m = document.getElementById('info-footer-modal');
    if (m) m.classList.remove('open');
}
function abrirCookies() {
    const el = document.getElementById('cookie-banner');
    if (el) el.classList.remove('hidden');
}
function definirCookies(estado) {
    try { localStorage.setItem('spliiit_cookie_consent', estado); } catch (e) {}
    const el = document.getElementById('cookie-banner');
    if (el) el.classList.add('hidden');
    toast(estado === 'accepted' ? 'Preferências de cookies guardadas.' : 'Cookies opcionais recusados.');
}
(function inicializarCookies() {
    try {
        const salvo = localStorage.getItem('spliiit_cookie_consent');
        if (!salvo) abrirCookies();
    } catch (e) {
        abrirCookies();
    }
})();

// FILTROS DO MARKETPLACE
let catAtiva = 'all';
function selecionarCategoria(btn) {
    document.querySelectorAll('.cat-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    catAtiva = btn.dataset.cat || 'all';
    filtrarMarketplace();
}

function filtrarMarketplace() {
    const grid = document.getElementById('mkt-grid');
    if (!grid) return;
    const q = (document.getElementById('mkt-search')?.value || '').trim().toLowerCase();
    const sort = document.getElementById('mkt-sort')?.value || 'featured';
    const cards = Array.from(grid.querySelectorAll('article.sub-card'));

    let visiveis = 0;
    cards.forEach(card => {
        const nome = card.dataset.nome || '';
        const pid = (card.dataset.pid || '').toLowerCase();
        const cat = card.dataset.cat || '';
        const avail = card.dataset.avail === '1';

        const matchQ = !q || nome.includes(q) || pid.includes(q);
        const matchCat = catAtiva === 'all' || (catAtiva === 'available' && avail) || (catAtiva === cat);

        if (matchQ && matchCat) {
            card.style.display = 'flex';
            visiveis++;
        } else {
            card.style.display = 'none';
        }
    });

    cards.sort((a, b) => {
        if (sort === 'price-asc') return parseFloat(a.dataset.price) - parseFloat(b.dataset.price);
        if (sort === 'price-desc') return parseFloat(b.dataset.price) - parseFloat(a.dataset.price);
        if (sort === 'stock-desc') return parseInt(b.dataset.stock) - parseInt(a.dataset.stock);
        return 0;
    }).forEach(c => grid.appendChild(c));

    const elCount = document.getElementById('mkt-count');
    if (elCount) elCount.textContent = visiveis + (visiveis === 1 ? ' oferta' : ' ofertas');
}

// HEADER AUTH & SELO JÁ TEM
(function verificarSessao() {
    const token = getToken();
    const user = getUser();
    const area = document.getElementById('topbar-auth-area');
    if (area && token && user) {
        area.innerHTML = `
            <a href="?slug=${SLUG_PARAM}&page=minhas-contas" class="btn btn-stroke">${esc(user.username)}</a>
            <button type="button" onclick="fazerLogout()" class="btn btn-soft">Sair</button>
        `;
    }
    const precisaLogin = <?= ($slug && $revenda && $precisa_login) ? 'true' : 'false' ?>;
    if (precisaLogin && !token) location.href = `?slug=${SLUG_PARAM}&page=login`;
})();

document.addEventListener('DOMContentLoaded', async () => {
    if (!getToken()) return;
    const r = await apiCall('/api/minhas-contas');
    if (r.error === 'nao_autorizado') {
        limparSessao();
        const area = document.getElementById('topbar-auth-area');
        if (area) {
            area.innerHTML = `
                <a href="?slug=${SLUG_PARAM}&page=login" class="btn btn-stroke">Iniciar sessão</a>
                <a href="?slug=${SLUG_PARAM}&page=cadastro" class="btn btn-dark">Registar-se</a>
            `;
        }
        return;
    }
});

async function fazerLogin() {
    esconderAlerta('login-alert');
    const username = document.getElementById('username').value.trim();
    const senha = document.getElementById('senha').value;
    if (!username || !senha) return mostrarAlerta('login-alert', 'Preencha todos os campos');

    const r = await apiCall('/api/login', 'POST', { slug: SLUG, username, senha });
    if (r.success && r.token && r.usuario) {
        setSessao(r.token, r.usuario);
        location.href = `?slug=${SLUG_PARAM}&page=marketplace`;
    } else {
        const erros = {
            'credenciais_invalidas': 'Usuário ou senha incorretos',
            'usuario_de_outra_revenda': 'Esse usuário pertence a outra revenda',
            'revenda_nao_encontrada': 'Revenda não encontrada',
        };
        mostrarAlerta('login-alert', erros[r.error] || r.msg || 'Erro ao fazer login');
    }
}

async function fazerCadastro() {
    esconderAlerta('cadastro-alert');
    const username = document.getElementById('username').value.trim();
    const senha = document.getElementById('senha').value;
    const senha2 = document.getElementById('senha2').value;
    if (!username || !senha) return mostrarAlerta('cadastro-alert', 'Preencha todos os campos');
    if (senha !== senha2) return mostrarAlerta('cadastro-alert', 'As senhas não coincidem');
    if (username.length < 3) return mostrarAlerta('cadastro-alert', 'Usuário muito curto');
    if (senha.length < 4) return mostrarAlerta('cadastro-alert', 'Senha muito curta (mín. 4)');

    const r = await apiCall('/api/cadastro', 'POST', { slug: SLUG, username, senha });
    if (r.success && r.token && r.usuario) {
        setSessao(r.token, r.usuario);
        location.href = `?slug=${SLUG_PARAM}&page=marketplace`;
    } else {
        const erros = {
            'username_em_uso': 'Esse usuário já está em uso',
            'username_invalido': 'Usuário inválido (3-30 caracteres)',
            'senha_curta': 'Senha muito curta',
        };
        mostrarAlerta('cadastro-alert', erros[r.error] || r.msg || 'Erro ao criar conta');
    }
}

async function fazerLogout() {
    await apiCall('/api/logout', 'POST');
    limparSessao();
    location.href = `?slug=${SLUG_PARAM}`;
}

async function verificarAntesDeJuntar(event, produto_id, el) {
    if (event) event.preventDefault();
    if (window._validandoJuntar) return false;
    window._validandoJuntar = true;

    const originalText = el ? el.textContent : 'Juntar-se';
    if (el) {
        el.textContent = 'Verificando...';
        el.style.pointerEvents = 'none';
        el.style.opacity = '0.75';
    }

    const r = await apiCall('/api/disponibilidade?produto=' + encodeURIComponent(produto_id) + '&validar=1', 'GET', null, 20000);
    window._validandoJuntar = false;

    if (r && r.success && (!r.disponivel || Number(r.quantidade) === 0)) {
        const card = el ? el.closest('article.sub-card') : null;
        if (card) {
            card.classList.add('esgotado');
            card.dataset.avail = '0';
            card.dataset.stock = '0';
            const pill = card.querySelector('.sub-stock-pill');
            if (pill) {
                pill.textContent = 'Esgotado';
                pill.classList.add('out');
            }
        }
        if (el) {
            el.textContent = 'Esgotado';
            el.classList.remove('btn-dark');
            el.classList.add('btn-soft');
            el.style.opacity = '0.6';
            el.style.cursor = 'not-allowed';
        }
        toast('Sem contas ativas para este plano no momento. Escolha outra oferta.');
        return false;
    }

    if (el) {
        el.textContent = originalText;
        el.style.pointerEvents = '';
        el.style.opacity = '';
    }
    location.href = `?slug=${SLUG_PARAM}&page=produto&pid=${encodeURIComponent(produto_id)}`;
    return false;
}

async function iniciarCompra(produto_id, event) {
    const token = getToken();
    if (!token) { location.href = `?slug=${SLUG_PARAM}&page=login`; return; }

    const btn = event && event.target;
    const original = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = 'Validando e gerando PIX...'; }

    const r = await apiCall('/api/comprar', 'POST', { produto: produto_id, codigo: '' }, 22000);
    if (btn) { btn.disabled = false; btn.textContent = original; }

    if (!r.success) {
        if (r.error === 'nao_autorizado') {
            limparSessao();
            toast('Sessão expirada. Faça login novamente.');
            setTimeout(() => location.href = `?slug=${SLUG_PARAM}&page=login`, 600);
            return;
        }
        if (r.error === 'produto_indisponivel') {
            const badge = document.getElementById('pdp-stock-badge');
            if (badge) badge.innerHTML = '<span style="color:var(--vermelho);font-weight:700;">Esgotado</span>';
            if (btn) { btn.disabled = true; btn.textContent = 'Vagas esgotadas'; }
            toast('Sem contas ativas no momento. Escolha outro plano.');
            return;
        }
        toast(r.msg || r.error || 'Erro ao gerar PIX');
        return;
    }

    localStorage.setItem('compra_atual', JSON.stringify(r));
    location.href = `?slug=${SLUG_PARAM}&page=pagamento&uid=${encodeURIComponent(r.compra_uid)}`;
}

function iniciarPollingConfirmacao(uid, isNetflix, produtoNome) {
    if (window._pollConfirmIv) clearInterval(window._pollConfirmIv);
    const procBox = document.getElementById('pag-processing-box');
    const formBox = document.getElementById('pag-form-box');
    if (procBox) procBox.classList.remove('hidden');
    if (formBox) formBox.classList.add('hidden');

    let tentativas = 0;
    window._pollConfirmIv = setInterval(async () => {
        tentativas++;
        if (tentativas > 60) {
            clearInterval(window._pollConfirmIv);
            window._jaProcessando = false;
            if (procBox) procBox.classList.add('hidden');
            if (formBox) formBox.classList.remove('hidden');
            const btn = document.getElementById('btn-paguei');
            if (btn) { btn.disabled = false; btn.textContent = 'Já Paguei — Ativar Agora'; }
            mostrarAlerta('pag-alert', 'A ativação ainda está sendo finalizada. Confira em Minhas Compras ou no Suporte Automático.', 'warn');
            return;
        }

        const check = await apiCall('/api/status?uid=' + encodeURIComponent(uid), 'GET', null, 15000);
        if (!check || !check.success || !check.compra) return;
        const c = check.compra;

        if (c.status_ativacao === 'ativa') {
            clearInterval(window._pollConfirmIv);
            localStorage.setItem('sucesso_data', JSON.stringify({
                success: true,
                produto_nome: c.produto_nome || produtoNome,
                codigo: c.codigo,
                pais: c.pais,
                isNetflix: isNetflix,
                phone_link: c.phone_link,
                tv_link: c.tv_link,
                expires: c.expires,
            }));
            location.href = `?slug=${SLUG_PARAM}&page=sucesso&uid=${encodeURIComponent(uid)}`;
        } else if (c.status_ativacao === 'falha') {
            clearInterval(window._pollConfirmIv);
            window._jaProcessando = false;
            if (procBox) procBox.classList.add('hidden');
            if (formBox) formBox.classList.remove('hidden');
            const btn = document.getElementById('btn-paguei');
            if (btn) { btn.disabled = false; btn.textContent = 'Já Paguei — Ativar Agora'; }
            mostrarAlerta('pag-alert', c.motivo || 'Falha na ativação da conta. Tente novamente ou acesse o Suporte Automático.', 'error');
        }
    }, 3000);
}

async function jaPaguei(produto) {
    esconderAlerta('pag-alert');
    if (!window._compraAtual || window._jaProcessando) return;
    window._jaProcessando = true;

    const isNetflix = produto.toLowerCase().startsWith('netflix');
    let codigo = '';
    if (!isNetflix) {
        codigo = document.getElementById('input-codigo').value.trim().toUpperCase();
        if (!codigo || codigo.length !== 6) {
            window._jaProcessando = false;
            return mostrarAlerta('pag-alert', 'Digite o código de 6 dígitos da sua TV');
        }
    }

    const btn = document.getElementById('btn-paguei');
    btn.disabled = true;
    btn.textContent = 'Verificando pagamento...';

    const r = await apiCall('/api/confirmar', 'POST', {
        compra_uid: window._compraAtual.compra_uid,
        codigo: codigo,
    }, 180000);

    if (r.success && r.status === 'processando') {
        iniciarPollingConfirmacao(window._compraAtual.compra_uid, isNetflix, window._compraAtual.produto_nome);
        return;
    }

    if (r.success) {
        localStorage.setItem('sucesso_data', JSON.stringify({
            ...r, isNetflix: isNetflix, produto_nome: window._compraAtual.produto_nome,
        }));
        location.href = `?slug=${SLUG_PARAM}&page=sucesso&uid=${encodeURIComponent(window._compraAtual.compra_uid)}`;
        return;
    }

    if (r.error === 'ativacao_em_andamento') {
        iniciarPollingConfirmacao(window._compraAtual.compra_uid, isNetflix, window._compraAtual.produto_nome);
        return;
    }

    window._jaProcessando = false;
    btn.disabled = false;
    btn.textContent = 'Já Paguei — Ativar Agora';

    if (r.error === 'nao_autorizado') {
        limparSessao();
        location.href = `?slug=${SLUG_PARAM}&page=login`;
    } else if (r.error === 'pagamento_pendente') {
        mostrarAlerta('pag-alert', 'Pagamento ainda não confirmado. Aguarde alguns instantes e tente de novo.', 'warn');
    } else if (r.error === 'ativacao_falhou') {
        mostrarAlerta('pag-alert', r.motivo || 'Falha na ativação', 'error');
    } else {
        mostrarAlerta('pag-alert', r.msg || r.error || 'Erro desconhecido', 'error');
    }
}

<?php if ($page === 'pagamento'): ?>
(async () => {
    const uid = <?= json_encode((string)($uid ?? ''), JSON_HEX_TAG | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_HEX_AMP) ?>;
    const el = document.getElementById('pag-content');
    let compra = null, compraSrv = null;

    try {
        const saved = JSON.parse(localStorage.getItem('compra_atual') || 'null');
        if (saved && saved.compra_uid === uid) compra = saved;
    } catch (e) {}

    const r = await apiCall('/api/status?uid=' + encodeURIComponent(uid));
    if (r.success && r.compra) {
        compraSrv = r.compra;
        if (compraSrv.status_ativacao === 'ativa') {
            localStorage.setItem('sucesso_data', JSON.stringify({
                success: true, produto_nome: compraSrv.produto_nome,
                codigo: compraSrv.codigo, pais: compraSrv.pais,
                isNetflix: (compraSrv.produto || '').toLowerCase().startsWith('netflix'),
                phone_link: compraSrv.phone_link, tv_link: compraSrv.tv_link, expires: compraSrv.expires
            }));
            location.href = `?slug=${SLUG_PARAM}&page=sucesso&uid=${encodeURIComponent(uid)}`;
            return;
        }
    }

    if (!compra && compraSrv) {
        compra = {
            compra_uid: uid, produto: compraSrv.produto, produto_nome: compraSrv.produto_nome,
            valor_formatado: 'R$ ' + Number(compraSrv.valor || 0).toFixed(2).replace('.', ','),
            qr_url: compraSrv.qr_url || '', pix_code: compraSrv.pix_code || '', codigo: compraSrv.codigo || ''
        };
    }

    if (!compra) {
        el.innerHTML = '<div class="card" style="text-align:center;color:var(--vermelho);font-weight:700;">Compra não encontrada.</div>';
        return;
    }

    const isNetflix = (compra.produto || '').toLowerCase().startsWith('netflix');
    el.innerHTML = `
        <a href="?slug=${SLUG_PARAM}&page=marketplace" style="display:inline-block;margin-bottom:18px;font-weight:600;color:var(--ink-sec);font-size:0.9rem;">← Voltar ao Marketplace</a>
        <div id="pag-processing-box" class="card hidden" style="text-align:center;padding:42px 24px;">
            <div class="spinner"></div>
            <h2 style="font-size:1.25rem;font-weight:700;margin-top:6px;">Ativando sua assinatura...</h2>
            <p style="color:var(--ink-sec);margin-top:8px;font-size:0.92rem;">Pagamento confirmado! Estamos validando uma conta ativa e concluindo seu acesso. Esta página atualizará automaticamente em instantes.</p>
        </div>
        <div id="pag-form-box" class="card" style="padding:28px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:16px;padding-bottom:16px;border-bottom:1px solid var(--border);flex-wrap:wrap;">
                <div>
                    <div style="font-size:0.78rem;color:var(--ink-muted);">Pagamento via PIX</div>
                    <h1 style="font-size:1.35rem;font-weight:700;">${esc(compra.produto_nome)}</h1>
                </div>
                <div style="text-align:right;">
                    <div class="font-mono" style="font-size:1.5rem;font-weight:700;">${esc(compra.valor_formatado)}</div>
                    <div class="pix-timer">Expira em <span id="pix-timer-clock">10:00</span></div>
                </div>
            </div>

            <div style="margin:18px 0;padding:14px;border-radius:14px;background:var(--surface-card);border:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
                <div>
                    <div style="font-size:0.75rem;color:var(--ink-muted);">Guarde a ID da compra (Suporte)</div>
                    <div class="font-mono" style="font-weight:700;font-size:0.9rem;">${esc(compra.compra_uid)}</div>
                </div>
                <button type="button" class="btn btn-stroke" data-copy="${esc(compra.compra_uid)}" onclick="copiarTexto(this.dataset.copy)">Copiar ID</button>
            </div>

            <div style="text-align:center;padding:18px;border:1px solid var(--border);border-radius:16px;margin-bottom:16px;">
                <img src="${esc(compra.qr_url)}" alt="QR Code PIX" style="max-width:210px;width:100%;">
            </div>

            <div class="filter-label">Código PIX Copia e Cola</div>
            <div class="code-box" id="pag-pix">${esc(compra.pix_code)}</div>
            <button type="button" class="btn btn-stroke btn-block" style="margin-top:10px;" onclick="copiarTexto(document.getElementById('pag-pix').textContent)">Copiar código PIX</button>

            <div style="margin-top:22px;padding-top:18px;border-top:1px solid var(--border);">
                ${isNetflix ? `
                    <p style="font-size:0.875rem;color:var(--ink-sec);margin-bottom:14px;">Após pagar o PIX, clique abaixo para gerar os links de Celular (PHONE) e Smart TV.</p>
                ` : `
                    <label class="filter-label" for="input-codigo">Digite o código de 6 dígitos da sua TV</label>
                    <input type="text" id="input-codigo" class="codigo-input" maxlength="6" placeholder="000000" autocomplete="off"
                           style="margin-bottom:14px;"
                           oninput="this.value=this.value.replace(/[^a-zA-Z0-9]/g,'').toUpperCase()">
                `}
                <button type="button" class="btn btn-emerald btn-lg btn-block" id="btn-paguei" data-prod="${esc(compra.produto)}" onclick="jaPaguei(this.dataset.prod)">Já Paguei — Ativar Agora</button>
                <div class="alert" id="pag-alert"></div>
            </div>
        </div>
    `;

    let tempo = 600;
    const clock = document.getElementById('pix-timer-clock');
    const timer = setInterval(() => {
        tempo--;
        if (tempo <= 0) {
            clearInterval(timer);
            clock.textContent = '00:00 (Expirado)';
        } else {
            const m = String(Math.floor(tempo / 60)).padStart(2, '0');
            const s = String(tempo % 60).padStart(2, '0');
            clock.textContent = m + ':' + s;
        }
    }, 1000);
    window._compraAtual = compra;

    if (compraSrv && compraSrv.status_ativacao === 'processando') {
        window._jaProcessando = true;
        iniciarPollingConfirmacao(uid, isNetflix, compra.produto_nome);
    }
})();
<?php endif; ?>

<?php if ($page === 'sucesso'): ?>
(async () => {
    const el = document.getElementById('sucesso-content');
    const uid = <?= json_encode((string)($uid ?? ''), JSON_HEX_TAG | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_HEX_AMP) ?>;
    let data = null;

    const r = await apiCall('/api/status?uid=' + encodeURIComponent(uid));
    if (r.success && r.compra) {
        data = {
            success: true, produto_nome: r.compra.produto_nome, codigo: r.compra.codigo,
            pais: r.compra.pais, isNetflix: (r.compra.produto || '').toLowerCase().startsWith('netflix'),
            phone_link: r.compra.phone_link, tv_link: r.compra.tv_link, expires: r.compra.expires
        };
    } else {
        try { data = JSON.parse(localStorage.getItem('sucesso_data') || 'null'); } catch (e) {}
    }

    if (!data) {
        el.innerHTML = `<div class="card" style="text-align:center;"><h2>Pedido realizado</h2><p style="color:var(--ink-sec);margin:10px 0 20px;">Verifique em Minhas Compras ou no Suporte Automático.</p><a href="?slug=${SLUG_PARAM}&page=marketplace" class="btn btn-coral">Voltar ao Marketplace</a></div>`;
        return;
    }

    let html = `
        <div class="card" style="padding:28px;text-align:center;margin-bottom:16px;">
            <div style="width:52px;height:52px;border-radius:50%;background:var(--verde-soft);color:var(--verde);display:flex;align-items:center;justify-content:center;font-size:1.5rem;margin:0 auto 12px;">✓</div>
            <h1 style="font-size:1.5rem;font-weight:700;">Assinatura ativada com sucesso</h1>
            <p style="color:var(--ink-sec);font-size:0.9rem;margin-top:4px;">${esc(data.produto_nome || '')}${data.pais ? ' · ' + esc(data.pais) : ''}</p>
            ${uid ? `<div style="margin-top:16px;padding:12px;border-radius:12px;background:var(--surface-card);border:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;gap:12px;text-align:left;"><div><span style="font-size:0.75rem;color:var(--ink-muted);display:block;">ID da compra</span><strong class="font-mono">${esc(uid)}</strong></div><button type="button" class="btn btn-stroke" data-copy="${esc(uid)}" onclick="copiarTexto(this.dataset.copy)">Copiar ID</button></div>` : ''}
        </div>
    `;

    if (data.isNetflix) {
        html += `<div class="card" style="margin-bottom:16px;">`;
        if (data.phone_link) {
            html += `
                <h3 style="font-size:1rem;font-weight:700;margin-bottom:6px;">Link para Celular (PHONE)</h3>
                <div class="code-box">${esc(data.phone_link)}</div>
                <div style="display:flex;gap:10px;margin-top:10px;flex-wrap:wrap;">
                    <a href="${esc(data.phone_link)}" target="_blank" class="btn btn-emerald">Abrir link celular</a>
                    <button type="button" class="btn btn-stroke" data-copy="${esc(data.phone_link)}" onclick="copiarTexto(this.dataset.copy)">Copiar link</button>
                </div>
            `;
        }
        if (data.tv_link) {
            html += `
                <div style="margin-top:20px;padding-top:16px;border-top:1px solid var(--border);">
                    <h3 style="font-size:1rem;font-weight:700;margin-bottom:6px;">Link para Smart TV (TV)</h3>
                    <div class="code-box">${esc(data.tv_link)}</div>
                    <div style="display:flex;gap:10px;margin-top:10px;flex-wrap:wrap;">
                        <a href="${esc(data.tv_link)}" target="_blank" class="btn btn-dark">Abrir link TV</a>
                        <button type="button" class="btn btn-stroke" data-copy="${esc(data.tv_link)}" onclick="copiarTexto(this.dataset.copy)">Copiar link</button>
                    </div>
                </div>
            `;
        }
        if (data.expires) {
            html += `<p style="font-size:0.8rem;color:var(--ink-muted);margin-top:14px;">Expira em: <strong>${esc(data.expires)}</strong></p>`;
        }
        html += `</div>`;
    } else if (data.codigo) {
        html += `
            <div class="card" style="text-align:center;margin-bottom:16px;">
                <div style="font-size:0.8rem;color:var(--ink-muted);margin-bottom:8px;">Código vinculado na TV</div>
                <div class="font-mono" style="font-size:2rem;font-weight:700;letter-spacing:0.3em;color:var(--coral);margin-bottom:12px;">${esc(data.codigo)}</div>
                <button type="button" class="btn btn-stroke" data-copy="${esc(data.codigo)}" onclick="copiarTexto(this.dataset.copy)">Copiar código</button>
            </div>
        `;
    }

    html += `
        <div style="display:flex;gap:12px;flex-wrap:wrap;">
            <a href="?slug=${SLUG_PARAM}&page=minhas-contas" class="btn btn-coral btn-lg" style="flex:1;">Ir para Minhas Compras</a>
            <a href="?slug=${SLUG_PARAM}&page=marketplace" class="btn btn-stroke btn-lg" style="flex:1;">Voltar ao Marketplace</a>
        </div>
    `;

    el.innerHTML = html;
    localStorage.removeItem('compra_atual');
    localStorage.removeItem('sucesso_data');
})();
<?php endif; ?>

<?php if ($page === 'minhas-contas'): ?>
(async () => {
    const el = document.getElementById('minhas-contas-content');
    const r = await apiCall('/api/minhas-contas');
    if (!r.success) {
        if (r.error === 'nao_autorizado') { limparSessao(); location.href = `?slug=${SLUG_PARAM}&page=login`; return; }
        el.innerHTML = '<div class="card" style="text-align:center;color:var(--vermelho);">Erro ao carregar suas compras.</div>';
        return;
    }

    const ativas = (r.compras || []).filter(c => {
        if (c.status_ativacao === 'expirada') return false;
        if (c.dias_garantia !== null && c.dias_garantia !== undefined && c.dias_garantia <= 0) return false;
        return true;
    });

    if (!ativas.length) {
        el.innerHTML = `
            <div class="card" style="text-align:center;padding:42px 20px;">
                <h2 style="font-size:1.2rem;font-weight:700;margin-bottom:6px;">Nenhuma assinatura ativa ainda</h2>
                <p style="color:var(--ink-sec);font-size:0.9rem;margin-bottom:18px;">As suas assinaturas compartilhadas aparecerão aqui.</p>
                <a href="?slug=${SLUG_PARAM}&page=marketplace" class="btn btn-coral">Ver vagas disponíveis</a>
            </div>
        `;
        return;
    }

    let html = '';
    for (const c of ativas) {
        const dataStr = c.criado_em ? new Date(c.criado_em).toLocaleDateString('pt-BR') : '—';
        const isNetflix = (c.produto || '').toLowerCase().startsWith('netflix');
        const statusMap = { ativa: 'Ativa', falha: 'Falha', pendente: 'Pendente', processando: 'Processando' };
        const renewBtn = (c.dias_garantia > 0 && c.dias_garantia <= 5)
            ? `<a href="?slug=${SLUG_PARAM}&page=produto&pid=${encodeURIComponent(c.produto || '')}" class="btn btn-emerald">Renovar 30 dias</a>` : '';

        let linksHtml = '';
        if (isNetflix && c.phone_link) {
            linksHtml = `
                <div style="margin-top:14px;padding-top:14px;border-top:1px solid var(--border);display:grid;gap:10px;">
                    <div class="code-box">${esc(c.phone_link)}</div>
                    <div style="display:flex;gap:8px;flex-wrap:wrap;">
                        <a href="${esc(c.phone_link)}" target="_blank" class="btn btn-emerald">Abrir link celular</a>
                        <button type="button" class="btn btn-stroke" data-copy="${esc(c.phone_link)}" onclick="copiarTexto(this.dataset.copy)">Copiar celular</button>
                        ${c.tv_link ? `<a href="${esc(c.tv_link)}" target="_blank" class="btn btn-dark">Abrir link TV</a><button type="button" class="btn btn-stroke" data-copy="${esc(c.tv_link)}" onclick="copiarTexto(this.dataset.copy)">Copiar TV</button>` : ''}
                    </div>
                </div>
            `;
        } else if (!isNetflix && c.codigo && c.status_ativacao === 'ativa') {
            linksHtml = `
                <div style="margin-top:14px;padding:12px;border-radius:12px;background:var(--surface-card);border:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;">
                    <div><span style="font-size:0.75rem;color:var(--ink-muted);display:block;">Código TV</span><strong class="font-mono" style="font-size:1.2rem;color:var(--coral);">${esc(c.codigo)}</strong></div>
                    <button type="button" class="btn btn-stroke" data-copy="${esc(c.codigo)}" onclick="copiarTexto(this.dataset.copy)">Copiar</button>
                </div>
            `;
        }

        html += `
            <div class="card" style="margin-bottom:16px;">
                <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;padding-bottom:12px;border-bottom:1px solid var(--border);flex-wrap:wrap;">
                    <div>
                        <h2 style="font-size:1.08rem;font-weight:700;">${esc(c.produto_nome)}</h2>
                        <div style="font-size:0.82rem;color:var(--ink-muted);margin-top:2px;">Compra em ${dataStr} · ${esc(c.valor_formatado)}${c.pais ? ' · ' + esc(c.pais) : ''}</div>
                    </div>
                    <span style="font-size:0.82rem;font-weight:700;color:${c.status_ativacao === 'ativa' ? 'var(--verde)' : 'var(--amber)'};">${statusMap[c.status_ativacao] || c.status_ativacao}</span>
                </div>
                <div style="display:flex;gap:16px;flex-wrap:wrap;margin-top:12px;font-size:0.84rem;">
                    <div><span style="color:var(--ink-muted);">ID:</span> <strong class="font-mono">${esc(c.uid)}</strong></div>
                    ${c.dias_garantia != null ? `<div><span style="color:var(--ink-muted);">Garantia:</span> <strong class="tabular-nums">${c.dias_garantia} dias</strong></div>` : ''}
                    <div><span style="color:var(--ink-muted);">Reativações:</span> <strong class="tabular-nums">${c.reativacoes_restantes}</strong></div>
                </div>
                ${linksHtml}
                <div style="display:flex;gap:10px;margin-top:16px;flex-wrap:wrap;">
                    <button type="button" class="btn btn-stroke" data-copy="${esc(c.uid)}" onclick="copiarTexto(this.dataset.copy)">Copiar ID</button>
                    <button type="button" class="btn btn-dark" data-uid="${esc(c.uid)}" onclick="irParaSuporte(this.dataset.uid)">Suporte Automático</button>
                    ${renewBtn}
                </div>
            </div>
        `;
    }
    el.innerHTML = html;
})();

function irParaSuporte(uid) {
    copiarTexto(uid);
    setTimeout(() => location.href = `?slug=${SLUG_PARAM}&page=suporte&uid=${encodeURIComponent(uid)}`, 500);
}
<?php endif; ?>

<?php if ($page === 'suporte'): ?>
async function consultarContaAuto() {
    esconderAlerta('sup-alert');
    const uid = document.getElementById('sup-uid').value.trim();
    const codigo = document.getElementById('sup-codigo').value.trim().toUpperCase();
    if (!uid) return mostrarAlerta('sup-alert', 'Digite a ID da compra');

    const btn = document.getElementById('sup-btn');
    const resultado = document.getElementById('sup-resultado');
    btn.disabled = true;
    btn.textContent = 'Processando...';
    resultado.innerHTML = '<div class="card"><div class="loading"><div class="spinner"></div>Verificando conta...</div></div>';

    const r = await apiCall('/api/suporte/auto', 'POST', { uid: uid, codigo: codigo });
    if (!r || !r.success) {
        btn.disabled = false;
        btn.textContent = 'Consultar Conta';
        resultado.innerHTML = '';
        const erros = {
            'compra_nao_encontrada': 'ID não encontrada.',
            'codigo_obrigatorio': 'Digite o novo código da sua TV.',
            'codigo_invalido': 'Código inválido. Digite 6 caracteres.',
            'sem_reativacoes': r?.motivo || 'Sem reativações restantes.',
            'nao_pode_reativar': r?.motivo || 'Não é possível reativar agora.',
            'ativacao_em_andamento': 'Ativação já em andamento.'
        };
        return mostrarAlerta('sup-alert', erros[r?.error] || r?.error || 'Erro desconhecido');
    }

    if (r.status === 'online') {
        btn.disabled = false;
        btn.textContent = 'Consultar Conta';
        resultado.innerHTML = `<div class="card"><h3 style="color:var(--verde);font-weight:700;">Conta ONLINE</h3><p style="color:var(--ink-sec);margin-top:6px;">${esc(r.produto_nome || '')} funcionando normalmente.</p></div>`;
        return;
    }

    if (r.status === 'processando') {
        resultado.innerHTML = '<div class="card"><div class="loading"><div class="spinner"></div>Reativando em segundo plano... Não feche esta página.</div></div>';
        let tent = 0;
        const iv = setInterval(async () => {
            tent++;
            if (tent > 25) {
                clearInterval(iv);
                btn.disabled = false;
                btn.textContent = 'Consultar Conta';
                resultado.innerHTML = `<div class="card"><h3>Ainda processando</h3><p style="margin:8px 0 14px;color:var(--ink-sec);">Confira em Minhas Compras em instantes.</p><a href="?slug=${SLUG_PARAM}&page=minhas-contas" class="btn btn-coral">Minhas Compras</a></div>`;
                return;
            }
            const check = await apiCall('/api/status?uid=' + encodeURIComponent(uid));
            if (check.success && check.compra) {
                const c = check.compra;
                if (c.status_ativacao === 'ativa') {
                    clearInterval(iv);
                    btn.disabled = false;
                    btn.textContent = 'Consultar Conta';
                    let extra = '';
                    if ((c.produto || '').toLowerCase().startsWith('netflix') && c.phone_link) {
                        extra = `<div class="code-box" style="margin-top:12px;">${esc(c.phone_link)}</div><div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;"><a href="${esc(c.phone_link)}" target="_blank" class="btn btn-emerald">Abrir link celular</a><button type="button" class="btn btn-stroke" data-copy="${esc(c.phone_link)}" onclick="copiarTexto(this.dataset.copy)">Copiar link celular</button>${c.tv_link ? `<a href="${esc(c.tv_link)}" target="_blank" class="btn btn-dark">Abrir link TV</a><button type="button" class="btn btn-stroke" data-copy="${esc(c.tv_link)}" onclick="copiarTexto(this.dataset.copy)">Copiar link TV</button>` : ''}</div>`;
                    } else if (c.codigo) {
                        extra = `<div class="font-mono" style="font-size:1.5rem;font-weight:700;color:var(--coral);margin-top:12px;">${esc(c.codigo)}</div>`;
                    }
                    resultado.innerHTML = `<div class="card"><h3 style="color:var(--verde);font-weight:700;">Reativado com sucesso</h3><p style="color:var(--ink-sec);">${esc(c.produto_nome || '')}</p>${extra}</div>`;
                } else if (c.status_ativacao === 'falha') {
                    clearInterval(iv);
                    btn.disabled = false;
                    btn.textContent = 'Consultar Conta';
                    resultado.innerHTML = '<div class="card" style="color:var(--vermelho);font-weight:700;">Falha na reativação. Contate o suporte.</div>';
                }
            }
        }, 4000);
    }
}
<?php endif; ?>
</script>
</body>
</html>
