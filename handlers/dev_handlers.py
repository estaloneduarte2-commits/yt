# handlers/dev_handlers.py
# ============================================================
# Painel DEV — comandos administrativos do bot
# ============================================================

import os
import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes, ConversationHandler

from config import DEV_ID, get_nome_produto, listar_produtos, PRODUTOS, DB_PATH
from core import database as db
from core import price_manager
from core import mensalidade_manager
from payment import listar_modulos, get_module, existe_modulo


# ============================================================
# ESTADOS DA CONVERSA
# ============================================================

(
    REV_SLUG,
    REV_NOME,
    REV_TELEGRAM_ID,
    REV_MISTIC_CI,
    REV_MISTIC_CS,
    REV_LINK_SUPORTE,
    REV_LINK_GRUPO,
    REV_JANELA,
    REV_CONFIRMAR,
    # Estados de Edição
    EDIT_NOME,
    EDIT_PRECO_PRODUTO,
    EDIT_PRECO_VALOR,
    EDIT_LINK_SUPORTE,
    EDIT_LINK_GRUPO,
    EDIT_MISTIC_CI,
    EDIT_MISTIC_CS,
    EDIT_JANELA,
    EDIT_MAX_REATIV,
    # 🆕 Estados de Mensalidade
    EDIT_MENS_VALOR,
    # 🆕 PAYMENT — edição de credenciais do módulo escolhido
    EDIT_PAYMENT_CREDS,
) = range(20)


# ============================================================
# HELPERS
# ============================================================

def _fmt_moeda(v) -> str:
    try:
        return f"R$ {float(v):.2f}".replace(".", ",")
    except Exception:
        return "R$ 0,00"


def _esc(s) -> str:
    if s is None:
        return ""
    chars = r"_*[]()~`>#+-=|{}.!"
    return "".join(f"\\{c}" if c in chars else c for c in str(s))


def _is_dev(update: Update) -> bool:
    user = update.effective_user
    if not user:
        return False
    return user.id == DEV_ID


def _fmt_bytes(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.2f} MB"


async def _send(update: Update, texto: str, keyboard=None, parse_mode="Markdown"):
    markup = InlineKeyboardMarkup(keyboard) if keyboard else None

    if update.callback_query:
        try:
            await update.callback_query.edit_message_text(
                texto, reply_markup=markup, parse_mode=parse_mode
            )
            return
        except Exception:
            pass

    msg = update.message or (update.callback_query.message if update.callback_query else None)
    if msg:
        try:
            await msg.reply_text(texto, reply_markup=markup, parse_mode=parse_mode)
        except Exception:
            await msg.reply_text(texto, reply_markup=markup)


async def _negar(update: Update):
    msg = update.message or (update.callback_query.message if update.callback_query else None)
    if msg:
        await msg.reply_text("🚫 Comando restrito ao DEV.")


# ============================================================
# /start
# ============================================================

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return

    if user.id == DEV_ID:
        return await cmd_dev(update, context)

    revenda = db.get_revenda_por_telegram(user.id)
    if revenda:
        from handlers.revenda_handlers import painel_revenda
        return await painel_revenda(update, context, revenda)

    texto = (
        "👋 *Bem-vindo ao RevendaBot!*\n\n"
        "Você não tem uma revenda cadastrada.\n"
        "Fale com o suporte pra criar a sua."
    )
    await _send(update, texto)


# ============================================================
# /dev — PAINEL PRINCIPAL (COM MENSALIDADES + PAYMENT)
# ============================================================

async def cmd_dev(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    stats = db.stats_globais()
    mens_stats = db.mens_stats_globais()

    try:
        pendentes_limpar = db.contar_compras_pendentes(dias=2)
    except Exception:
        pendentes_limpar = 0

    # 🆕 Estatísticas de payment
    try:
        pay_stats = db.stats_pagamentos()
        pm = pay_stats.get("por_modulo", {})
        pay_txt = (
            f"\n💳 *MÓDULOS DE PAGAMENTO*\n"
            f"  MisticPay: *{pm.get('mistic', 0)}*\n"
            f"  Stripe: *{pm.get('stripe', 0)}*\n"
        )
    except Exception:
        pay_txt = ""

    texto = (
        "🛠 *PAINEL DEV*\n\n"
        f"🏪 *Revendas:* {stats.get('total_revendas', 0)} "
        f"(✅ {stats.get('revendas_ativas', 0)} ativas)\n"
        f"👥 *Usuários:* {stats.get('total_usuarios', 0)}\n"
        f"🛒 *Compras:* {stats.get('total_compras', 0)}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 *MENSALIDADES*\n"
        f"  ⏸ Aguardando: *{mens_stats.get('aguardando', 0)}*\n"
        f"  🟢 Em dia: *{mens_stats.get('em_dia', 0)}*\n"
        f"  🔴 Vencidas: *{mens_stats.get('vencidas', 0)}*\n"
        f"  💵 Total recebido: *{_fmt_moeda(mens_stats.get('total_pago', 0))}*\n"
        f"{pay_txt}\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 *Financeiro geral:*\n"
        f"   Faturamento: {_fmt_moeda(stats.get('faturamento_total', 0))}\n"
        f"   Custo: {_fmt_moeda(stats.get('custo_total', 0))}\n"
        f"   Margem: {_fmt_moeda(stats.get('margem_total', 0))}\n"
    )

    if pendentes_limpar > 0:
        texto += f"\n⚠️ *{pendentes_limpar} compras pendentes +2d*\n"

    keyboard = [
        [
            InlineKeyboardButton("💰 Mensalidades", callback_data="dev_mens_list"),
            InlineKeyboardButton("🏪 Revendas", callback_data="dev_revendas"),
        ],
        [
            InlineKeyboardButton("📊 Top revendas", callback_data="dev_stats"),
            InlineKeyboardButton("📅 Vendas hoje", callback_data="dev_vendas_hoje"),
        ],
        [
            InlineKeyboardButton("🔍 Buscar", callback_data="dev_buscar"),
            InlineKeyboardButton("➕ Nova revenda", callback_data="dev_nova_revenda"),
        ],
        [
            InlineKeyboardButton(
                f"🧹 Limpar pendentes ({pendentes_limpar})",
                callback_data="dev_limpar_pendentes"
            ),
            InlineKeyboardButton("💾 Backup", callback_data="dev_backup"),
        ],
        # 🆕 PAYMENT — atalho pra estatísticas de módulos
        [
            InlineKeyboardButton("💳 Módulos de Pagamento", callback_data="dev_pay_stats"),
        ],
    ]

    await _send(update, texto, keyboard)


dev_painel = cmd_dev


# ============================================================
# 🆕 MENSALIDADES — LISTAGEM POR STATUS
# ============================================================

async def mens_listar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    grupos = db.mens_listar_por_status()

    aguardando = grupos.get("aguardando_ativacao", [])
    em_dia = grupos.get("em_dia", [])
    vencidas = grupos.get("vencida", [])

    texto = (
        "💰 *GESTÃO DE MENSALIDADES*\n\n"
        f"⏸ Aguardando: *{len(aguardando)}*\n"
        f"🟢 Em dia: *{len(em_dia)}*\n"
        f"🔴 Vencidas: *{len(vencidas)}*\n\n"
        "Escolha uma categoria:"
    )

    keyboard = [
        [InlineKeyboardButton(
            f"⏸ Aguardando Início ({len(aguardando)})",
            callback_data="dev_mens_cat_aguardando"
        )],
        [InlineKeyboardButton(
            f"🟢 Em Dia ({len(em_dia)})",
            callback_data="dev_mens_cat_em_dia"
        )],
        [InlineKeyboardButton(
            f"🔴 Vencidas ({len(vencidas)})",
            callback_data="dev_mens_cat_vencida"
        )],
        [InlineKeyboardButton("🔙 Voltar", callback_data="dev_painel")],
    ]

    await _send(update, texto, keyboard)


async def mens_listar_categoria(update: Update, context: ContextTypes.DEFAULT_TYPE, categoria: str):
    if not _is_dev(update):
        return await _negar(update)

    grupos = db.mens_listar_por_status()
    lista = grupos.get(categoria, [])

    titulos = {
        "aguardando_ativacao": "⏸ AGUARDANDO INÍCIO",
        "em_dia": "🟢 EM DIA",
        "vencida": "🔴 VENCIDAS",
    }
    titulo = titulos.get(categoria, categoria.upper())

    if not lista:
        texto = f"*{titulo}*\n\n📭 Nenhuma revenda nesta categoria."
        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="dev_mens_list")]]
        return await _send(update, texto, keyboard)

    texto = f"*{titulo}* ({len(lista)})\n\n"
    keyboard = []

    for r in lista:
        info = mensalidade_manager.get_info(r["id"])
        if not info.get("ok"):
            continue

        total = mensalidade_manager.calcular_total_a_pagar(r["id"])

        status_txt = mensalidade_manager.texto_status(info)
        venc = mensalidade_manager.texto_vencimento(info.get("vencimento"))

        texto += (
            f"🏪 *{_esc(r['nome'])}* (`{r['slug']}`)\n"
            f"   {status_txt} | Venc: {venc}\n"
            f"   💵 Mensalidade: {_fmt_moeda(info.get('valor', 0))}\n"
        )

        if total.get("ok"):
            texto += f"   💰 Total a pagar: *{_fmt_moeda(total.get('total', 0))}*\n"

        texto += "\n"

        keyboard.append([
            InlineKeyboardButton(
                f"{status_txt} {r['nome']}",
                callback_data=f"dev_mens_ver_{r['id']}"
            )
        ])

    keyboard.append([InlineKeyboardButton("🔙 Voltar", callback_data="dev_mens_list")])
    await _send(update, texto, keyboard)


# ============================================================
# 🆕 MENSALIDADE — DETALHE DE UMA REVENDA
# ============================================================

async def mens_ver(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda_id: int):
    if not _is_dev(update):
        return await _negar(update)

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return await _send(update, "❌ Revenda não encontrada.")

    info = mensalidade_manager.get_info(revenda_id)
    total = mensalidade_manager.calcular_total_a_pagar(revenda_id)

    if not info.get("ok"):
        return await _send(update, "❌ Erro ao carregar mensalidade.")

    status_txt = mensalidade_manager.texto_status(info)
    venc = mensalidade_manager.texto_vencimento(info.get("vencimento"))
    ativada = mensalidade_manager.texto_vencimento(info.get("ativada_em"))

    texto = (
        f"👁 *MENSALIDADE — {_esc(revenda['nome'])}*\n\n"
        f"🔗 Slug: `{revenda['slug']}` | ID `{revenda['id']}`\n"
        f"📌 Status: {status_txt}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"💳 *MENSALIDADE*\n"
        f"   💵 Valor: *{_fmt_moeda(info.get('valor', 0))}*\n"
        f"   📅 Vencimento: *{venc}*\n"
        f"   🗓 Iniciada em: *{ativada}*\n"
    )

    if info.get("dias_restantes") is not None:
        texto += f"   ⏳ Dias restantes: *{info.get('dias_restantes')}*\n"

    texto += "\n━━━━━━━━━━━━━━━━━━━━━\n"

    if total.get("ok"):
        texto += (
            f"🧾 *ACERTO DO PERÍODO*\n"
            f"   🎯 Ativações: *{total.get('qtd_ativacoes', 0)}*\n"
            f"   🔄 Reativações: *{total.get('qtd_reativacoes', 0)}*\n"
            f"   💵 Custo ativações: *{_fmt_moeda(total.get('custo_ativacoes', 0))}*\n"
            f"   💳 Mensalidade: *{_fmt_moeda(total.get('mensalidade', 0))}*\n"
            f"   💰 *TOTAL A PAGAR: {_fmt_moeda(total.get('total', 0))}*\n"
        )

    total_pago = db.mens_total_pago(revenda_id)
    texto += f"\n💵 *Total já pago:* {_fmt_moeda(total_pago)}\n"

    keyboard = []

    status_raw = info.get("status")

    if status_raw == "aguardando_ativacao":
        keyboard.append([InlineKeyboardButton(
            "▶ Iniciar Mensalidade (30 dias)",
            callback_data=f"dev_mens_iniciar_{revenda_id}"
        )])

    if status_raw in ("em_dia", "vencida"):
        keyboard.append([InlineKeyboardButton(
            "✅ Marcar como Pago (manual)",
            callback_data=f"dev_mens_marcar_pago_{revenda_id}"
        )])

    if status_raw == "vencida":
        keyboard.append([InlineKeyboardButton(
            "🔄 Renovar +30 dias (sem cobrar)",
            callback_data=f"dev_mens_renovar_{revenda_id}"
        )])

    keyboard.append([InlineKeyboardButton(
        "✏️ Editar Valor da Mensalidade",
        callback_data=f"dev_mens_edit_{revenda_id}"
    )])

    keyboard.append([InlineKeyboardButton(
        "📜 Histórico de Pagamentos",
        callback_data=f"dev_mens_hist_{revenda_id}"
    )])

    keyboard.append([InlineKeyboardButton("🔙 Voltar", callback_data=f"dev_mens_cat_{status_raw}")])

    await _send(update, texto, keyboard)


# ============================================================
# 🆕 MENSALIDADE — INICIAR
# ============================================================

async def mens_iniciar(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda_id: int):
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer("▶ Iniciando...")

    resultado = mensalidade_manager.iniciar(revenda_id)

    if not resultado.get("ok"):
        erro = resultado.get("erro", "desconhecido")
        if erro == "ja_iniciada":
            return await _send(update, "⚠️ Essa revenda já tem mensalidade iniciada.")
        return await _send(update, f"❌ Erro: {_esc(erro)}")

    venc = resultado.get("vencimento")
    try:
        dt = datetime.fromisoformat(venc)
        venc_str = dt.strftime("%d/%m/%Y")
    except Exception:
        venc_str = venc

    revenda = db.get_revenda_por_id(revenda_id)

    await _send(
        update,
        f"✅ *MENSALIDADE INICIADA!*\n\n"
        f"🏪 Revenda: *{_esc(revenda['nome'])}*\n"
        f"📅 Vencimento: *{venc_str}* (30 dias)\n\n"
        f"A partir de agora, as ativações passam a contar no acerto."
    )

    return await mens_ver(update, context, revenda_id)


# ============================================================
# 🆕 MENSALIDADE — MARCAR PAGO (MANUAL)
# ============================================================

async def mens_marcar_pago_confirmar(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda_id: int):
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer()

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return await _send(update, "❌ Revenda não encontrada.")

    total = mensalidade_manager.calcular_total_a_pagar(revenda_id)
    if not total.get("ok"):
        return await _send(update, "❌ Erro ao calcular total.")

    valor = total.get("total", 0)

    texto = (
        f"✅ *CONFIRMAR PAGAMENTO MANUAL*\n\n"
        f"🏪 Revenda: *{_esc(revenda['nome'])}*\n"
        f"💵 Valor: *{_fmt_moeda(valor)}*\n\n"
        f"Detalhes:\n"
        f"  • Ativações: {total.get('qtd_ativacoes', 0)} × custo = "
        f"{_fmt_moeda(total.get('custo_ativacoes', 0))}\n"
        f"  • Mensalidade: {_fmt_moeda(total.get('mensalidade', 0))}\n\n"
        f"⚠️ Isso vai:\n"
        f"  • Registrar pagamento\n"
        f"  • Renovar +30 dias\n"
        f"  • Zerar contador de ativações\n\n"
        f"Confirma?"
    )

    keyboard = [
        [InlineKeyboardButton(
            "✅ Confirmar Pagamento",
            callback_data=f"dev_mens_confirmar_{revenda_id}"
        )],
        [InlineKeyboardButton("❌ Cancelar", callback_data=f"dev_mens_ver_{revenda_id}")],
    ]

    await _send(update, texto, keyboard)


async def mens_confirmar_pagamento(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda_id: int):
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer("✅ Confirmando...")

    total = mensalidade_manager.calcular_total_a_pagar(revenda_id)
    if not total.get("ok"):
        return await _send(update, "❌ Erro ao calcular total.")

    valor = total.get("total", 0)

    resultado = mensalidade_manager.confirmar_pagamento(
        revenda_id=revenda_id,
        valor=valor,
        tipo="manual",
        observacao=f"Confirmado pelo DEV via painel",
    )

    if not resultado.get("ok"):
        return await _send(update, f"❌ Erro: {_esc(resultado.get('erro', '?'))}")

    venc = resultado.get("vencimento")
    try:
        dt = datetime.fromisoformat(venc)
        venc_str = dt.strftime("%d/%m/%Y")
    except Exception:
        venc_str = venc

    revenda = db.get_revenda_por_id(revenda_id)

    await _send(
        update,
        f"✅ *PAGAMENTO CONFIRMADO!*\n\n"
        f"🏪 Revenda: *{_esc(revenda['nome'])}*\n"
        f"💵 Valor: *{_fmt_moeda(valor)}*\n"
        f"📅 Novo vencimento: *{venc_str}*\n\n"
        f"🔄 Contador de ativações ZERADO.\n"
        f"✅ Revenda em dia novamente."
    )

    try:
        await context.bot.send_message(
            chat_id=revenda["telegram_id"],
            text=(
                f"✅ *PAGAMENTO CONFIRMADO!*\n\n"
                f"💵 Valor: *{_fmt_moeda(valor)}*\n"
                f"📅 Novo vencimento: *{venc_str}*\n\n"
                f"Obrigado!"
            ),
            parse_mode="Markdown",
        )
    except Exception:
        pass

    return await mens_ver(update, context, revenda_id)


# ============================================================
# 🆕 MENSALIDADE — RECUSAR PAGAMENTO
# ============================================================

async def mens_recusar(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda_id: int):
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer("❌ Recusando...")

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return await _send(update, "❌ Revenda não encontrada.")

    try:
        with db._LOCK:
            conn = db._conn()
            try:
                conn.execute("""
                    UPDATE cobrancas
                    SET status = 'canceled'
                    WHERE revenda_id = ? AND status = 'pending'
                """, (revenda_id,))
                conn.commit()
            finally:
                conn.close()
    except Exception as e:
        print(f"⚠️ Erro ao cancelar cobranças: {e}", flush=True)

    db.add_log(
        acao="mensalidade_pagamento_recusado",
        detalhes=f"DEV recusou pagamento da revenda {revenda['slug']}",
        revenda_id=revenda_id,
    )

    try:
        await context.bot.send_message(
            chat_id=revenda["telegram_id"],
            text=(
                f"❌ *PAGAMENTO RECUSADO*\n\n"
                f"O suporte não conseguiu confirmar seu pagamento.\n\n"
                f"Se você realmente pagou, entre em contato pelo suporte com o comprovante."
            ),
            parse_mode="Markdown",
        )
    except Exception:
        pass

    await _send(
        update,
        f"❌ *PAGAMENTO RECUSADO*\n\n"
        f"🏪 Revenda: *{_esc(revenda['nome'])}*\n\n"
        f"A revenda foi notificada. Ela pode tentar novamente ou falar com você pelo suporte."
    )

    return await mens_ver(update, context, revenda_id)


# ============================================================
# 🆕 MENSALIDADE — RENOVAR (SEM COBRAR)
# ============================================================

async def mens_renovar(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda_id: int):
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer("🔄 Renovando...")

    resultado = mensalidade_manager.renovar(revenda_id)

    if not resultado.get("ok"):
        return await _send(update, f"❌ Erro: {_esc(resultado.get('erro', '?'))}")

    venc = resultado.get("vencimento")
    try:
        dt = datetime.fromisoformat(venc)
        venc_str = dt.strftime("%d/%m/%Y")
    except Exception:
        venc_str = venc

    revenda = db.get_revenda_por_id(revenda_id)

    await _send(
        update,
        f"✅ *RENOVADO!*\n\n"
        f"🏪 Revenda: *{_esc(revenda['nome'])}*\n"
        f"📅 Novo vencimento: *{venc_str}*\n\n"
        f"⚠️ Sem cobrança registrada."
    )

    return await mens_ver(update, context, revenda_id)


# ============================================================
# 🆕 MENSALIDADE — EDITAR VALOR
# ============================================================

async def mens_edit_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return ConversationHandler.END

    if update.callback_query:
        await update.callback_query.answer()
        revenda_id = int(update.callback_query.data.replace("dev_mens_edit_", ""))
    else:
        return ConversationHandler.END

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        await _send(update, "❌ Revenda não encontrada.")
        return ConversationHandler.END

    info = mensalidade_manager.get_info(revenda_id)
    valor_atual = info.get("valor", 20.0)

    context.user_data["edit_mens_revenda_id"] = revenda_id

    await _send(
        update,
        f"✏️ *EDITAR MENSALIDADE — {_esc(revenda['nome'])}*\n\n"
        f"💵 Valor atual: *{_fmt_moeda(valor_atual)}*\n\n"
        f"Digite o novo valor (ex: `25.00`):\n\n"
        f"/cancelar pra sair.",
        keyboard=[[InlineKeyboardButton("❌ Cancelar", callback_data=f"dev_mens_ver_{revenda_id}")]]
    )

    return EDIT_MENS_VALOR


async def mens_edit_receber(update: Update, context: ContextTypes.DEFAULT_TYPE):
    texto = update.message.text.strip().replace(",", ".")

    if texto.lower() in ("/cancelar", "cancelar"):
        await _send(update, "❌ Cancelado.")
        context.user_data.pop("edit_mens_revenda_id", None)
        return ConversationHandler.END

    try:
        valor = float(texto)
        if valor < 0:
            raise ValueError
    except ValueError:
        await _send(update, "❌ Valor inválido. Digite novamente (ex: `25.00`):")
        return EDIT_MENS_VALOR

    revenda_id = context.user_data.get("edit_mens_revenda_id")
    if not revenda_id:
        await _send(update, "❌ Sessão expirada.")
        return ConversationHandler.END

    resultado = mensalidade_manager.set_valor(revenda_id, valor)

    if resultado.get("ok"):
        await _send(
            update,
            f"✅ *MENSALIDADE ATUALIZADA!*\n\n"
            f"💵 Novo valor: *{_fmt_moeda(valor)}*\n\n"
            f"Vale a partir do próximo ciclo."
        )
    else:
        await _send(update, f"❌ Erro: {_esc(resultado.get('erro', '?'))}")

    context.user_data.pop("edit_mens_revenda_id", None)
    return ConversationHandler.END


# ============================================================
# 🆕 MENSALIDADE — HISTÓRICO DE PAGAMENTOS
# ============================================================

async def mens_historico(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda_id: int):
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer()

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return await _send(update, "❌ Revenda não encontrada.")

    pagamentos = db.mens_listar_pagamentos(revenda_id, limite=20)

    if not pagamentos:
        texto = f"📭 *Nenhum pagamento registrado* para {_esc(revenda['nome'])}."
        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"dev_mens_ver_{revenda_id}")]]
        return await _send(update, texto, keyboard)

    texto = f"📜 *HISTÓRICO DE PAGAMENTOS — {_esc(revenda['nome'])}*\n\n"

    total = 0
    for p in pagamentos:
        total += p["valor"]
        try:
            dt = datetime.fromisoformat(p["criado_em"])
            data_str = dt.strftime("%d/%m/%Y %H:%M")
        except Exception:
            data_str = p["criado_em"]

        tipo_emoji = {"manual": "✏️", "pix": "💳", "auto": "🤖"}.get(p["tipo"], "❓")

        texto += (
            f"📅 *{data_str}*\n"
            f"   {tipo_emoji} {p['tipo']} — 💰 {_fmt_moeda(p['valor'])}\n"
        )
        if p.get("observacao"):
            texto += f"   📝 {_esc(p['observacao'][:80])}\n"
        texto += "\n"

    texto += f"━━━━━━━━━━━━━━━━━━━━━\n💵 *Total:* {_fmt_moeda(total)}"

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"dev_mens_ver_{revenda_id}")]]
    await _send(update, texto, keyboard)


# ============================================================
# /limpar_pendentes
# ============================================================

async def cmd_limpar_pendentes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    await _send(update, "🧹 *Limpando compras pendentes...*")

    try:
        marcadas = db.limpar_compras_pendentes(dias=1)
        deletadas = db.deletar_compras_expiradas(dias=1)
        restantes = db.contar_compras_pendentes(dias=1)

        texto = (
            f"✅ *LIMPEZA CONCLUÍDA*\n\n"
            f"🔴 Marcadas como expiradas (+2d): *{marcadas}*\n"
            f"🗑️ Deletadas (+30d): *{deletadas}*\n\n"
            f"📊 Ainda pendentes: *{restantes}*"
        )

        db.add_log(
            acao="dev_limpar_pendentes",
            detalhes=f"Marcadas={marcadas}, Deletadas={deletadas}",
        )

        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="dev_painel")]]
        await _send(update, texto, keyboard)

    except Exception as e:
        await _send(update, f"❌ Erro: {str(e)[:200]}")


# ============================================================
# /backup
# ============================================================

async def cmd_backup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer("📦 Gerando backup...")

    await _send(update, "💾 *Gerando backup...*")

    try:
        backup_dir = DB_PATH.parent / "backups"
        backup_dir.mkdir(exist_ok=True)

        agora = datetime.now().strftime("%Y-%m-%d_%H-%M")
        nome_arquivo = f"bot_{agora}.db"
        destino = backup_dir / nome_arquivo

        shutil.copy2(DB_PATH, destino)
        tamanho = destino.stat().st_size
        _limpar_backups_antigos(backup_dir, manter=7)

        with open(destino, "rb") as f:
            await context.bot.send_document(
                chat_id=DEV_ID,
                document=f,
                filename=nome_arquivo,
                caption=(
                    f"📦 *BACKUP DO BANCO*\n\n"
                    f"📅 {datetime.now().strftime('%d/%m/%Y %H:%M')}\n"
                    f"📄 `{nome_arquivo}`\n"
                    f"💾 {_fmt_bytes(tamanho)}"
                ),
                parse_mode="Markdown",
            )

        texto = (
            f"✅ *BACKUP ENVIADO!*\n\n"
            f"📅 {datetime.now().strftime('%d/%m/%Y %H:%M')}\n"
            f"📄 `{nome_arquivo}`\n"
            f"💾 {_fmt_bytes(tamanho)}\n\n"
            f"📁 Salvo em: `{destino}`"
        )

        db.add_log(
            acao="dev_backup",
            detalhes=f"Arquivo={nome_arquivo}, Tamanho={tamanho}",
        )

        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="dev_painel")]]
        await _send(update, texto, keyboard)

    except Exception as e:
        print(f"❌ Erro no backup: {e}", flush=True)
        await _send(update, f"❌ Erro ao fazer backup: {str(e)[:200]}")


def _limpar_backups_antigos(backup_dir: Path, manter: int = 7):
    try:
        backups = sorted(
            backup_dir.glob("bot_*.db"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in backups[manter:]:
            try:
                old.unlink()
                print(f"🗑️ Backup antigo removido: {old.name}", flush=True)
            except Exception:
                pass
    except Exception as e:
        print(f"⚠️ Erro ao limpar backups antigos: {e}", flush=True)


# ============================================================
# LISTA DE REVENDAS
# ============================================================

async def listar_revendas(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    rows = db.stats_todas_revendas()

    if not rows:
        texto = "📭 Nenhuma revenda cadastrada."
        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="dev_painel")]]
        return await _send(update, texto, keyboard)

    texto = f"🏪 *REVENDAS* ({len(rows)})\n\n"
    keyboard = []

    for r in rows:
        emoji = "🟢" if r["status"] == "ativo" else "🔴"
        fat = r.get("faturamento") or 0
        ativ = r.get("ativadas") or 0
        total = r.get("total_compras") or 0
        reac = r.get("reativacoes") or 0

        # 🆕 Módulo de pagamento
        mod = (r.get("payment_module") or "mistic").lower()
        mod_emoji = "🟣" if mod == "stripe" else "🔵"

        texto += (
            f"{emoji} *{_esc(r['nome'])}*\n"
            f"   `{r['slug']}` | 🛒 {total}x | ✅ {ativ} | 🔄 {reac}\n"
            f"   💰 {_fmt_moeda(fat)} | {mod_emoji} {mod}\n\n"
        )

        keyboard.append([
            InlineKeyboardButton(
                f"{emoji} {r['nome']}",
                callback_data=f"dev_rev_{r['id']}"
            )
        ])

    keyboard.append([InlineKeyboardButton("🔙 Voltar", callback_data="dev_painel")])
    await _send(update, texto, keyboard)


cmd_revendas = listar_revendas


# ============================================================
# DETALHE DE UMA REVENDA (COM INFO DE MENSALIDADE + PAYMENT)
# ============================================================

async def ver_revenda(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda_id: int):
    if not _is_dev(update):
        return await _negar(update)

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return await _send(update, f"❌ Revenda {revenda_id} não encontrada.")

    stats = db.stats_revenda_detalhado(revenda_id)
    info_mens = mensalidade_manager.get_info(revenda_id)

    total = stats.get("total_compras", 0) or 0
    pagas = stats.get("pagas", 0) or 0
    ativadas = stats.get("ativadas", 0) or 0
    falhas = stats.get("falhas", 0) or 0
    pendentes = stats.get("pendentes", 0) or 0
    processando = stats.get("processando", 0) or 0
    total_reac = stats.get("total_reativacoes", 0) or 0

    faturamento = stats.get("faturamento", 0) or 0
    custo = stats.get("custo_total", 0) or 0
    margem = stats.get("margem_total", 0) or 0

    reac_reenvios = stats.get("reac_reenvios", 0) or 0
    reac_novas = stats.get("reac_novas_contas", 0) or 0

    auto_online = stats.get("auto_online", 0) or 0
    auto_reativado = stats.get("auto_reativado", 0) or 0
    auto_falha = stats.get("auto_falha", 0) or 0

    taxa = 0
    if pagas > 0:
        taxa = (ativadas / pagas) * 100

    emoji_status = "🟢" if revenda["status"] == "ativo" else "🔴"

    total_pago = db.total_recebido_revenda(revenda_id)

    status_mens_txt = mensalidade_manager.texto_status(info_mens) if info_mens.get("ok") else "❓"
    venc_txt = mensalidade_manager.texto_vencimento(info_mens.get("vencimento")) if info_mens.get("ok") else "—"
    total_a_pagar = mensalidade_manager.calcular_total_a_pagar(revenda_id)

    # 🆕 Módulo de pagamento
    pay_cfg = db.get_payment_config(revenda_id)
    mod_name = pay_cfg.get("module", "mistic")
    mod = get_module(mod_name)
    mod_label = mod.label
    mod_emoji = "🟣" if mod_name == "stripe" else "🔵"
    tem_creds = "✅" if pay_cfg.get("tem_creds") else "❌"

    texto = (
        f"{emoji_status} *{_esc(revenda['nome'])}*\n"
        f"🔗 `{revenda['slug']}` | ID `{revenda['id']}`\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"💳 *PAGAMENTO*\n"
        f"  Módulo: {mod_emoji} *{mod_label}*\n"
        f"  Credenciais: {tem_creds}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 *MENSALIDADE*\n"
        f"  {status_mens_txt}\n"
        f"  📅 Venc: {venc_txt}\n"
        f"  💵 Valor: {_fmt_moeda(info_mens.get('valor', 0))}\n"
    )

    if total_a_pagar.get("ok"):
        texto += f"  💰 *Total a pagar: {_fmt_moeda(total_a_pagar.get('total', 0))}*\n"

    texto += (
        f"\n━━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 *Total já recebido:* {_fmt_moeda(total_pago)}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🛒 *COMPRAS*\n"
        f"  Total: *{total}*\n"
        f"  ✅ Pagas: *{pagas}*\n"
        f"  🎯 Ativadas: *{ativadas}*\n"
        f"  ❌ Falhas: *{falhas}*\n"
        f"  ⏳ Pendentes: *{pendentes}*\n"
        f"  🔄 Processando: *{processando}*\n"
        f"  📈 Taxa sucesso: *{taxa:.1f}%*\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🔄 *REATIVAÇÕES*\n"
        f"  Total: *{total_reac}*\n"
        f"    📤 Reenvios: *{reac_reenvios}*\n"
        f"    🆕 Novas contas: *{reac_novas}*\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 *SUPORTE AUTOMÁTICO*\n"
        f"  🟢 Consultas online: *{auto_online}*\n"
        f"  ✅ Reativados auto: *{auto_reativado}*\n"
        f"  ❌ Falhas auto: *{auto_falha}*\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 *FINANCEIRO*\n"
        f"  Faturamento: *{_fmt_moeda(faturamento)}*\n"
        f"  Custo: *{_fmt_moeda(custo)}*\n"
        f"  Margem: *{_fmt_moeda(margem)}*\n"
    )

    por_produto = stats.get("por_produto", [])
    if por_produto:
        texto += "\n━━━━━━━━━━━━━━━━━━━━━\n📦 *POR PRODUTO*\n"
        for p in por_produto[:8]:
            nome = get_nome_produto(p["produto"])
            texto += (
                f"  • {_esc(nome)}\n"
                f"    {p['total']}x | ✅{p['ativas']} | ❌{p['falhas']}\n"
                f"    💰 {_fmt_moeda(p['faturamento'] or 0)}\n"
            )

    keyboard = []

    keyboard.append([InlineKeyboardButton(
        "💰 Ver Mensalidade",
        callback_data=f"dev_mens_ver_{revenda_id}"
    )])

    if total_a_pagar.get("ok") and total_a_pagar.get("total", 0) > 0:
        keyboard.append([
            InlineKeyboardButton(
                f"🧾 Fechar acerto ({_fmt_moeda(total_a_pagar.get('total', 0))})",
                callback_data=f"dev_acerto_{revenda_id}"
            )
        ])

    keyboard.append([
        InlineKeyboardButton(
            "📜 Histórico de acertos",
            callback_data=f"dev_acerto_hist_{revenda_id}"
        )
    ])

    keyboard.append([
        InlineKeyboardButton("🛒 Ver Vendas", callback_data=f"dev_vendas_rev_{revenda_id}")
    ])

    # 🆕 PAYMENT — botão de edição de módulo
    keyboard.append([
        InlineKeyboardButton(
            f"💳 Módulo Pagto ({mod_label})",
            callback_data=f"dev_paymod_menu_{revenda_id}"
        )
    ])

    keyboard.append([
        InlineKeyboardButton("⚙️ Editar Configurações", callback_data=f"dev_edit_{revenda_id}")
    ])

    if revenda["status"] == "ativo":
        keyboard.append([
            InlineKeyboardButton("⏸ Suspender", callback_data=f"dev_suspender_{revenda_id}")
        ])
    else:
        keyboard.append([
            InlineKeyboardButton("▶️ Reativar", callback_data=f"dev_ativar_{revenda_id}")
        ])

    keyboard.append([InlineKeyboardButton("🔄 Atualizar", callback_data=f"dev_rev_{revenda_id}")])
    keyboard.append([InlineKeyboardButton("🔙 Voltar", callback_data="dev_revendas")])

    await _send(update, texto, keyboard)


# ============================================================
# LISTAR VENDAS DE UMA REVENDA
# ============================================================

async def ver_vendas_da_revenda(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda_id: int, pagina: int = 0):
    if not _is_dev(update):
        return await _negar(update)

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return await _send(update, "❌ Revenda não encontrada.")

    if update.callback_query:
        await update.callback_query.answer()

    compras = db.listar_compras_revenda(revenda_id, limite=100)

    if not compras:
        texto = f"📭 *Nenhuma venda* para {_esc(revenda['nome'])}."
        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"dev_rev_{revenda_id}")]]
        return await _send(update, texto, keyboard)

    POR_PAGINA = 10
    total = len(compras)
    inicio = pagina * POR_PAGINA
    fim = inicio + POR_PAGINA
    compras_pagina = compras[inicio:fim]
    total_paginas = (total + POR_PAGINA - 1) // POR_PAGINA

    texto = (
        f"🛒 *VENDAS — {_esc(revenda['nome'])}*\n"
        f"📊 Total: {total} vendas\n"
        f"📄 Página {pagina + 1}/{total_paginas}\n\n"
    )

    keyboard = []
    for c in compras_pagina:
        emoji = {"ativa": "✅", "falha": "❌", "pendente": "⏳", "expirada": "⌛"}.get(c["status_ativacao"], "❓")

        try:
            dt = datetime.fromisoformat(c["criado_em"])
            data_str = dt.strftime("%d/%m %H:%M")
        except Exception:
            data_str = "?"

        texto += (
            f"{emoji} `{c['compra_uid']}` {data_str}\n"
            f"   {_esc(get_nome_produto(c['produto']))} — {_fmt_moeda(c['valor_pago'])}\n\n"
        )

        nome_curto = get_nome_produto(c['produto']).replace("Premium", "").replace("(4 telas)", "").strip()
        keyboard.append([
            InlineKeyboardButton(
                f"{emoji} {c['compra_uid']} | {nome_curto} | {data_str}",
                callback_data=f"dev_ver_compra_{c['compra_uid']}"
            )
        ])

    nav_buttons = []
    if pagina > 0:
        nav_buttons.append(InlineKeyboardButton("◀ Anterior", callback_data=f"dev_vendas_rev_{revenda_id}_{pagina-1}"))
    if pagina < total_paginas - 1:
        nav_buttons.append(InlineKeyboardButton("Próxima ▶", callback_data=f"dev_vendas_rev_{revenda_id}_{pagina+1}"))

    if nav_buttons:
        keyboard.append(nav_buttons)

    keyboard.append([InlineKeyboardButton("🔙 Voltar", callback_data=f"dev_rev_{revenda_id}")])

    await _send(update, texto, keyboard)


# ============================================================
# DETALHE DE UMA COMPRA (DEV)
# ============================================================

async def ver_compra_dev(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str):
    if not _is_dev(update):
        return await _negar(update)

    compra = db.get_compra(uid)
    if not compra:
        return await _send(update, f"❌ Compra `{uid}` não encontrada.")

    revenda = db.get_revenda_por_id(compra["revenda_id"])

    emoji_pag = {"paid": "💚", "pending": "🟡", "failed": "🔴", "expired": "⌛"}.get(compra["status_pagamento"], "❓")
    emoji_ativ = {"ativa": "✅", "falha": "❌", "pendente": "⏳", "processando": "🔄", "expirada": "⌛"}.get(compra["status_ativacao"], "❓")

    texto = (
        f"🔍 *COMPRA `{compra['compra_uid']}`*\n\n"
        f"🏪 Revenda: {_esc(revenda['nome'] if revenda else '?')}\n"
        f"📦 Produto: {_esc(get_nome_produto(compra['produto']))}\n"
        f"💰 Valor: {_fmt_moeda(compra['valor_pago'])}\n"
        f"💵 Custo: {_fmt_moeda(compra['custo'])}\n"
        f"📈 Margem: {_fmt_moeda(compra['margem'])}\n\n"
        f"💳 Pagamento: {emoji_pag} *{compra['status_pagamento']}*\n"
        f"🎯 Ativação: {emoji_ativ} *{compra['status_ativacao']}*\n"
        f"🔄 Reativações: *{compra.get('reativacoes_count', 0)}*\n"
        f"🎯 Tentativas: *{compra.get('tentativas', 0)}*\n"
    )

    if compra.get("codigo_cliente"):
        texto += f"🔢 Código: `{compra['codigo_cliente']}`\n"
    if compra.get("conta_usada"):
        texto += f"👤 Conta: `{_esc(compra['conta_usada'])}`\n"
    if compra.get("email_conta"):
        texto += f"📧 Email: `{_esc(compra['email_conta'])}`\n"
    if compra.get("pais"):
        texto += f"🌍 País: {_esc(compra['pais'])}\n"

    keyboard = []
    botoes_linha1 = [
        InlineKeyboardButton("🔍 Consultar", callback_data=f"dev_consultar_compra_{uid}"),
    ]
    keyboard.append(botoes_linha1)

    if compra["status_ativacao"] == "ativa":
        keyboard.append([
            InlineKeyboardButton("🔄 Reativar", callback_data=f"dev_reativar_compra_{uid}"),
        ])

    keyboard.append([
        InlineKeyboardButton("📋 Ver Dados Salvos", callback_data=f"dev_dados_compra_{uid}"),
    ])

    if compra["status_pagamento"] == "pending" and compra["status_ativacao"] == "pendente":
        keyboard.append([
            InlineKeyboardButton("💰 Verificar PIX", callback_data=f"dev_verificar_pix_{uid}"),
        ])

    keyboard.append([InlineKeyboardButton("🔙 Voltar", callback_data="dev_revendas")])

    await _send(update, texto, keyboard)


# ============================================================
# CONSULTAR CONTA (DEV)
# ============================================================

async def dev_consultar_compra(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str):
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer("🔍 Consultando...")

    try:
        from core.verificador_contas import verificar_conta_da_compra
        check = verificar_conta_da_compra(uid)
    except Exception as e:
        return await _send(update, f"❌ Erro ao consultar: {e}")

    compra = db.get_compra(uid)
    produto_nome = get_nome_produto(compra["produto"])

    texto = f"🔍 *CONSULTA — `{uid}`*\n\n"
    texto += f"📦 Produto: {_esc(produto_nome)}\n\n"

    if check.get("ativa"):
        texto += (
            f"🟢 *CONTA ONLINE*\n\n"
            f"👤 Conta: `{_esc(check.get('conta', '-'))}`\n"
            f"📧 Email: `{_esc(check.get('email', '-'))}`\n"
            f"🌍 País: {_esc(check.get('pais', '-'))}\n"
        )
        if check.get("plan"):
            texto += f"📺 Plano: {_esc(check.get('plan'))}\n"
    else:
        texto += (
            f"🔴 *CONTA CAIU*\n\n"
            f"⚠️ Motivo: `{_esc(check.get('motivo', '?'))}`\n"
        )

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"dev_ver_compra_{uid}")]]
    await _send(update, texto, keyboard)


# ============================================================
# REATIVAR COMPRA (DEV)
# ============================================================

async def dev_reativar_compra(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str):
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer()

    texto = (
        f"🔄 *REATIVAR COMPRA `{uid}`*\n\n"
        f"Escolha o tipo:"
    )

    keyboard = [
        [InlineKeyboardButton("📤 Reenvio (mesma conta)", callback_data=f"dev_reat_reenvio_{uid}")],
        [InlineKeyboardButton("🆕 Nova conta", callback_data=f"dev_reat_nova_{uid}")],
        [InlineKeyboardButton("🔙 Voltar", callback_data=f"dev_ver_compra_{uid}")],
    ]

    await _send(update, texto, keyboard)


# ============================================================
# VER DADOS SALVOS (DEV)
# ============================================================

async def dev_dados_compra(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str):
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer()

    compra = db.get_compra(uid)
    if not compra:
        return await _send(update, "❌ Compra não encontrada.")

    dados = {}
    if compra.get("resultado_json"):
        try:
            dados = json.loads(compra["resultado_json"])
        except Exception:
            pass

    if not dados:
        texto = "📭 *Nenhum dado salvo* nesta compra.\n\nO `resultado_json` está vazio."
    else:
        texto = f"📋 *DADOS DA COMPRA `{uid}`*\n\n"
        for chave, valor in dados.items():
            if valor:
                texto += f"• *{chave}*: `{_esc(str(valor)[:200])}`\n"

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"dev_ver_compra_{uid}")]]
    await _send(update, texto, keyboard)


# ============================================================
# EXECUTAR REATIVAÇÃO (DEV)
# ============================================================

async def executar_reativacao_dev(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str, modo: str):
    if not _is_dev(update):
        return await _negar(update)

    await _send(update, f"🔄 Reativando via `{modo}`... Aguarde...")

    try:
        from core import activation_manager
        resultado = activation_manager.reativar(uid, modo=modo)
    except Exception as e:
        return await _send(update, f"❌ Erro: {e}")

    if resultado.get("success"):
        texto = (
            f"✅ *REATIVADO COM SUCESSO!*\n\n"
            f"🆔 `{uid}`\n"
            f"👤 Conta: `{_esc(resultado.get('conta_usada', '?'))}`\n"
            f"📧 Email: `{_esc(resultado.get('email_conta', '?'))}`"
        )
    else:
        texto = f"❌ Falha: {_esc(str(resultado.get('error', 'desconhecido')))}"

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"dev_ver_compra_{uid}")]]
    await _send(update, texto, keyboard)


# ============================================================
# PAINEL DE EDIÇÃO DA REVENDA
# ============================================================

async def editar_revenda_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer()
        revenda_id = int(update.callback_query.data.replace("dev_edit_", ""))
    else:
        return

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return await _send(update, "❌ Revenda não encontrada.")

    texto = (
        f"⚙️ *EDITAR REVENDA — {_esc(revenda['nome'])}*\n\n"
        f"Escolha o que deseja alterar:"
    )

    keyboard = [
        [InlineKeyboardButton("✏️ Nome", callback_data=f"dev_edit_nome_{revenda_id}"),
         InlineKeyboardButton("💰 Preços", callback_data=f"dev_edit_precos_{revenda_id}")],
        [InlineKeyboardButton("🆘 Link Suporte", callback_data=f"dev_edit_suporte_{revenda_id}"),
         InlineKeyboardButton("👥 Link Grupo", callback_data=f"dev_edit_grupo_{revenda_id}")],
        # 🆕 PAYMENT — substitui o antigo "MisticPay"
        [InlineKeyboardButton("💳 Módulo de Pagamento", callback_data=f"dev_paymod_menu_{revenda_id}")],
        [InlineKeyboardButton("⏱ Reativação", callback_data=f"dev_edit_reac_{revenda_id}")],
        [InlineKeyboardButton("🔙 Voltar", callback_data=f"dev_rev_{revenda_id}")],
    ]

    await _send(update, texto, keyboard)

# ============================================================
# EDIÇÕES — NOME / PREÇOS / LINKS / REATIVAÇÃO
# ============================================================

# ─── EDITAR NOME ───
async def edit_nome_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.callback_query:
        await update.callback_query.answer()
        revenda_id = int(update.callback_query.data.replace("dev_edit_nome_", ""))
    else:
        return

    revenda = db.get_revenda_por_id(revenda_id)
    context.user_data["edit_revenda_id"] = revenda_id

    await _send(update, f"✏️ *Editar Nome*\n\nNome atual: `{_esc(revenda['nome'])}`\n\nDigite o novo nome:\n/cancelar pra sair.")
    return EDIT_NOME


async def edit_nome_receber(update: Update, context: ContextTypes.DEFAULT_TYPE):
    nome = update.message.text.strip()
    revenda_id = context.user_data.get("edit_revenda_id")

    if nome.lower() in ("/cancelar", "cancelar"):
        return await _send(update, "❌ Cancelado.")

    if len(nome) < 2:
        await _send(update, "❌ Nome muito curto. Tente novamente:")
        return EDIT_NOME

    db.atualizar_revenda(revenda_id, nome=nome)
    await _send(update, f"✅ Nome atualizado para: *{_esc(nome)}*")
    context.user_data.pop("edit_revenda_id", None)
    return ConversationHandler.END


# ─── EDITAR PREÇOS ───
async def edit_precos_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.callback_query:
        await update.callback_query.answer()
        revenda_id = int(update.callback_query.data.replace("dev_edit_precos_", ""))
    else:
        return

    context.user_data["edit_revenda_id"] = revenda_id
    context.user_data["edit_preco_passo"] = "custo"

    texto = "💰 *Editar Preços*\n\nEscolha o produto para alterar:"

    keyboard = []
    for pid, info in PRODUTOS.items():
        keyboard.append([InlineKeyboardButton(info["nome"], callback_data=f"dev_edit_pick_{pid}")])
    keyboard.append([InlineKeyboardButton("❌ Cancelar", callback_data=f"dev_edit_{revenda_id}")])

    await _send(update, texto, keyboard)
    return EDIT_PRECO_PRODUTO


async def edit_precos_pick(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    data = query.data
    if not data.startswith("dev_edit_pick_"):
        return

    produto_id = data.replace("dev_edit_pick_", "")
    context.user_data["edit_produto"] = produto_id
    revenda_id = context.user_data.get("edit_revenda_id")

    if not revenda_id:
        await query.edit_message_text("❌ Sessão expirada.")
        return ConversationHandler.END

    p = price_manager.get_preco_completo(revenda_id, produto_id)

    await query.edit_message_text(
        f"💰 *Alterar Preço: {_esc(p['nome'])}*\n\n"
        f"Custo atual: *{_fmt_moeda(p['custo'])}*\n"
        f"Venda atual: *{_fmt_moeda(p['venda'])}*\n\n"
        f"Digite o *novo CUSTO* (ex: `2.50`):\n\n"
        f"/cancelar pra sair.",
        parse_mode="Markdown"
    )
    return EDIT_PRECO_VALOR


async def edit_precos_valor(update: Update, context: ContextTypes.DEFAULT_TYPE):
    texto = update.message.text.strip().replace(",", ".")
    produto_id = context.user_data.get("edit_produto")
    revenda_id = context.user_data.get("edit_revenda_id")
    passo = context.user_data.get("edit_preco_passo")

    if texto.lower() in ("/cancelar", "cancelar"):
        return await _send(update, "❌ Cancelado.")

    try:
        valor = float(texto)
    except ValueError:
        return await _send(update, "❌ Valor inválido. Digite novamente (ex: `2.50`):")

    if passo == "custo":
        context.user_data["edit_custo"] = valor
        context.user_data["edit_preco_passo"] = "venda"

        await _send(
            update,
            f"✅ Custo definido: *{_fmt_moeda(valor)}*\n\n"
            f"Agora digite o *novo PREÇO DE VENDA*:"
        )
        return EDIT_PRECO_VALOR

    else:
        custo = context.user_data.get("edit_custo", 0)
        venda = valor

        if venda < custo:
            return await _send(update, f"❌ Venda não pode ser menor que o custo ({_fmt_moeda(custo)}). Digite novamente:")

        price_manager.set_preco_manual(revenda_id, produto_id, custo, venda)

        await _send(
            update,
            f"✅ *Preço Atualizado!*\n\n"
            f"📦 Produto: {_esc(get_nome_produto(produto_id))}\n"
            f"💵 Custo: *{_fmt_moeda(custo)}*\n"
            f"💰 Venda: *{_fmt_moeda(venda)}*"
        )

        context.user_data.pop("edit_preco_passo", None)
        context.user_data.pop("edit_custo", None)
        context.user_data.pop("edit_produto", None)
        context.user_data.pop("edit_revenda_id", None)
        return ConversationHandler.END


# ─── EDITAR LINKS ───
async def edit_suporte_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.callback_query:
        await update.callback_query.answer()
        revenda_id = int(update.callback_query.data.replace("dev_edit_suporte_", ""))
    else:
        return

    context.user_data["edit_revenda_id"] = revenda_id
    revenda = db.get_revenda_por_id(revenda_id)

    await _send(update, f"🆘 *Editar Link de Suporte*\n\nAtual: `{revenda.get('link_suporte') or 'Nenhum'}`\n\nDigite o novo link:\n/cancelar pra sair.")
    return EDIT_LINK_SUPORTE


async def edit_suporte_receber(update: Update, context: ContextTypes.DEFAULT_TYPE):
    link = update.message.text.strip()
    revenda_id = context.user_data.get("edit_revenda_id")

    if link.lower() in ("/cancelar", "cancelar"):
        return await _send(update, "❌ Cancelado.")

    db.atualizar_revenda(revenda_id, link_suporte=link)
    await _send(update, f"✅ Link de Suporte atualizado!")
    context.user_data.pop("edit_revenda_id", None)
    return ConversationHandler.END


async def edit_grupo_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.callback_query:
        await update.callback_query.answer()
        revenda_id = int(update.callback_query.data.replace("dev_edit_grupo_", ""))
    else:
        return

    context.user_data["edit_revenda_id"] = revenda_id
    revenda = db.get_revenda_por_id(revenda_id)

    await _send(update, f"👥 *Editar Link do Grupo*\n\nAtual: `{revenda.get('link_grupo') or 'Nenhum'}`\n\nDigite o novo link:\n/cancelar pra sair.")
    return EDIT_LINK_GRUPO


async def edit_grupo_receber(update: Update, context: ContextTypes.DEFAULT_TYPE):
    link = update.message.text.strip()
    revenda_id = context.user_data.get("edit_revenda_id")

    if link.lower() in ("/cancelar", "cancelar"):
        return await _send(update, "❌ Cancelado.")

    db.atualizar_revenda(revenda_id, link_grupo=link)
    await _send(update, f"✅ Link do Grupo atualizado!")
    context.user_data.pop("edit_revenda_id", None)
    return ConversationHandler.END


# ─── EDITAR REATIVAÇÃO ───
async def edit_reac_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.callback_query:
        await update.callback_query.answer()
        revenda_id = int(update.callback_query.data.replace("dev_edit_reac_", ""))
    else:
        return

    context.user_data["edit_revenda_id"] = revenda_id
    revenda = db.get_revenda_por_id(revenda_id)

    await _send(update,
        f"⏱ *Editar Reativação*\n\n"
        f"Janela atual: *{revenda.get('janela_reativacao', 10)} dias*\n"
        f"Máximo atual: *{revenda.get('max_reativacoes', 3)}x*\n\n"
        f"Digite a nova *janela de dias* (ex: `15`):\n/cancelar pra sair."
    )
    return EDIT_JANELA


async def edit_janela_receber(update: Update, context: ContextTypes.DEFAULT_TYPE):
    txt = update.message.text.strip()
    if txt.lower() in ("/cancelar", "cancelar"):
        return await _send(update, "❌ Cancelado.")

    try:
        dias = int(txt)
        if dias < 1: raise ValueError
    except ValueError:
        return await _send(update, "❌ Número inválido. Digite novamente:")

    context.user_data["edit_janela"] = dias
    await _send(update, f"✅ Janela guardada: *{dias} dias*.\n\nAgora digite o *máximo de reativações* (ex: `5`):")
    return EDIT_MAX_REATIV


async def edit_max_reativ_receber(update: Update, context: ContextTypes.DEFAULT_TYPE):
    txt = update.message.text.strip()
    if txt.lower() in ("/cancelar", "cancelar"):
        return await _send(update, "❌ Cancelado.")

    try:
        num = int(txt)
        if num < 0: raise ValueError
    except ValueError:
        return await _send(update, "❌ Número inválido. Digite novamente:")

    janela = context.user_data.get("edit_janela")
    revenda_id = context.user_data.get("edit_revenda_id")

    db.atualizar_revenda(revenda_id, janela_reativacao=janela, max_reativacoes=num)
    await _send(update, f"✅ Reativação atualizada!\n\nJanela: *{janela} dias*\nMáximo: *{num}x*")

    context.user_data.clear()
    return ConversationHandler.END


# ============================================================
# 🆕 PAYMENT — MENU DE MÓDULO
# ============================================================

async def paymod_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Mostra os módulos disponíveis e o atual selecionado."""
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer()
        revenda_id = int(update.callback_query.data.replace("dev_paymod_menu_", ""))
    else:
        return ConversationHandler.END

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        await _send(update, "❌ Revenda não encontrada.")
        return ConversationHandler.END

    cfg = db.get_payment_config(revenda_id)
    atual = cfg.get("module", "mistic")
    tem_creds = "✅ configuradas" if cfg.get("tem_creds") else "❌ não configuradas"

    texto = (
        f"💳 *MÓDULO DE PAGAMENTO — {_esc(revenda['nome'])}*\n\n"
        f"Atual: *{get_module(atual).label}* ({atual})\n"
        f"Credenciais: {tem_creds}\n\n"
        f"Escolha o módulo:"
    )

    keyboard = []
    for m in listar_modulos():
        emoji = "🟣" if m["name"] == "stripe" else "🔵"
        marcador = " ✅" if m["name"] == atual else ""
        keyboard.append([InlineKeyboardButton(
            f"{emoji} {m['label']}{marcador}",
            callback_data=f"dev_paymod_pick_{revenda_id}_{m['name']}"
        )])

    keyboard.append([InlineKeyboardButton("🔙 Voltar", callback_data=f"dev_rev_{revenda_id}")])
    await _send(update, texto, keyboard)
    return ConversationHandler.END


async def paymod_pick_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Entry point: usuário clicou num módulo.
    - Troca o módulo na revenda (limpa credenciais antigas)
    - Abre conversa pra preencher as credenciais novas
    """
    if not _is_dev(update):
        return ConversationHandler.END

    if update.callback_query:
        await update.callback_query.answer()

    data = update.callback_query.data  # dev_paymod_pick_<revenda_id>_<module_name>
    parts = data.replace("dev_paymod_pick_", "").split("_", 1)

    if len(parts) != 2:
        await _send(update, "❌ Callback inválido.")
        return ConversationHandler.END

    try:
        revenda_id = int(parts[0])
    except ValueError:
        await _send(update, "❌ Revenda inválida.")
        return ConversationHandler.END

    module_name = parts[1].strip().lower()

    if not existe_modulo(module_name):
        await _send(update, f"❌ Módulo `{module_name}` não existe.")
        return ConversationHandler.END

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        await _send(update, "❌ Revenda não encontrada.")
        return ConversationHandler.END

    # Salva o módulo escolhido (limpa credenciais antigas)
    db.set_payment_module(revenda_id, module_name)

    # Prepara a conversa
    module = get_module(module_name)
    creds_em_falta = list(module.required_credentials)

    context.user_data["paymod_revenda_id"] = revenda_id
    context.user_data["paymod_module_name"] = module_name
    context.user_data["paymod_creds_em_falta"] = creds_em_falta
    context.user_data["paymod_creds_collected"] = {}

    first_key = creds_em_falta[0] if creds_em_falta else None
    label = module.credential_labels.get(first_key, first_key)

    await _send(
        update,
        f"💳 *{module.label}*\n\n"
        f"🏪 Revenda: {_esc(revenda['nome'])}\n\n"
        f"Vamos configurar as credenciais.\n\n"
        f"Digite o *{label}*:\n\n"
        f"/cancelar pra sair.",
        keyboard=[[InlineKeyboardButton("❌ Cancelar", callback_data=f"dev_paymod_menu_{revenda_id}")]],
    )
    return EDIT_PAYMENT_CREDS


async def paymod_receber_credencial(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Recebe uma credencial por vez. Salva quando completar."""
    txt = update.message.text.strip()

    if txt.lower() in ("/cancelar", "cancelar"):
        await _send(update, "❌ Cancelado.")
        context.user_data.pop("paymod_revenda_id", None)
        context.user_data.pop("paymod_module_name", None)
        context.user_data.pop("paymod_creds_em_falta", None)
        context.user_data.pop("paymod_creds_collected", None)
        return ConversationHandler.END

    revenda_id = context.user_data.get("paymod_revenda_id")
    module_name = context.user_data.get("paymod_module_name")
    em_falta = context.user_data.get("paymod_creds_em_falta", [])
    collected = context.user_data.get("paymod_creds_collected", {})

    if not revenda_id or not module_name or not em_falta:
        await _send(update, "❌ Sessão expirada.")
        return ConversationHandler.END

    module = get_module(module_name)
    current_key = em_falta[0]
    label = module.credential_labels.get(current_key, current_key)

    # Salva o valor
    collected[current_key] = txt
    em_falta.pop(0)

    # Ainda falta alguma?
    if em_falta:
        context.user_data["paymod_creds_em_falta"] = em_falta
        context.user_data["paymod_creds_collected"] = collected
        next_key = em_falta[0]
        next_label = module.credential_labels.get(next_key, next_key)

        await _send(
            update,
            f"✅ *{label}* guardado.\n\n"
            f"Digite o *{next_label}*:"
        )
        return EDIT_PAYMENT_CREDS

    # Completou — validar formato e salvar
    val = module.validar_credenciais(collected)
    if not val.get("success"):
        erro = val.get("error", "?")
        detalhe = val.get("detalhe", "")
        await _send(
            update,
            f"❌ *Credenciais inválidas*\n\n"
            f"Motivo: `{_esc(erro)}`\n"
            f"{_esc(detalhe)}\n\n"
            f"Vamos recomeçar. Digite o *{module.credential_labels.get(module.required_credentials[0], module.required_credentials[0])}*:"
        )
        context.user_data["paymod_creds_em_falta"] = list(module.required_credentials)
        context.user_data["paymod_creds_collected"] = {}
        return EDIT_PAYMENT_CREDS

    # Salva no banco
    db.set_payment_creds(revenda_id, collected)

    # Invalida cache do payment_manager
    try:
        from core import payment_manager
        payment_manager.invalidar_cache(revenda_id)
    except Exception:
        pass

    # Testa contra a API (opcional — não bloqueia se falhar)
    teste = module.testar_credenciais(collected)
    teste_txt = "✅ Credenciais válidas" if teste.get("success") else f"⚠️ Teste falhou: {teste.get('error')}"

    await _send(
        update,
        f"✅ *CONFIGURAÇÃO CONCLUÍDA!*\n\n"
        f"🏪 Revenda: *{_esc(db.get_revenda_por_id(revenda_id)['nome'])}*\n"
        f"💳 Módulo: *{module.label}*\n"
        f"🔑 Credenciais: {len(collected)} salvas\n\n"
        f"{teste_txt}"
    )

    # Limpa state
    for k in ("paymod_revenda_id", "paymod_module_name", "paymod_creds_em_falta", "paymod_creds_collected"):
        context.user_data.pop(k, None)

    return ConversationHandler.END


# ============================================================
# 🆕 PAYMENT — ESTATÍSTICAS DE MÓDULOS
# ============================================================

async def pay_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer()

    try:
        stats = db.stats_pagamentos()
        por_modulo = stats.get("por_modulo", {})
        total = stats.get("total", 0)
    except Exception as e:
        return await _send(update, f"❌ Erro: {e}")

    texto = (
        "💳 *ESTATÍSTICAS DE PAGAMENTO*\n\n"
        f"🏪 Total de revendas: *{total}*\n\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
    )

    for m in listar_modulos():
        emoji = "🟣" if m["name"] == "stripe" else "🔵"
        qtd = por_modulo.get(m["name"], 0)
        pct = (qtd / total * 100) if total > 0 else 0
        texto += f"{emoji} *{m['label']}:* {qtd} ({pct:.1f}%)\n"

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="dev_painel")]]
    await _send(update, texto, keyboard)


# ============================================================
# ACERTO
# ============================================================

async def cmd_acerto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    args = context.args
    if not args:
        return await _send(
            update,
            "Uso:\n"
            "`/acerto <slug>` → ver resumo\n"
            "`/acerto <slug> reset` → zerar contador SEM cobrar\n"
            "`/acerto <slug> fechar` → fechar acerto\n\n"
            "Ex: `/acerto amigo-loja`"
        )

    slug = args[0].strip().lower()
    sub = args[1].strip().lower() if len(args) > 1 else None

    revenda = db.get_revenda_por_slug(slug)
    if not revenda:
        return await _send(update, f"❌ Revenda `{slug}` não encontrada.")

    if sub == "reset":
        ok = db.resetar_acerto(revenda["id"])
        if ok:
            db.add_log(
                acao="acerto_reset",
                detalhes=f"Revenda {slug} | contador zerado sem cobrar",
                revenda_id=revenda["id"],
            )
            return await _send(
                update,
                f"✅ *RESET FEITO!*\n\n"
                f"🏪 Revenda: *{_esc(revenda['nome'])}*\n"
                f"🔄 Contador zerado SEM cobrar.\n\n"
                f"Próximas compras contam do zero."
            )
        return await _send(update, "❌ Erro ao resetar.")

    if sub == "fechar":
        return await cmd_acerto_confirmar(update, context, revenda["id"])

    resumo = db.resumo_para_acerto(revenda["id"])

    if not resumo or (resumo["valor_total"] <= 0 and resumo["qtd_reativacoes"] <= 0):
        total_pago = db.total_recebido_revenda(revenda["id"])
        return await _send(
            update,
            f"✅ *{_esc(revenda['nome'])}* está em dia!\n\n"
            f"💵 Total já recebido: *{_fmt_moeda(total_pago)}*\n\n"
            f"Nada a acertar desde o último fechamento."
        )

    ultimo = resumo.get("ultimo_acerto_em")
    if ultimo:
        try:
            dt = datetime.fromisoformat(ultimo)
            ultimo_str = dt.strftime("%d/%m/%Y %H:%M")
        except Exception:
            ultimo_str = ultimo
    else:
        ultimo_str = "nunca (primeira vez)"

    texto = (
        f"💰 *ACERTO PENDENTE — {_esc(revenda['nome'])}*\n\n"
        f"📅 Último acerto: `{ultimo_str}`\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🎯 *Ativações:* {resumo['qtd_ativacoes']}\n"
        f"   • Netflix: {resumo['qtd_netflix']}\n"
        f"🔄 *Reativações:* {resumo['qtd_reativacoes']}\n"
        f"   • Reenvios: {resumo['reac_reenvios']}\n"
        f"   • Novas contas: {resumo['reac_novas_contas']}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 *A RECEBER:* *{_fmt_moeda(resumo['valor_total'])}*\n"
        f"💸 Custo: {_fmt_moeda(resumo['custo_total'])}\n"
        f"📈 Margem: {_fmt_moeda(resumo['margem_total'])}\n"
    )

    keyboard = [
        [InlineKeyboardButton(
            f"✅ Fechar acerto ({_fmt_moeda(resumo['valor_total'])})",
            callback_data=f"dev_acerto_fechar_{revenda['id']}"
        )],
        [InlineKeyboardButton(
            "📜 Histórico de acertos",
            callback_data=f"dev_acerto_hist_{revenda['id']}"
        )],
        [InlineKeyboardButton("🔙 Voltar", callback_data=f"dev_rev_{revenda['id']}")],
    ]

    await _send(update, texto, keyboard)


async def cmd_acerto_confirmar(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda_id: int):
    if not _is_dev(update):
        return await _negar(update)

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return await _send(update, "❌ Revenda não encontrada.")

    resumo = db.resumo_para_acerto(revenda_id)
    if not resumo or (resumo["valor_total"] <= 0 and resumo["qtd_reativacoes"] <= 0):
        return await _send(update, "✅ Nada a acertar.")

    acerto_id = db.fechar_acerto(revenda_id)
    if not acerto_id:
        return await _send(update, "❌ Erro ao fechar acerto.")

    db.add_log(
        acao="acerto_fechado",
        detalhes=f"Revenda {revenda['slug']} | R$ {resumo['valor_total']:.2f} | "
                 f"{resumo['qtd_ativacoes']} ativações + {resumo['qtd_reativacoes']} reativações",
        revenda_id=revenda_id,
    )

    total_pago = db.total_recebido_revenda(revenda_id)

    await _send(
        update,
        f"✅ *ACERTO FECHADO!*\n\n"
        f"🏪 Revenda: *{_esc(revenda['nome'])}*\n"
        f"💰 Valor recebido: *{_fmt_moeda(resumo['valor_total'])}*\n"
        f"🎯 Ativações: *{resumo['qtd_ativacoes']}*\n"
        f"🔄 Reativações: *{resumo['qtd_reativacoes']}*\n\n"
        f"💵 *Total já recebido:* {_fmt_moeda(total_pago)}\n\n"
        f"🔄 *Contador ZERADO.* Próximas compras contam do zero."
    )


async def cmd_acerto_historico(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda_id: int):
    if not _is_dev(update):
        return await _negar(update)

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return await _send(update, "❌ Revenda não encontrada.")

    acertos = db.listar_acertos(revenda_id, limite=15)

    if not acertos:
        return await _send(
            update,
            f"📭 Nenhum acerto registrado para *{_esc(revenda['nome'])}*."
        )

    texto = f"📜 *HISTÓRICO DE ACERTOS — {_esc(revenda['nome'])}*\n\n"

    total_recebido = 0
    for a in acertos:
        total_recebido += a["valor_total"]
        try:
            dt = datetime.fromisoformat(a["criado_em"])
            data_str = dt.strftime("%d/%m/%Y %H:%M")
        except Exception:
            data_str = a["criado_em"]

        texto += (
            f"📅 *{data_str}*\n"
            f"   💰 {_fmt_moeda(a['valor_total'])}\n"
            f"   🎯 {a['qtd_ativacoes']} ativações | 🔄 {a['qtd_reativacoes']} reativ.\n"
        )
        if a.get("observacao"):
            texto += f"   📝 {_esc(a['observacao'])}\n"
        texto += "\n"

    texto += f"━━━━━━━━━━━━━━━━━━━━━\n"
    texto += f"💵 *Total recebido:* {_fmt_moeda(total_recebido)}"

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"dev_rev_{revenda_id}")]]
    await _send(update, texto, keyboard)


# ============================================================
# STATS GLOBAIS
# ============================================================

async def stats_globais(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    rows = db.stats_todas_revendas()

    if not rows:
        return await _send(update, "📭 Nenhuma revenda cadastrada.")

    total_compras = sum(r.get("total_compras") or 0 for r in rows)
    total_ativadas = sum(r.get("ativadas") or 0 for r in rows)
    total_fat = sum(r.get("faturamento") or 0 for r in rows)
    total_reac = sum(r.get("reativacoes") or 0 for r in rows)

    texto = (
        "📊 *ESTATÍSTICAS GLOBAIS*\n\n"
        f"🏪 *Revendas:* {len(rows)}\n"
        f"🛒 *Compras:* {total_compras}\n"
        f"✅ *Ativadas:* {total_ativadas}\n"
        f"🔄 *Reativações:* {total_reac}\n"
        f"💰 *Faturamento:* {_fmt_moeda(total_fat)}\n\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        "🏆 *TOP 10 REVENDAS*\n\n"
    )

    ordenadas = sorted(rows, key=lambda x: x.get("faturamento") or 0, reverse=True)

    for i, r in enumerate(ordenadas[:10], 1):
        fat = r.get("faturamento") or 0
        ativ = r.get("ativadas") or 0
        total = r.get("total_compras") or 0
        reac = r.get("reativacoes") or 0

        texto += (
            f"{i}. *{_esc(r['nome'])}*\n"
            f"   🛒 {total}x | ✅ {ativ} | 🔄 {reac}\n"
            f"   💰 {_fmt_moeda(fat)}\n\n"
        )

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="dev_painel")]]
    await _send(update, texto, keyboard)


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await stats_globais(update, context)


async def cmd_stats_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await stats_globais(update, context)


async def cmd_statsrevenda(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    args = context.args
    if not args:
        return await _send(
            update,
            "Uso: `/statsrevenda <slug>`\nEx: `/statsrevenda amigo-loja`"
        )

    slug = args[0].strip().lower()
    revenda = db.get_revenda_por_slug(slug)
    if not revenda:
        return await _send(update, f"❌ Revenda `{slug}` não encontrada.")

    return await ver_revenda(update, context, revenda["id"])


# ============================================================
# VENDAS DO DIA
# ============================================================

async def cmd_vendas_hoje(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    with db._LOCK:
        conn = db._conn()
        try:
            hoje = datetime.now().strftime("%Y-%m-%d")
            rows = conn.execute("""
                SELECT c.*, r.nome AS revenda_nome, r.slug AS revenda_slug
                FROM compras c
                JOIN revendas r ON r.id = c.revenda_id
                WHERE date(c.criado_em) = ?
                ORDER BY c.criado_em DESC
                LIMIT 30
            """, (hoje,)).fetchall()
            compras = [dict(r) for r in rows]
        finally:
            conn.close()

    if not compras:
        texto = f"📭 Nenhuma venda hoje ({datetime.now().strftime('%d/%m/%Y')})."
    else:
        texto = f"📅 *VENDAS DE HOJE* ({len(compras)})\n\n"
        for c in compras:
            emoji = {"ativa": "✅", "falha": "❌", "pendente": "⏳",
                     "processando": "🔄", "expirada": "⌛"}.get(c["status_ativacao"], "❓")
            hora = c["criado_em"][11:16] if c["criado_em"] else "?"
            texto += (
                f"{emoji} `{c['compra_uid']}` — {_esc(c['revenda_nome'])}\n"
                f"   {_esc(get_nome_produto(c['produto']))} | {_fmt_moeda(c['valor_pago'])}\n"
                f"   ⏰ {hora}\n\n"
            )

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="dev_painel")]]
    await _send(update, texto, keyboard)


# ============================================================
# BUSCAR COMPRA
# ============================================================

async def cmd_buscar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    args = context.args
    if not args:
        return await _send(update, "Uso: `/buscar <compra_uid>`")

    uid = args[0].strip()
    compra = db.get_compra(uid)
    if not compra:
        return await _send(update, f"❌ Compra `{uid}` não encontrada.")

    revenda = db.get_revenda_por_id(compra["revenda_id"])

    emoji_pag = {"paid": "💚", "pending": "🟡", "failed": "🔴",
                 "expired": "⌛"}.get(compra["status_pagamento"], "❓")
    emoji_ativ = {"ativa": "✅", "falha": "❌", "pendente": "⏳",
                  "processando": "🔄", "expirada": "⌛"}.get(compra["status_ativacao"], "❓")

    texto = (
        f"🔍 *COMPRA*\n\n"
        f"🆔 `{compra['compra_uid']}`\n"
        f"🏪 {_esc(revenda['nome'] if revenda else '?')} "
        f"(`{revenda['slug'] if revenda else '?'}`)\n\n"
        f"📦 {_esc(get_nome_produto(compra['produto']))}\n"
        f"💰 {_fmt_moeda(compra['valor_pago'])} | 💵 {_fmt_moeda(compra['custo'])}\n"
        f"📈 {_fmt_moeda(compra['margem'])}\n\n"
        f"💳 Pagamento: {emoji_pag} *{compra['status_pagamento']}*\n"
        f"🎯 Ativação: {emoji_ativ} *{compra['status_ativacao']}*\n"
        f"🔄 Reativações: *{compra.get('reativacoes_count', 0)}*\n"
        f"🎯 Tentativas: *{compra.get('tentativas', 0)}*\n"
    )

    if compra.get("codigo_cliente"):
        texto += f"🔢 Código: `{compra['codigo_cliente']}`\n"
    if compra.get("conta_usada"):
        texto += f"👤 Conta: `{_esc(compra['conta_usada'])}`\n"
    if compra.get("email_conta"):
        texto += f"📧 Email: `{_esc(compra['email_conta'])}`\n"
    if compra.get("pais"):
        texto += f"🌍 País: {_esc(compra['pais'])}\n"

    keyboard = []

    if compra["status_pagamento"] == "pending" and compra["status_ativacao"] == "pendente":
        keyboard.append([
            InlineKeyboardButton(
                "🔍 Verificar PIX (Dev)",
                callback_data=f"dev_verificar_pix_{uid}"
            )
        ])

    keyboard.append([InlineKeyboardButton("🔙 Voltar", callback_data="dev_painel")])

    await _send(update, texto, keyboard)


# ============================================================
# VERIFICAR PIX (DEV)
# ============================================================

async def verificar_pix_dev(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str):
    if not _is_dev(update):
        return await _negar(update)

    if update.callback_query:
        await update.callback_query.answer("🔍 Verificando...")

    compra = db.get_compra(uid)
    if not compra:
        return await _send(update, "❌ Compra não encontrada.")

    if not compra["payment_id"]:
        return await _send(update, "❌ Sem ID de pagamento.")

    try:
        from core import payment_manager
        check = payment_manager.verificar_pagamento(
            compra["revenda_id"],
            compra["payment_id"],
        )
    except Exception as e:
        return await _send(update, f"❌ Erro: {e}")

    status = check.get("status")

    if status == "pending":
        return await _send(
            update,
            f"🟡 *PIX ainda não foi pago*\n\n"
            f"🆔 `{uid}`\n\n"
            f"Verifique com o cliente."
        )

    if status != "paid":
        return await _send(
            update,
            f"⚠️ Status do PIX: `{status}`\n\n"
            f"🆔 `{uid}`"
        )

    await _send(update, f"💰 PIX confirmado! Ativando `{uid}`...")

    db.marcar_compra_paga(uid, compra["payment_id"])
    db.atualizar_compra(uid, status_ativacao="processando")

    try:
        from core import activation_manager
        resultado = activation_manager.ativar(
            revenda_id=compra["revenda_id"],
            usuario_id=compra["usuario_id"],
            produto=compra["produto"],
            codigo=compra["codigo_cliente"],
            compra_uid=uid,
        )
    except Exception as e:
        db.atualizar_compra(uid, status_ativacao="falha")
        return await _send(update, f"❌ Erro na ativação: {e}")

    if resultado and resultado.get("success"):
        await _send(
            update,
            f"✅ *ATIVADO COM SUCESSO!*\n\n"
            f"🆔 `{uid}`\n"
            f"👤 Conta: `{_esc(resultado.get('conta_usada', '?'))}`\n"
            f"🌍 {_esc(resultado.get('pais', '?'))}"
        )
    else:
        erro = resultado.get("motivo") or resultado.get("error") if resultado else "erro"
        await _send(update, f"❌ Falha na ativação: {_esc(str(erro))}")


# ============================================================
# SUSPENDER / ATIVAR
# ============================================================

async def suspender_revenda(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda_id: int):
    if not _is_dev(update):
        return await _negar(update)

    db.atualizar_revenda(revenda_id, status="suspenso")
    await ver_revenda(update, context, revenda_id)


async def ativar_revenda(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda_id: int):
    if not _is_dev(update):
        return await _negar(update)

    db.atualizar_revenda(revenda_id, status="ativo")
    await ver_revenda(update, context, revenda_id)


# ============================================================
# UPLOAD INFO
# ============================================================

async def upload_info(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    texto = (
        "📤 *UPLOAD DE COOKIES*\n\n"
        "Envie um arquivo `.txt` de cookie direto aqui no chat.\n\n"
        "Formatos aceitos:\n"
        "• Netflix: `Netflix_*_*.txt`\n"
        "• HBO: `hbo_*.txt`\n"
        "• Crunchyroll: `crunchyroll_*.txt`\n"
        "• Prime: `prime_*.txt`\n"
        "• Claro: `claro_*.txt`\n\n"
        "O bot detecta o tipo automaticamente e distribui pra fila certa."
    )
    await _send(update, texto)


# ============================================================
# TEST MISTIC (compat — mantido)
# ============================================================

async def test_mistic(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)

    args = context.args
    if not args:
        return await _send(
            update,
            "Uso: `/test_mistic <slug_revenda>`\n"
            "Ex: `/test_mistic amigo-loja`"
        )

    slug = args[0].strip().lower()
    revenda = db.get_revenda_por_slug(slug)
    if not revenda:
        return await _send(update, f"❌ Revenda `{slug}` não encontrada.")

    if not revenda.get("mistic_ci") or not revenda.get("mistic_cs"):
        return await _send(update, "❌ Essa revenda não tem credenciais MisticPay.")

    try:
        from core import payment_manager
        check = payment_manager.testar_credenciais(
            revenda["mistic_ci"],
            revenda["mistic_cs"],
            module="mistic",
        )
    except Exception as e:
        return await _send(update, f"❌ Erro: {e}")

    if check.get("success"):
        return await _send(
            update,
            f"✅ *MisticPay OK!*\n\n"
            f"🏪 Revenda: {_esc(revenda['nome'])}\n"
            f"🔑 CI: `{payment_manager.mascarar_credenciais(revenda['mistic_ci'])}`\n\n"
            f"Credenciais válidas."
        )
    else:
        return await _send(
            update,
            f"❌ *MisticPay FALHOU*\n\n"
            f"⚠️ `{_esc(check.get('error', '?'))}`"
        )

# ============================================================
# CONVERSA: NOVA REVENDA
# ============================================================

async def nova_revenda_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return ConversationHandler.END

    if update.callback_query:
        await update.callback_query.answer()

    context.user_data.clear()
    context.user_data["nova_revenda"] = {}

    await _send(
        update,
        "➕ *NOVA REVENDA*\n\n"
        "Passo 1/8 — Digite o *slug* (identificador único):\n\n"
        "Ex: `amigo-loja`\n\n"
        "/cancelar pra sair."
    )
    return REV_SLUG


async def rev_slug(update: Update, context: ContextTypes.DEFAULT_TYPE):
    slug = update.message.text.strip().lower()
    if not slug or " " in slug:
        await _send(update, "❌ Slug inválido. Use só letras minúsculas, números e hífen:")
        return REV_SLUG

    if db.get_revenda_por_slug(slug):
        await _send(update, f"❌ Slug `{slug}` já existe. Digite outro:")
        return REV_SLUG

    context.user_data["nova_revenda"]["slug"] = slug
    await _send(update, "✅ Slug guardado.\n\nPasso 2/8 — Digite o *nome* da revenda:")
    return REV_NOME


async def rev_nome(update: Update, context: ContextTypes.DEFAULT_TYPE):
    nome = update.message.text.strip()
    if len(nome) < 2:
        await _send(update, "❌ Nome muito curto. Digite novamente:")
        return REV_NOME

    context.user_data["nova_revenda"]["nome"] = nome
    await _send(update, "✅ Nome guardado.\n\nPasso 3/8 — Digite o *Telegram ID* do dono (pegue no @userinfobot):")
    return REV_TELEGRAM_ID


async def rev_telegram_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    txt = update.message.text.strip()
    try:
        tid = int(txt)
        if tid <= 0: raise ValueError
    except ValueError:
        await _send(update, "❌ ID inválido. Digite só números:")
        return REV_TELEGRAM_ID

    context.user_data["nova_revenda"]["telegram_id"] = tid
    await _send(update, "✅ Telegram ID guardado.\n\nPasso 4/8 — Digite o *CI* da MisticPay:")
    return REV_MISTIC_CI


async def rev_mistic_ci(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ci = update.message.text.strip()
    if not ci:
        await _send(update, "❌ CI vazio. Digite novamente:")
        return REV_MISTIC_CI

    context.user_data["nova_revenda"]["mistic_ci"] = ci
    await _send(update, "✅ CI guardado.\n\nPasso 5/8 — Digite o *CS* da MisticPay:")
    return REV_MISTIC_CS


async def rev_mistic_cs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cs = update.message.text.strip()
    if not cs:
        await _send(update, "❌ CS vazio. Digite novamente:")
        return REV_MISTIC_CS

    context.user_data["nova_revenda"]["mistic_cs"] = cs
    await _send(update, "✅ CS guardado.\n\nPasso 6/8 — Digite o *link de suporte* (ou `-` pra pular):")
    return REV_LINK_SUPORTE


async def rev_link_suporte(update: Update, context: ContextTypes.DEFAULT_TYPE):
    link = update.message.text.strip()
    context.user_data["nova_revenda"]["link_suporte"] = None if link == "-" else link
    await _send(update, "✅ Guardado.\n\nPasso 7/8 — Digite o *link do grupo* (ou `-` pra pular):")
    return REV_LINK_GRUPO


async def rev_link_grupo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    link = update.message.text.strip()
    context.user_data["nova_revenda"]["link_grupo"] = None if link == "-" else link
    await _send(update, "✅ Guardado.\n\nPasso 8/8 — Digite a *janela de reativação* em dias (ex: `10`):")
    return REV_JANELA


async def rev_janela(update: Update, context: ContextTypes.DEFAULT_TYPE):
    txt = update.message.text.strip()
    try:
        dias = int(txt)
        if dias < 1: raise ValueError
    except ValueError:
        await _send(update, "❌ Número inválido. Digite novamente:")
        return REV_JANELA

    context.user_data["nova_revenda"]["janela_reativacao"] = dias

    d = context.user_data["nova_revenda"]
    texto = (
        "📋 *CONFIRMAR NOVA REVENDA*\n\n"
        f"🔗 Slug: `{d['slug']}`\n"
        f"🏪 Nome: *{_esc(d['nome'])}*\n"
        f"👤 Telegram ID: `{d['telegram_id']}`\n"
        f"🔑 CI: `{d['mistic_ci'][:8]}...`\n"
        f"🔑 CS: `{d['mistic_cs'][:8]}...`\n"
        f"🆘 Suporte: {d.get('link_suporte') or '—'}\n"
        f"👥 Grupo: {d.get('link_grupo') or '—'}\n"
        f"⏱ Janela: {d['janela_reativacao']} dias\n\n"
        "Confirma a criação?"
    )

    keyboard = [
        [InlineKeyboardButton("✅ Criar", callback_data="rev_confirmar_sim")],
        [InlineKeyboardButton("❌ Cancelar", callback_data="rev_confirmar_nao")],
    ]

    await _send(update, texto, keyboard)
    return REV_CONFIRMAR


async def rev_confirmar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "rev_confirmar_nao":
        await _send(update, "❌ Criação cancelada.")
        context.user_data.clear()
        return ConversationHandler.END

    d = context.user_data.get("nova_revenda", {})
    if not d.get("slug"):
        await _send(update, "❌ Sessão expirada.")
        return ConversationHandler.END

    try:
        revenda_id = db.criar_revenda(
            slug=d["slug"],
            nome=d["nome"],
            telegram_id=d["telegram_id"],
            mistic_ci=d["mistic_ci"],
            mistic_cs=d["mistic_cs"],
            link_suporte=d.get("link_suporte"),
            link_grupo=d.get("link_grupo"),
            janela_reativacao=d.get("janela_reativacao", 10),
        )
    except Exception as e:
        await _send(update, f"❌ Erro ao criar: {_esc(str(e)[:200])}")
        context.user_data.clear()
        return ConversationHandler.END

    # 🆕 PAYMENT — configura o módulo inicial (mistic) + credenciais
    try:
        db.set_payment_module(revenda_id, "mistic")
        db.set_payment_creds(revenda_id, {
            "ci": d["mistic_ci"],
            "cs": d["mistic_cs"],
        })
    except Exception as e:
        print(f"⚠️ Erro ao configurar payment: {e}", flush=True)

    await _send(
        update,
        f"✅ *REVENDA CRIADA!*\n\n"
        f"🏪 {_esc(d['nome'])}\n"
        f"🔗 `{d['slug']}`\n"
        f"🆔 ID interno: `{revenda_id}`\n"
        f"💳 Módulo: MisticPay\n\n"
        f"Use `/rev_*` pra ajustar configurações, ou abra o painel."
    )

    context.user_data.clear()
    return ConversationHandler.END


# ============================================================
# /rev_set_* — ajustes rápidos
# ============================================================

async def rev_set_janela(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)
    args = context.args
    if len(args) < 2:
        return await _send(update, "Uso: `/rev_set_janela <slug> <dias>`")
    rev = db.get_revenda_por_slug(args[0].lower())
    if not rev:
        return await _send(update, "❌ Revenda não encontrada.")
    try:
        dias = int(args[1])
    except ValueError:
        return await _send(update, "❌ Valor inválido.")
    db.atualizar_revenda(rev["id"], janela_reativacao=dias)
    await _send(update, f"✅ Janela de `{rev['slug']}` → *{dias} dias*")


async def rev_set_max_reativ(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)
    args = context.args
    if len(args) < 2:
        return await _send(update, "Uso: `/rev_set_max_reativ <slug> <num>`")
    rev = db.get_revenda_por_slug(args[0].lower())
    if not rev:
        return await _send(update, "❌ Revenda não encontrada.")
    try:
        num = int(args[1])
    except ValueError:
        return await _send(update, "❌ Valor inválido.")
    db.atualizar_revenda(rev["id"], max_reativacoes=num)
    await _send(update, f"✅ Máx. reativações de `{rev['slug']}` → *{num}x*")


async def rev_set_mistic(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)
    args = context.args
    if len(args) < 3:
        return await _send(update, "Uso: `/rev_set_mistic <slug> <ci> <cs>`")
    rev = db.get_revenda_por_slug(args[0].lower())
    if not rev:
        return await _send(update, "❌ Revenda não encontrada.")

    ci, cs = args[1], args[2]

    # Atualiza legacy
    db.atualizar_revenda(rev["id"], mistic_ci=ci, mistic_cs=cs)

    # 🆕 Atualiza payment_creds_json se o módulo for mistic
    cfg = db.get_payment_config(rev["id"])
    if cfg.get("module") == "mistic":
        db.set_payment_creds(rev["id"], {"ci": ci, "cs": cs})

    try:
        from core import payment_manager
        payment_manager.invalidar_cache(rev["id"])
    except Exception:
        pass

    await _send(update, f"✅ MisticPay de `{rev['slug']}` atualizado.")


async def rev_set_link_suporte(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)
    args = context.args
    if len(args) < 2:
        return await _send(update, "Uso: `/rev_set_link_suporte <slug> <link>`")
    rev = db.get_revenda_por_slug(args[0].lower())
    if not rev:
        return await _send(update, "❌ Revenda não encontrada.")
    db.atualizar_revenda(rev["id"], link_suporte=args[1])
    await _send(update, f"✅ Link de suporte de `{rev['slug']}` atualizado.")


async def rev_set_link_grupo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)
    args = context.args
    if len(args) < 2:
        return await _send(update, "Uso: `/rev_set_link_grupo <slug> <link>`")
    rev = db.get_revenda_por_slug(args[0].lower())
    if not rev:
        return await _send(update, "❌ Revenda não encontrada.")
    db.atualizar_revenda(rev["id"], link_grupo=args[1])
    await _send(update, f"✅ Link do grupo de `{rev['slug']}` atualizado.")


async def rev_set_preco(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not _is_dev(update):
        return await _negar(update)
    args = context.args
    if len(args) < 4:
        return await _send(update, "Uso: `/rev_set_preco <slug> <produto> <custo> <venda>`")

    rev = db.get_revenda_por_slug(args[0].lower())
    if not rev:
        return await _send(update, "❌ Revenda não encontrada.")

    produto = args[1].strip().lower()
    if produto not in PRODUTOS:
        return await _send(update, f"❌ Produto `{produto}` não existe.")

    try:
        custo = float(args[2].replace(",", "."))
        venda = float(args[3].replace(",", "."))
    except ValueError:
        return await _send(update, "❌ Valores inválidos.")

    price_manager.set_preco_manual(rev["id"], produto, custo, venda)
    await _send(
        update,
        f"✅ Preço de `{rev['slug']}` / `{produto}`\n"
        f"💵 Custo: *{_fmt_moeda(custo)}*\n"
        f"💰 Venda: *{_fmt_moeda(venda)}*"
    )


# ============================================================
# CANCELAR CONVERSA
# ============================================================

async def cancelar_conversa(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await _send(update, "❌ Operação cancelada.")
    return ConversationHandler.END


# ============================================================
# 🆕 DEV CALLBACK ROUTER — DISPATCHER CENTRAL
# ============================================================

async def dev_callback_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Dispatcher central dos callbacks `dev_*`.
    Ordem importa: prefixos mais longos primeiro.
    """
    if not _is_dev(update):
        return await _negar(update)

    query = update.callback_query
    data = query.data or ""

    # ─────────────────────────────────────────────
    # 🆕 PAYMENT
    # ─────────────────────────────────────────────

    if data == "dev_pay_stats":
        return await pay_stats(update, context)

    if data.startswith("dev_paymod_menu_"):
        return await paymod_menu(update, context)

    # dev_paymod_pick_<revenda_id>_<module_name> → tratado no ConversationHandler
    # (não cai aqui porque a conversa intercepta antes)

    # ─────────────────────────────────────────────
    # MENSALIDADES
    # ─────────────────────────────────────────────

    if data == "dev_mens_list":
        return await mens_listar(update, context)

    if data.startswith("dev_mens_cat_"):
        cat = data.replace("dev_mens_cat_", "")
        return await mens_listar_categoria(update, context, cat)

    if data.startswith("dev_mens_ver_"):
        rid = int(data.replace("dev_mens_ver_", ""))
        return await mens_ver(update, context, rid)

    if data.startswith("dev_mens_iniciar_"):
        rid = int(data.replace("dev_mens_iniciar_", ""))
        return await mens_iniciar(update, context, rid)

    if data.startswith("dev_mens_marcar_pago_"):
        rid = int(data.replace("dev_mens_marcar_pago_", ""))
        return await mens_marcar_pago_confirmar(update, context, rid)

    if data.startswith("dev_mens_confirmar_"):
        rid = int(data.replace("dev_mens_confirmar_", ""))
        return await mens_confirmar_pagamento(update, context, rid)

    if data.startswith("dev_mens_recusar_"):
        rid = int(data.replace("dev_mens_recusar_", ""))
        return await mens_recusar(update, context, rid)

    if data.startswith("dev_mens_renovar_"):
        rid = int(data.replace("dev_mens_renovar_", ""))
        return await mens_renovar(update, context, rid)

    if data.startswith("dev_mens_hist_"):
        rid = int(data.replace("dev_mens_hist_", ""))
        return await mens_historico(update, context, rid)

    # dev_mens_edit_* → ConversationHandler (não cai aqui)

    # ─────────────────────────────────────────────
    # REVENDAS
    # ─────────────────────────────────────────────

    if data == "dev_revendas":
        return await listar_revendas(update, context)

    if data == "dev_nova_revenda":
        return await nova_revenda_start(update, context)

    if data == "dev_painel":
        return await cmd_dev(update, context)

    if data == "dev_stats":
        return await stats_globais(update, context)

    if data == "dev_vendas_hoje":
        return await cmd_vendas_hoje(update, context)

    if data == "dev_buscar":
        return await _send(update, "Uso: `/buscar <compra_uid>`")

    if data == "dev_limpar_pendentes":
        return await cmd_limpar_pendentes(update, context)

    if data == "dev_backup":
        return await cmd_backup(update, context)

    if data.startswith("dev_rev_"):
        rid = int(data.replace("dev_rev_", ""))
        return await ver_revenda(update, context, rid)

    if data.startswith("dev_vendas_rev_"):
        # dev_vendas_rev_<id> ou dev_vendas_rev_<id>_<pag>
        parts = data.replace("dev_vendas_rev_", "").split("_")
        rid = int(parts[0])
        pag = int(parts[1]) if len(parts) > 1 else 0
        return await ver_vendas_da_revenda(update, context, rid, pag)

    if data.startswith("dev_suspender_"):
        rid = int(data.replace("dev_suspender_", ""))
        return await suspender_revenda(update, context, rid)

    if data.startswith("dev_ativar_"):
        rid = int(data.replace("dev_ativar_", ""))
        return await ativar_revenda(update, context, rid)

    # dev_edit_* → ConversationHandlers (edit_nome, edit_precos, etc.)
    if data.startswith("dev_edit_") and data != "dev_edit_paymod_menu":
        # dev_edit_<id> (menu)
        rid = int(data.replace("dev_edit_", ""))
        return await editar_revenda_menu(update, context)

    # ─────────────────────────────────────────────
    # COMPRAS
    # ─────────────────────────────────────────────

    if data.startswith("dev_ver_compra_"):
        uid = data.replace("dev_ver_compra_", "")
        return await ver_compra_dev(update, context, uid)

    if data.startswith("dev_consultar_compra_"):
        uid = data.replace("dev_consultar_compra_", "")
        return await dev_consultar_compra(update, context, uid)

    if data.startswith("dev_reativar_compra_"):
        uid = data.replace("dev_reativar_compra_", "")
        return await dev_reativar_compra(update, context, uid)

    if data.startswith("dev_reat_reenvio_"):
        uid = data.replace("dev_reat_reenvio_", "")
        return await executar_reativacao_dev(update, context, uid, "reenvio")

    if data.startswith("dev_reat_nova_"):
        uid = data.replace("dev_reat_nova_", "")
        return await executar_reativacao_dev(update, context, uid, "nova")

    if data.startswith("dev_dados_compra_"):
        uid = data.replace("dev_dados_compra_", "")
        return await dev_dados_compra(update, context, uid)

    if data.startswith("dev_verificar_pix_"):
        uid = data.replace("dev_verificar_pix_", "")
        return await verificar_pix_dev(update, context, uid)

    # ─────────────────────────────────────────────
    # ACERTO
    # ─────────────────────────────────────────────

    if data.startswith("dev_acerto_fechar_"):
        rid = int(data.replace("dev_acerto_fechar_", ""))
        return await cmd_acerto_confirmar(update, context, rid)

    if data.startswith("dev_acerto_hist_"):
        rid = int(data.replace("dev_acerto_hist_", ""))
        return await cmd_acerto_historico(update, context, rid)

    if data.startswith("dev_acerto_"):
        rid = int(data.replace("dev_acerto_", ""))
        return await cmd_acerto_confirmar(update, context, rid)

    # ─────────────────────────────────────────────
    # Fallback
    # ─────────────────────────────────────────────

    await query.answer("⚠️ Ação não reconhecida.")