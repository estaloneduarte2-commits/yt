# main.py
# ============================================================
# Entry point do RevendaBot
# ============================================================

# 🕐 TIMEZONE — precisa vir ANTES de qualquer import
import os
import time as _time

os.environ['TZ'] = 'America/Sao_Paulo'
try:
    _time.tzset()
except AttributeError:
    pass

import sys
import signal
import logging
import shutil
import warnings
from pathlib import Path
from datetime import datetime, time as dt_time

import httpx  # necessário para configurar limits do pool

# 🆕 Silenciar warnings do PTB
from telegram.warnings import PTBUserWarning
warnings.filterwarnings("ignore", category=PTBUserWarning)

from telegram import BotCommand, Update
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ConversationHandler,
    filters,
)
from telegram.request import HTTPXRequest

from config import (
    BOT_TOKEN,
    DEV_ID,
    BOT_NAME,
    VERSION,
    DB_PATH,
    validar_config,
)

from handlers import dev_handlers
from handlers import revenda_handlers
from handlers import uploader
from api.server import start_api_server_thread

# 🆕 Import do gerenciador de mensalidade
from core import mensalidade_manager


# ============================================================
# CARREGAR ENGINES
# ============================================================

def carregar_engines():
    print("📦 Carregando engines...", flush=True)
    engines = [
        ("HBO", "handlers.hbomax.cookie_engine"),
        ("Crunchyroll", "handlers.crunchyroll.cookie_engine"),
        ("Netflix", "handlers.netflix.cookie_engine"),
        ("Prime Video", "handlers.primevideo.cookie_engine"),
        ("Claro TV+", "handlers.clarotv.cookie_engine"),
    ]
    for nome, modulo in engines:
        try:
            __import__(modulo)
            print(f"✅ Engine {nome} carregado", flush=True)
        except Exception as e:
            print(f"⚠️ Engine {nome} falhou: {e}", flush=True)


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("telegram").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


# ============================================================
# BANNER
# ============================================================

def banner():
    print()
    print("=" * 64)
    print(f"  🤖 {BOT_NAME} v{VERSION}")
    print("=" * 64)
    print(f"  Dev ID  : {DEV_ID}")
    print(f"  Horário : {datetime.now().strftime('%d/%m/%Y %H:%M:%S')} (Brasília)")
    print("=" * 64)
    print()


# ============================================================
# 🆕 MIGRAÇÃO NO STARTUP
# ============================================================

def rodar_migracoes_startup():
    """
    Roda as migrações do sistema:
      1. Mensalidade (existente)
      2. Payment descentralizado (novo)
    É IDEMPOTENTE — pode rodar várias vezes sem problema.
    """
    # ── 1. Mensalidade ──
    try:
        from core.migrations_mensalidade import rodar_migracoes
        resultado = rodar_migracoes()

        if resultado.get("ok"):
            print("✅ Migração de mensalidade OK", flush=True)
        else:
            print(f"⚠️ Migração falhou: {resultado.get('erro')}", flush=True)

        # Também migra revendas antigas (coloca em aguardando_ativacao)
        try:
            mig = mensalidade_manager.migrar_revendas_existentes()
            print(f"✅ Revendas migradas: {mig.get('migradas', 0)} | Puladas: {mig.get('puladas', 0)}", flush=True)
        except Exception as e:
            print(f"⚠️ Erro ao migrar revendas: {e}", flush=True)

    except Exception as e:
        print(f"❌ Erro na migração de startup: {e}", flush=True)

    # ── 2. 🆕 PAYMENT ──
    try:
        from core.migrations_payment import rodar_migracoes_payment
        res = rodar_migracoes_payment()

        if res.get("ok"):
            d = res.get("detalhes", {})
            print(
                f"✅ Migração de payment OK "
                f"(payment_module={d.get('coluna_payment_module')}, "
                f"creds_json={d.get('coluna_payment_creds_json')}, "
                f"creds_migradas={d.get('credenciais_migradas', 0)})",
                flush=True,
            )
        else:
            print(f"⚠️ Migração de payment falhou: {res.get('erro')}", flush=True)

    except Exception as e:
        print(f"❌ Erro na migração de payment: {e}", flush=True)


# ============================================================
# JOBS AUTOMÁTICOS
# ============================================================

async def job_limpar_pendentes(context):
    try:
        from core import database as db
        marcadas = db.limpar_compras_pendentes(dias=1)
        deletadas = db.deletar_compras_expiradas(dias=30)
        if marcadas > 0 or deletadas > 0:
            print(f"🧹 JOB limpar_pendentes: {marcadas} expiradas, {deletadas} deletadas", flush=True)
    except Exception as e:
        print(f"❌ Erro no job limpar_pendentes: {e}", flush=True)


async def job_backup(context):
    try:
        from core import database as db
        backup_dir = DB_PATH.parent / "backups"
        backup_dir.mkdir(exist_ok=True)
        agora = datetime.now().strftime("%Y-%m-%d_%H-%M")
        nome_arquivo = f"bot_{agora}.db"
        destino = backup_dir / nome_arquivo
        shutil.copy2(DB_PATH, destino)
        tamanho = destino.stat().st_size
        _limpar_backups_antigos(backup_dir, manter=7)

        if tamanho < 1024: tam_str = f"{tamanho} B"
        elif tamanho < 1024 * 1024: tam_str = f"{tamanho / 1024:.1f} KB"
        else: tam_str = f"{tamanho / (1024 * 1024):.2f} MB"

        with open(destino, "rb") as f:
            await context.bot.send_document(
                chat_id=DEV_ID, document=f, filename=nome_arquivo,
                caption=f"📦 *BACKUP AUTOMÁTICO*\n\n📅 {datetime.now().strftime('%d/%m/%Y %H:%M')}\n📄 `{nome_arquivo}`\n💾 {tam_str}",
                parse_mode="Markdown",
            )
        print(f"💾 JOB backup: enviado {nome_arquivo} ({tam_str})", flush=True)
        db.add_log(acao="backup_automatico", detalhes=f"Arquivo={nome_arquivo}, Tamanho={tamanho}")
    except Exception as e:
        print(f"❌ Erro no job backup: {e}", flush=True)
        try:
            await context.bot.send_message(chat_id=DEV_ID, text=f"❌ *Erro no backup automático*\n\n`{str(e)[:200]}`", parse_mode="Markdown")
        except Exception:
            pass


def _limpar_backups_antigos(backup_dir: Path, manter: int = 7):
    try:
        backups = sorted(backup_dir.glob("bot_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in backups[manter:]:
            try:
                old.unlink()
                print(f"🗑️ Backup antigo removido: {old.name}", flush=True)
            except Exception:
                pass
    except Exception as e:
        print(f"⚠️ Erro ao limpar backups antigos: {e}", flush=True)


async def job_backup_startup(context):
    try:
        backup_dir = DB_PATH.parent / "backups"
        backup_dir.mkdir(exist_ok=True)
        hoje = datetime.now().strftime("%Y-%m-%d")
        backups_hoje = list(backup_dir.glob(f"bot_{hoje}_*.db"))
        if backups_hoje:
            print(f"✅ Backup de hoje já existe ({len(backups_hoje)} arquivo)", flush=True)
            return
        print("🔄 Backup de hoje não existe — fazendo agora...", flush=True)
        await job_backup(context)
    except Exception as e:
        print(f"⚠️ Erro no backup_startup: {e}", flush=True)


# ============================================================
# 🆕 JOB: AVISO DE MENSALIDADE
# ============================================================

async def job_avisar_mensalidade(context):
    """
    Roda 1x por dia às 09:00.
    - Avisa revendas que vencem em 3 dias
    - Avisa revendas que vencem HOJE
    """
    try:
        avisos = mensalidade_manager.revendas_para_aviso()

        if not avisos:
            print("✅ JOB avisar_mensalidade: nenhum aviso a enviar", flush=True)
            return

        enviados = 0
        falhas = 0

        for item in avisos:
            revenda = item["revenda"]
            info = item["info"]
            tipo = item["tipo"]

            dias = info.get("dias_restantes", 0)
            venc = mensalidade_manager.texto_vencimento(info.get("vencimento"))
            valor = info.get("valor", 0)

            if tipo == "aviso_hoje":
                texto = (
                    f"⚠️ *MENSALIDADE VENCE HOJE*\n\n"
                    f"📅 Vencimento: *{venc}*\n"
                    f"💵 Valor: *{mensalidade_manager.formatar_moeda(valor)}*\n\n"
                    f"Pague hoje pra evitar bloqueio das vendas.\n\n"
                    f"Use o botão *💳 Mensalidade* no painel."
                )
            else:
                texto = (
                    f"🔔 *MENSALIDADE VENCE EM {dias} DIAS*\n\n"
                    f"📅 Vencimento: *{venc}*\n"
                    f"💵 Valor: *{mensalidade_manager.formatar_moeda(valor)}*\n\n"
                    f"Regularize antes do vencimento pra evitar bloqueio.\n\n"
                    f"Use o botão *💳 Mensalidade* no painel."
                )

            try:
                await context.bot.send_message(
                    chat_id=revenda["telegram_id"],
                    text=texto,
                    parse_mode="Markdown",
                )
                enviados += 1

                from core import database as db
                db.add_log(
                    acao="aviso_mensalidade",
                    detalhes=f"Tipo={tipo}, Venc={venc}",
                    revenda_id=revenda["id"],
                )
            except Exception as e:
                print(f"⚠️ Falha ao avisar {revenda['slug']}: {e}", flush=True)
                falhas += 1

        print(f"📢 JOB avisar_mensalidade: {enviados} enviados, {falhas} falhas", flush=True)

    except Exception as e:
        print(f"❌ Erro no job avisar_mensalidade: {e}", flush=True)


# ============================================================
# 🆕 JOB: PROCESSAR VENCIDAS
# ============================================================

async def job_processar_vencidas(context):
    """
    Roda 1x por dia à meia-noite.
    Marca como 'vencida' quem passou do vencimento.
    """
    try:
        from core import database as db

        marcadas = db.mens_processar_vencidas()

        if not marcadas:
            print("✅ JOB processar_vencidas: nenhuma nova vencida", flush=True)
            return

        print(f"🔴 JOB processar_vencidas: {len(marcadas)} revenda(s) marcada(s) como vencida(s)", flush=True)

        for r in marcadas:
            try:
                await context.bot.send_message(
                    chat_id=r["telegram_id"],
                    text=(
                        f"🔴 *MENSALIDADE VENCIDA*\n\n"
                        f"Sua mensalidade venceu e suas *vendas foram bloqueadas*.\n\n"
                        f"💵 Regularize o quanto antes pra liberar novamente.\n\n"
                        f"Use o botão *💰 Pagar Mensalidade* no painel."
                    ),
                    parse_mode="Markdown",
                )
            except Exception:
                pass

        # Avisa o DEV
        try:
            lista = "\n".join([f"• `{r['slug']}` — {r['nome']}" for r in marcadas[:10]])
            if len(marcadas) > 10:
                lista += f"\n• ... e mais {len(marcadas) - 10}"

            await context.bot.send_message(
                chat_id=DEV_ID,
                text=f"🔴 *{len(marcadas)} REVENDA(S) VENCIDA(S)*\n\n{lista}\n\nUse `/dev` → 💰 Mensalidades pra gerenciar.",
                parse_mode="Markdown",
            )
        except Exception:
            pass

    except Exception as e:
        print(f"❌ Erro no job processar_vencidas: {e}", flush=True)


# ============================================================
# POST_INIT
# ============================================================

async def post_init(app: Application):
    comandos = [
        BotCommand("start", "🚀 Iniciar"),
        BotCommand("painel", "📊 Meu painel"),
        BotCommand("vendas", "🛒 Últimas vendas"),
        BotCommand("precos", "💰 Ver preços"),
        BotCommand("link", "🔗 Meus links"),
        BotCommand("suporte", "💬 Falar com suporte"),
        BotCommand("mensalidade", "💳 Minha mensalidade"),
    ]

    try:
        await app.bot.set_my_commands(comandos)
        print("✅ Comandos do menu configurados")
    except Exception as e:
        print(f"⚠️ Erro ao configurar menu: {e}")

    if app.job_queue:
        # Jobs existentes
        app.job_queue.run_repeating(job_limpar_pendentes, interval=6 * 60 * 60, first=60, name="limpar_pendentes")
        print("✅ Job 'limpar_pendentes' agendado (a cada 6h)")

        app.job_queue.run_daily(job_backup, time=dt_time(hour=3, minute=0, second=0), name="backup_diario")
        print("✅ Job 'backup_diario' agendado (03:00 Brasília)")

        app.job_queue.run_once(job_backup_startup, when=30, name="backup_startup")
        print("✅ Job 'backup_startup' agendado (roda 30s após ligar)")

        # 🆕 Jobs de mensalidade
        app.job_queue.run_daily(
            job_avisar_mensalidade,
            time=dt_time(hour=9, minute=0, second=0),
            name="avisar_mensalidade",
        )
        print("✅ Job 'avisar_mensalidade' agendado (09:00 Brasília)")

        app.job_queue.run_daily(
            job_processar_vencidas,
            time=dt_time(hour=0, minute=5, second=0),
            name="processar_vencidas",
        )
        print("✅ Job 'processar_vencidas' agendado (00:05 Brasília)")

        # Roda processar_vencidas 1x no startup (se o bot ficou desligado)
        app.job_queue.run_once(
            job_processar_vencidas,
            when=120,
            name="processar_vencidas_startup",
        )
        print("✅ Job 'processar_vencidas_startup' agendado (roda 2min após ligar)")

    else:
        print("⚠️ JobQueue não disponível — jobs NÃO foram agendados")

    try:
        agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

        # Estatísticas de mensalidade
        try:
            from core import database as db
            mens_stats = db.mens_stats_globais()
            mens_txt = (
                f"\n💰 *Mensalidades:*\n"
                f"  ⏸ Aguardando: {mens_stats.get('aguardando', 0)}\n"
                f"  🟢 Em dia: {mens_stats.get('em_dia', 0)}\n"
                f"  🔴 Vencidas: {mens_stats.get('vencidas', 0)}"
            )
        except Exception:
            mens_txt = ""

        # 🆕 Estatísticas de pagamento por módulo
        try:
            from core import database as db
            pay_stats = db.stats_pagamentos()
            pm = pay_stats.get("por_modulo", {})
            pay_txt = (
                f"\n💳 *Módulos de pagamento:*\n"
                f"  MisticPay: {pm.get('mistic', 0)}\n"
                f"  Stripe: {pm.get('stripe', 0)}"
            )
        except Exception:
            pay_txt = ""

        await app.bot.send_message(
            chat_id=DEV_ID,
            text=(
                f"🤖 *Bot iniciado!*\n\n"
                f"✅ Versão {VERSION}\n"
                f"🕐 {agora}\n"
                f"{mens_txt}\n"
                f"{pay_txt}\n\n"
                f"🔄 Jobs agendados:\n"
                f"  🧹 Limpeza: a cada 6h\n"
                f"  💾 Backup: diário às 03:00\n"
                f"  📢 Aviso mensalidade: diário às 09:00\n"
                f"  🔴 Processar vencidas: diário às 00:05\n\n"
                f"Envie /dev pra acessar o painel."
            ),
            parse_mode="Markdown",
        )
    except Exception as e:
        print(f"⚠️ Não foi possível notificar o DEV: {e}")


# ============================================================
# HANDLER DE ERRO
# ============================================================

async def on_error(update: object, context):
    logger.error(f"Exception: {context.error}", exc_info=context.error)
    try:
        from telegram import Update as TGUpdate
        if isinstance(update, TGUpdate) and update.effective_user:
            user_id = update.effective_user.id
            if user_id == DEV_ID:
                msg = str(context.error)[:500]
                await context.bot.send_message(
                    chat_id=DEV_ID, text=f"❌ *Erro no bot:*\n\n`{msg}`", parse_mode="Markdown"
                )
    except Exception:
        pass


# ============================================================
# HANDLER DE MENSAGENS LIVRES
# ============================================================

async def on_message_livre(update: Update, context):
    user = update.effective_user
    if not user:
        return

    if user.id == DEV_ID and context.user_data.get("broadcast_modo"):
        return await dev_handlers.broadcast_enviar(update, context)

    if context.user_data.get("suporte_modo"):
        return await revenda_handlers.suporte_enviar(update, context)

    if context.user_data.get("busca_modo"):
        return await revenda_handlers.receber_busca(update, context)

    return


# ============================================================
# CONSTRUIR APPLICATION — POOL SEPARADO
# ============================================================

def build_app() -> Application:
    # Pool principal (envio de mensagens normais)
    request = HTTPXRequest(
        connection_pool_size=8,
        connect_timeout=15,
        read_timeout=30,
        write_timeout=30,
    )

    # Pool exclusivo do polling — sem keepalive, evita ReadError
    get_updates_request = HTTPXRequest(
        connection_pool_size=1,
        connect_timeout=15,
        read_timeout=30,
        write_timeout=30,
        httpx_kwargs={
            "limits": httpx.Limits(
                max_connections=1,
                max_keepalive_connections=0,
            )
        },
    )

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .request(request)
        .get_updates_request(get_updates_request)
        .post_init(post_init)
        .build()
    )

    # COMANDO /start
    app.add_handler(CommandHandler("start", dev_handlers.cmd_start))

    # COMANDOS DO DEV
    app.add_handler(CommandHandler("dev", dev_handlers.dev_painel))
    app.add_handler(CommandHandler("listar_revendas", dev_handlers.listar_revendas))
    app.add_handler(CommandHandler("stats", dev_handlers.stats_globais))
    app.add_handler(CommandHandler("upload", dev_handlers.upload_info))
    app.add_handler(CommandHandler("test_mistic", dev_handlers.test_mistic))
    app.add_handler(CommandHandler("revendas", dev_handlers.cmd_revendas))
    app.add_handler(CommandHandler("statsall", dev_handlers.cmd_stats_all))
    app.add_handler(CommandHandler("statsrevenda", dev_handlers.cmd_statsrevenda))
    app.add_handler(CommandHandler("vendasdodia", dev_handlers.cmd_vendas_hoje))
    app.add_handler(CommandHandler("buscar", dev_handlers.cmd_buscar))
    app.add_handler(CommandHandler("acerto", dev_handlers.cmd_acerto))
    app.add_handler(CommandHandler("limpar_pendentes", dev_handlers.cmd_limpar_pendentes))
    app.add_handler(CommandHandler("backup", dev_handlers.cmd_backup))
    app.add_handler(CommandHandler("rev_set_janela", dev_handlers.rev_set_janela))
    app.add_handler(CommandHandler("rev_set_max_reativ", dev_handlers.rev_set_max_reativ))
    app.add_handler(CommandHandler("rev_set_mistic", dev_handlers.rev_set_mistic))
    app.add_handler(CommandHandler("rev_set_link_suporte", dev_handlers.rev_set_link_suporte))
    app.add_handler(CommandHandler("rev_set_link_grupo", dev_handlers.rev_set_link_grupo))
    app.add_handler(CommandHandler("rev_set_preco", dev_handlers.rev_set_preco))

    # COMANDOS DA REVENDA
    app.add_handler(CommandHandler("painel", revenda_handlers.cmd_painel))
    app.add_handler(CommandHandler("vendas", revenda_handlers.cmd_vendas))
    app.add_handler(CommandHandler("venda", revenda_handlers.cmd_venda))
    app.add_handler(CommandHandler("consultar", revenda_handlers.cmd_consultar))
    app.add_handler(CommandHandler("reativar", revenda_handlers.cmd_reativar))
    app.add_handler(CommandHandler("precos", revenda_handlers.cmd_precos))
    app.add_handler(CommandHandler("link", revenda_handlers.cmd_link))
    app.add_handler(CommandHandler("suporte", revenda_handlers.cmd_suporte))
    app.add_handler(CommandHandler("meuacerto", revenda_handlers.cmd_meu_acerto))
    app.add_handler(CommandHandler("acertohist", revenda_handlers.cmd_acerto_hist))
    app.add_handler(CommandHandler("estatisticas", revenda_handlers.cmd_estatisticas))
    app.add_handler(CommandHandler("historico", revenda_handlers.cmd_historico))
    app.add_handler(CommandHandler("venda_manual", revenda_handlers.cmd_venda_manual))
    app.add_handler(CommandHandler("buscar", revenda_handlers.buscar_start))
    app.add_handler(CommandHandler("mensalidade", revenda_handlers.cmd_mensalidade))

    # CONVERSA: NOVA REVENDA
    conv_nova_revenda = ConversationHandler(
        entry_points=[
            CommandHandler("nova_revenda", dev_handlers.nova_revenda_start),
            CallbackQueryHandler(dev_handlers.nova_revenda_start, pattern=r"^dev_nova_revenda$"),
        ],
        states={
            dev_handlers.REV_SLUG: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.rev_slug)],
            dev_handlers.REV_NOME: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.rev_nome)],
            dev_handlers.REV_TELEGRAM_ID: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.rev_telegram_id)],
            dev_handlers.REV_MISTIC_CI: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.rev_mistic_ci)],
            dev_handlers.REV_MISTIC_CS: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.rev_mistic_cs)],
            dev_handlers.REV_LINK_SUPORTE: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.rev_link_suporte)],
            dev_handlers.REV_LINK_GRUPO: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.rev_link_grupo)],
            dev_handlers.REV_JANELA: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.rev_janela)],
            dev_handlers.REV_CONFIRMAR: [CallbackQueryHandler(dev_handlers.rev_confirmar, pattern=r"^rev_confirmar_")],
        },
        fallbacks=[CommandHandler("cancelar", dev_handlers.cancelar_conversa)],
        allow_reentry=True,
    )
    app.add_handler(conv_nova_revenda)

    # CONVERSA: VENDA MANUAL
    conv_venda_manual = ConversationHandler(
        entry_points=[
            CommandHandler("venda_manual", revenda_handlers.cmd_venda_manual),
            CallbackQueryHandler(revenda_handlers.venda_manual_start, pattern=r"^rev_manual_start$"),
        ],
        states={
            revenda_handlers.MANUAL_PRODUTO: [CallbackQueryHandler(revenda_handlers.venda_manual_pick, pattern=r"^rev_manual_pick_")],
            revenda_handlers.MANUAL_CODIGO: [MessageHandler(filters.TEXT & ~filters.COMMAND, revenda_handlers.receber_codigo_manual)]
        },
        fallbacks=[CommandHandler("cancelar", revenda_handlers.cancelar_conversa)],
        allow_reentry=True,
    )
    app.add_handler(conv_venda_manual)

    # CONVERSA: BUSCA DE VENDAS
    conv_busca = ConversationHandler(
        entry_points=[CallbackQueryHandler(revenda_handlers.buscar_start, pattern=r"^rev_buscar_btn$")],
        states={99: [MessageHandler(filters.TEXT & ~filters.COMMAND, revenda_handlers.receber_busca)]},
        fallbacks=[CommandHandler("cancelar", revenda_handlers.cancelar_conversa)],
        allow_reentry=True,
    )
    app.add_handler(conv_busca)

    # CONVERSA: REATIVAÇÃO
    conv_reativar = ConversationHandler(
        entry_points=[CallbackQueryHandler(revenda_handlers.reativar_modo_nova, pattern=r"^rev_reat_modo_nova_")],
        states={revenda_handlers.REAT_CAMPO_CODIGO: [MessageHandler(filters.TEXT & ~filters.COMMAND, revenda_handlers.receber_codigo_novo)]},
        fallbacks=[CommandHandler("cancelar", revenda_handlers.cancelar_conversa)],
        allow_reentry=True,
    )
    app.add_handler(conv_reativar)

    # CONVERSA: EDITAR PREÇO (REVENDA)
    conv_preco_edit = ConversationHandler(
        entry_points=[CallbackQueryHandler(revenda_handlers.preco_edit_start, pattern=r"^rev_preco_edit$")],
        states={
            revenda_handlers.PRECO_PRODUTO: [CallbackQueryHandler(revenda_handlers.preco_pick, pattern=r"^rev_preco_pick_|^rev_precos$")],
            revenda_handlers.PRECO_VALOR: [MessageHandler(filters.TEXT & ~filters.COMMAND, revenda_handlers.preco_receber_valor)],
        },
        fallbacks=[CommandHandler("cancelar", revenda_handlers.cancelar_conversa)],
        allow_reentry=True,
    )
    app.add_handler(conv_preco_edit)

    # CONVERSA: AJUSTE EM MASSA
    conv_preco_ajuste = ConversationHandler(
        entry_points=[CallbackQueryHandler(revenda_handlers.preco_ajuste_start, pattern=r"^rev_preco_ajuste$")],
        states={
            revenda_handlers.PRECO_PRODUTO: [CallbackQueryHandler(revenda_handlers.preco_ajuste_pick, pattern=r"^rev_ajuste_pick_|^rev_precos$")],
            revenda_handlers.PRECO_VALOR: [MessageHandler(filters.TEXT & ~filters.COMMAND, revenda_handlers.preco_ajuste_aplicar)],
        },
        fallbacks=[CommandHandler("cancelar", revenda_handlers.cancelar_conversa)],
        allow_reentry=True,
    )
    app.add_handler(conv_preco_ajuste)

    # ════════════════════════════════════════════════
    # CONVERSAS DO PAINEL DE EDIÇÃO (DEV)
    # ════════════════════════════════════════════════

    conv_edit_nome = ConversationHandler(
        entry_points=[CallbackQueryHandler(dev_handlers.edit_nome_start, pattern=r"^dev_edit_nome_")],
        states={dev_handlers.EDIT_NOME: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.edit_nome_receber)]},
        fallbacks=[CommandHandler("cancelar", dev_handlers.cancelar_conversa)],
        allow_reentry=True,
    )
    app.add_handler(conv_edit_nome)

    conv_edit_precos = ConversationHandler(
        entry_points=[CallbackQueryHandler(dev_handlers.edit_precos_start, pattern=r"^dev_edit_precos_")],
        states={
            dev_handlers.EDIT_PRECO_PRODUTO: [CallbackQueryHandler(dev_handlers.edit_precos_pick, pattern=r"^dev_edit_pick_")],
            dev_handlers.EDIT_PRECO_VALOR: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.edit_precos_valor)],
        },
        fallbacks=[CommandHandler("cancelar", dev_handlers.cancelar_conversa)],
        allow_reentry=True,
    )
    app.add_handler(conv_edit_precos)

    conv_edit_suporte = ConversationHandler(
        entry_points=[CallbackQueryHandler(dev_handlers.edit_suporte_start, pattern=r"^dev_edit_suporte_")],
        states={dev_handlers.EDIT_LINK_SUPORTE: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.edit_suporte_receber)]},
        fallbacks=[CommandHandler("cancelar", dev_handlers.cancelar_conversa)],
        allow_reentry=True,
    )
    app.add_handler(conv_edit_suporte)

    conv_edit_grupo = ConversationHandler(
        entry_points=[CallbackQueryHandler(dev_handlers.edit_grupo_start, pattern=r"^dev_edit_grupo_")],
        states={dev_handlers.EDIT_LINK_GRUPO: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.edit_grupo_receber)]},
        fallbacks=[CommandHandler("cancelar", dev_handlers.cancelar_conversa)],
        allow_reentry=True,
    )
    app.add_handler(conv_edit_grupo)

    # ════════════════════════════════════════════════
    # 🆕 CONVERSA: EDITAR MÓDULO DE PAGAMENTO (DEV)
    # ════════════════════════════════════════════════
    conv_edit_paymod = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(
                dev_handlers.paymod_pick_start,
                # ✅ CORRIGIDO: aceita dev_paymod_pick_<id>_<module_name>
                pattern=r"^dev_paymod_pick_\d+_[a-z]+$",
            ),
        ],
        states={
            dev_handlers.EDIT_PAYMENT_CREDS: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    dev_handlers.paymod_receber_credencial,
                )
            ],
        },
        fallbacks=[CommandHandler("cancelar", dev_handlers.cancelar_conversa)],
        allow_reentry=True,
    )
    app.add_handler(conv_edit_paymod)

    conv_edit_reac = ConversationHandler(
        entry_points=[CallbackQueryHandler(dev_handlers.edit_reac_start, pattern=r"^dev_edit_reac_")],
        states={
            dev_handlers.EDIT_JANELA: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.edit_janela_receber)],
            dev_handlers.EDIT_MAX_REATIV: [MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.edit_max_reativ_receber)],
        },
        fallbacks=[CommandHandler("cancelar", dev_handlers.cancelar_conversa)],
        allow_reentry=True,
    )
    app.add_handler(conv_edit_reac)

    # ════════════════════════════════════════════════
    # 🆕 CONVERSA: EDITAR VALOR DA MENSALIDADE (DEV)
    # ════════════════════════════════════════════════
    conv_edit_mens = ConversationHandler(
        entry_points=[CallbackQueryHandler(dev_handlers.mens_edit_start, pattern=r"^dev_mens_edit_")],
        states={
            dev_handlers.EDIT_MENS_VALOR: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, dev_handlers.mens_edit_receber)
            ],
        },
        fallbacks=[CommandHandler("cancelar", dev_handlers.cancelar_conversa)],
        allow_reentry=True,
    )
    app.add_handler(conv_edit_mens)

    # CALLBACKS
    app.add_handler(CallbackQueryHandler(dev_handlers.dev_callback_router, pattern=r"^dev_"))
    app.add_handler(CallbackQueryHandler(revenda_handlers.rev_callback_router, pattern=r"^rev_"))

    # UPLOAD DE COOKIES
    app.add_handler(MessageHandler(filters.Document.ALL & filters.User(DEV_ID), uploader.handle_cookie_document))

    # MENSAGENS LIVRES
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message_livre))

    # ERROS
    app.add_error_handler(on_error)

    return app
def main():
    banner()

    if not validar_config():
        print("❌ Configuração inválida. Corrija o config.py e reinicie.")
        sys.exit(1)

    # 🆕 Roda migrações ANTES de tudo (mensalidade + payment)
    print("🗄️ Rodando migrações...", flush=True)
    rodar_migracoes_startup()

    carregar_engines()

    try:
        from core import activation_manager
        activation_manager.iniciar_worker_limpeza_cookies(intervalo_seg=31536000, delay_inicial_seg=31536000)
    except Exception as e:
        print(f"⚠️ Worker de limpeza de cookies não iniciado: {e}", flush=True)

    print()
    print("🌐 Iniciando API HTTP...")
    api_thread = start_api_server_thread()

    print("🤖 Construindo bot do Telegram...")
    app = build_app()

    def _shutdown(sig, frame):
        print("\n🛑 Sinal recebido. Encerrando...")
        try:
            app.stop_running()
        except Exception:
            pass

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    print("✅ Bot pronto! Aguardando mensagens...\n")
    try:
        app.run_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=True,
            poll_interval=2.0,
            timeout=30,
        )
    except KeyboardInterrupt:
        print("\n🛑 Interrompido pelo usuário.")
    except Exception as e:
        print(f"\n❌ Erro no polling: {e}")
        sys.exit(1)

    print("👋 Bot encerrado.")


# ============================================================
# ENTRY
# ============================================================

if __name__ == "__main__":
    main()