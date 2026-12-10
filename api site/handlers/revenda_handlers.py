# handlers/revenda_handlers.py
# ============================================================
# Comandos da REVENDA no Telegram (NAVEGAÇÃO OTIMIZADA)
# ============================================================

import re
import asyncio
import json
from datetime import datetime, timedelta

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes, ConversationHandler

from config import DEV_ID, PRODUTOS, get_nome_produto, listar_produtos
from core import database as db
from core import price_manager
from core import activation_manager
from core import mensalidade_manager


# ============================================================
# ESTADOS
# ============================================================

(
    REAT_CAMPO_CODIGO,
    REAT_ESCOLHA,
    REAT_CODIGO_NOVO,
    PRECO_PRODUTO,
    PRECO_VALOR,
    MANUAL_PRODUTO,
    MANUAL_CODIGO,
    # 🆕 Mensalidade
    MENS_VALOR_CUSTOM,
) = range(8)

HIST_POR_PAGINA = 10


# ============================================================
# HELPERS
# ============================================================

def formatar_moeda(valor) -> str:
    try:
        return f"R$ {float(valor):.2f}".replace(".", ",")
    except Exception:
        return "R$ 0,00"


def escape_md(text: str) -> str:
    if text is None:
        return ""
    chars = r"_*[]()~`>#+-=|{}.!"
    return "".join(f"\\{c}" if c in chars else c for c in str(text))


def get_revenda_from_update(update: Update):
    user = update.effective_user
    if not user:
        return None
    try:
        return db.get_revenda_por_telegram(user.id)
    except Exception:
        return None


def _is_netflix(produto: str) -> bool:
    return (produto or "").startswith("netflix")


async def send_simples(update: Update, texto: str, parse_mode="Markdown"):
    msg = update.message or (update.callback_query.message if update.callback_query else None)
    if msg:
        try:
            await msg.reply_text(texto, parse_mode=parse_mode)
        except Exception:
            await msg.reply_text(texto)


async def send_or_edit(update: Update, texto: str, keyboard=None, parse_mode="Markdown"):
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


# ============================================================
# PAINEL PRINCIPAL (COM MENSALIDADE)
# ============================================================

async def painel_revenda(update: Update, context: ContextTypes.DEFAULT_TYPE, revenda=None):
    if revenda is None:
        revenda = get_revenda_from_update(update)

    if not revenda:
        return await send_simples(update, "❌ Você não é uma revenda ativa.")

    if revenda["status"] != "ativo":
        return await send_simples(update, "⏸ Sua revenda está suspensa. Fale com o suporte.")

    try:
        stats = db.contar_compras_revenda(revenda["id"])
        resumo = db.resumo_para_acerto(revenda["id"])
    except Exception:
        stats = {}
        resumo = {}

    total = stats.get("total", 0) or 0
    ativas = stats.get("ativas", 0) or 0
    faturamento = stats.get("faturamento", 0) or 0

    # 🆕 Mensalidade
    info_mens = mensalidade_manager.get_info(revenda["id"])
    total_a_pagar = mensalidade_manager.calcular_total_a_pagar(revenda["id"])

    status_mens_txt = mensalidade_manager.texto_status(info_mens) if info_mens.get("ok") else "❓"
    venc_txt = mensalidade_manager.texto_vencimento(info_mens.get("vencimento")) if info_mens.get("ok") else "—"

    valor_total_pagar = total_a_pagar.get("total", 0) if total_a_pagar.get("ok") else 0
    vencida = info_mens.get("vencida", False) if info_mens.get("ok") else False

    texto = (
        f"🏪 *PAINEL — {escape_md(revenda['nome'])}*\n\n"
        f"{status_mens_txt}  |  📅 Vence: *{venc_txt}*\n"
    )

    if vencida:
        texto += f"🔴 *MENSALIDADE VENCIDA*\n"
        texto += f"💵 A pagar: *{formatar_moeda(valor_total_pagar)}*\n"
        texto += f"⚠️ *Novas vendas bloqueadas*\n\n"
    else:
        texto += f"💵 A pagar: *{formatar_moeda(valor_total_pagar)}*\n\n"

    texto += (
        f"📦 *Vendas:* Total {total} | ✅ Ativas {ativas}\n"
        f"💰 *Meu faturamento:* {formatar_moeda(faturamento)}\n\n"
        f"O que você deseja fazer?"
    )

    keyboard = []

    if vencida:
        keyboard.append([InlineKeyboardButton(
            f"💰 Pagar Mensalidade ({formatar_moeda(valor_total_pagar)})",
            callback_data="rev_mens_pagar"
        )])

    keyboard += [
        [InlineKeyboardButton("🛒 Vendas", callback_data="rev_vendas"),
         InlineKeyboardButton("🔍 Buscar", callback_data="rev_buscar_btn"),
         InlineKeyboardButton("🧾 Acerto", callback_data="rev_acerto")],

        [InlineKeyboardButton("📊 Estatísticas", callback_data="rev_stats"),
         InlineKeyboardButton("📜 Histórico", callback_data="rev_historico")],

        [InlineKeyboardButton("💰 Preços", callback_data="rev_precos"),
         InlineKeyboardButton("🛒 Venda Manual", callback_data="rev_manual_start")],

        [InlineKeyboardButton("💳 Mensalidade", callback_data="rev_mens_ver")],

        [InlineKeyboardButton("🔗 Meus Links", callback_data="rev_link")],

        [InlineKeyboardButton("💬 Suporte", callback_data="rev_suporte"),
         InlineKeyboardButton("⚙️ Configurações", callback_data="rev_config")],
    ]

    await send_or_edit(update, texto, keyboard)


# ============================================================
# 🆕 MENSALIDADE — VER DETALHE
# ============================================================

async def mens_ver(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    if update.callback_query:
        await update.callback_query.answer()

    info = mensalidade_manager.get_info(revenda["id"])
    total = mensalidade_manager.calcular_total_a_pagar(revenda["id"])

    if not info.get("ok"):
        return await send_simples(update, "❌ Erro ao carregar mensalidade.")

    status_txt = mensalidade_manager.texto_status(info)
    venc_txt = mensalidade_manager.texto_vencimento(info.get("vencimento"))
    ativada_txt = mensalidade_manager.texto_vencimento(info.get("ativada_em"))

    texto = (
        f"💳 *MINHA MENSALIDADE*\n\n"
        f"📌 Status: {status_txt}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 *Valor mensal:* {formatar_moeda(info.get('valor', 0))}\n"
        f"📅 *Vencimento:* {venc_txt}\n"
        f"🗓 *Iniciada em:* {ativada_txt}\n"
    )

    dias = info.get("dias_restantes")
    if dias is not None:
        if dias < 0:
            texto += f"⏰ *Venceu há* {abs(dias)} dias\n"
        elif dias == 0:
            texto += f"⏰ *Vence HOJE*\n"
        else:
            texto += f"⏰ *Vence em* {dias} dias\n"

    texto += "\n━━━━━━━━━━━━━━━━━━━━━\n"

    if total.get("ok"):
        texto += (
            f"🧾 *ACERTO DO PERÍODO*\n"
            f"  🎯 Ativações: *{total.get('qtd_ativacoes', 0)}*\n"
            f"  🔄 Reativações: *{total.get('qtd_reativacoes', 0)}*\n"
            f"  💵 Custo ativações: {formatar_moeda(total.get('custo_ativacoes', 0))}\n"
            f"  💳 Mensalidade: {formatar_moeda(total.get('mensalidade', 0))}\n\n"
            f"💰 *TOTAL A PAGAR: {formatar_moeda(total.get('total', 0))}*\n"
        )

    total_pago = db.mens_total_pago(revenda["id"])
    texto += f"\n💵 *Total já pago:* {formatar_moeda(total_pago)}\n"

    keyboard = []

    if info.get("status") == "aguardando_ativacao":
        texto += "\n⏸ *Aguardando liberação pelo suporte.*\n"
        texto += "As ativações só passam a contar quando for ativada."
    else:
        keyboard.append([InlineKeyboardButton(
            f"💰 Pagar via PIX ({formatar_moeda(total.get('total', 0))})",
            callback_data="rev_mens_pagar"
        )])

    keyboard.append([InlineKeyboardButton(
        "📜 Histórico de Pagamentos",
        callback_data="rev_mens_hist"
    )])

    keyboard.append([InlineKeyboardButton("🔙 Voltar", callback_data="rev_painel")])

    await send_or_edit(update, texto, keyboard)


# ============================================================
# 🆕 MENSALIDADE — PAGAR (GERA PIX)
# ============================================================

async def mens_pagar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    if update.callback_query:
        await update.callback_query.answer("💳 Gerando PIX...")

    info = mensalidade_manager.get_info(revenda["id"])
    if not info.get("ok"):
        return await send_simples(update, "❌ Erro ao carregar mensalidade.")

    if info.get("status") == "aguardando_ativacao":
        return await send_simples(
            update,
            "⏸ *Sua mensalidade ainda não foi iniciada.*\n\n"
            "Fale com o suporte pra liberar."
        )

    total = mensalidade_manager.calcular_total_a_pagar(revenda["id"])
    if not total.get("ok"):
        return await send_simples(update, "❌ Erro ao calcular valor.")

    valor = total.get("total", 0)
    if valor <= 0:
        return await send_simples(update, "✅ Você não tem nada a pagar no momento.")

    await send_simples(update, f"💳 Gerando PIX de *{formatar_moeda(valor)}*...\nAguarde...")

    resultado = mensalidade_manager.criar_pix(
        revenda_id=revenda["id"],
        valor=valor,
        descricao=f"Mensalidade - {revenda.get('nome', 'Revenda')}",
    )

    if not resultado.get("ok"):
        erro = resultado.get("erro", "desconhecido")
        mapa_erros = {
            "sem_credenciais_bot": "⚙️ Configuração do bot incompleta. Fale com o suporte.",
            "valor_invalido": "❌ Valor inválido.",
            "mistic_offline": "📡 MisticPay offline. Tente mais tarde.",
            "mistic_timeout": "⏱ MisticPay demorou pra responder. Tente de novo.",
        }
        msg = mapa_erros.get(erro, f"❌ Erro: {erro}")
        return await send_simples(update, msg)

    pix_code = resultado.get("pix_code", "")
    tx_id = resultado.get("transaction_id", "")

    context.user_data["mens_tx_id"] = tx_id

    texto = (
        f"💳 *PAGAMENTO PIX*\n\n"
        f"💵 Valor: *{formatar_moeda(valor)}*\n\n"
        f"📋 *Copie o código abaixo:*\n"
        f"`{pix_code}`\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"💡 *Como pagar:*\n"
        f"1. Abra o app do seu banco\n"
        f"2. Escolha PIX Copia e Cola\n"
        f"3. Cole o código acima\n"
        f"4. Confirme o pagamento\n\n"
        f"⏳ Após pagar, clique em *Já Paguei*."
    )

    keyboard = [
        [InlineKeyboardButton("✅ Já Paguei — Confirmar", callback_data="rev_mens_confirmar")],
        [InlineKeyboardButton("🔙 Voltar", callback_data="rev_mens_ver")],
    ]

    await send_or_edit(update, texto, keyboard)


# ============================================================
# 🆕 MENSALIDADE — CONFIRMAR (ENVIA PRO DEV)
# ============================================================

async def mens_confirmar_pagamento(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    if update.callback_query:
        await update.callback_query.answer("⏳ Enviando...")

    tx_id = context.user_data.get("mens_tx_id")
    if not tx_id:
        return await send_simples(
            update,
            "❌ *Sessão expirada.*\n\nGere o PIX novamente."
        )

    total = mensalidade_manager.calcular_total_a_pagar(revenda["id"])
    if not total.get("ok"):
        return await send_simples(update, "❌ Erro ao calcular valor.")

    valor = total.get("total", 0)

    # Notifica o DEV com botões de confirmar/recusar
    try:
        texto_dev = (
            f"💰 *PAGAMENTO AGUARDANDO CONFIRMAÇÃO*\n\n"
            f"🏪 Revenda: *{escape_md(revenda['nome'])}* (`{revenda['slug']}`)\n"
            f"💵 Valor: *{formatar_moeda(valor)}*\n"
            f"🆔 TX: `{tx_id}`\n\n"
            f"Detalhes:\n"
            f"  • Ativações: {total.get('qtd_ativacoes', 0)}\n"
            f"  • Custo ativações: {formatar_moeda(total.get('custo_ativacoes', 0))}\n"
            f"  • Mensalidade: {formatar_moeda(total.get('mensalidade', 0))}\n"
        )

        keyboard_dev = InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "✅ Confirmar Recebimento",
                callback_data=f"dev_mens_confirmar_{revenda['id']}"
            )],
            [InlineKeyboardButton(
                "❌ Recusar",
                callback_data=f"dev_mens_recusar_{revenda['id']}"
            )],
            [InlineKeyboardButton(
                "👁 Ver Revenda",
                callback_data=f"dev_mens_ver_{revenda['id']}"
            )],
        ])

        await context.bot.send_message(
            chat_id=DEV_ID,
            text=texto_dev,
            parse_mode="Markdown",
            reply_markup=keyboard_dev,
        )
    except Exception as e:
        print(f"⚠️ Erro ao notificar DEV: {e}", flush=True)

    db.add_log(
        acao="mensalidade_cliente_confirmou",
        detalhes=f"Valor={valor:.2f}, TX={tx_id}",
        revenda_id=revenda["id"],
    )

    texto = (
        f"⏳ *PAGAMENTO ENVIADO PARA CONFIRMAÇÃO*\n\n"
        f"💵 Valor: *{formatar_moeda(valor)}*\n"
        f"🆔 TX: `{tx_id}`\n\n"
        f"Assim que o suporte confirmar, sua mensalidade será renovada.\n"
        f"Você receberá uma notificação aqui."
    )

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="rev_painel")]]
    await send_or_edit(update, texto, keyboard)

    context.user_data.pop("mens_tx_id", None)


# ============================================================
# 🆕 MENSALIDADE — HISTÓRICO
# ============================================================

async def mens_historico(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    if update.callback_query:
        await update.callback_query.answer()

    pagamentos = db.mens_listar_pagamentos(revenda["id"], limite=20)

    if not pagamentos:
        texto = "📭 *Nenhum pagamento registrado ainda.*"
        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="rev_mens_ver")]]
        return await send_or_edit(update, texto, keyboard)

    texto = f"📜 *HISTÓRICO DE PAGAMENTOS*\n\n"

    total = 0
    for p in pagamentos:
        total += p["valor"]
        try:
            dt = datetime.fromisoformat(p["criado_em"])
            data_str = dt.strftime("%d/%m/%Y")
        except Exception:
            data_str = p["criado_em"][:10]

        tipo_emoji = {"manual": "✏️", "pix": "💳", "auto": "🤖"}.get(p["tipo"], "❓")

        texto += (
            f"📅 *{data_str}*\n"
            f"   {tipo_emoji} {p['tipo'].capitalize()} — 💰 {formatar_moeda(p['valor'])}\n"
        )
        if p.get("observacao"):
            texto += f"   📝 {escape_md(p['observacao'][:60])}\n"
        texto += "\n"

    texto += f"━━━━━━━━━━━━━━━━━━━━━\n💵 *Total pago:* {formatar_moeda(total)}"

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="rev_mens_ver")]]
    await send_or_edit(update, texto, keyboard)


# ============================================================
# BUSCA (COM BOTÃO DE CANCELAR)
# ============================================================

async def buscar_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.callback_query:
        await update.callback_query.answer()

    context.user_data["busca_modo"] = True

    await send_or_edit(
        update,
        "🔍 *BUSCAR VENDA*\n\n"
        "Digite o *ID da venda* (ex: `c2a907e58ceca`) ou o *E-mail* do cliente:\n\n"
        "Ou clique abaixo para voltar:",
        keyboard=[[InlineKeyboardButton("🔙 Cancelar", callback_data="rev_painel")]]
    )
    return ConversationHandler.END


async def receber_busca(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("busca_modo"):
        return

    termo = update.message.text.strip().lower()
    context.user_data.pop("busca_modo", None)

    if termo in ("/cancelar", "cancelar"):
        return await cancelar_conversa(update, context)

    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    try:
        with db._LOCK:
            conn = db._conn()
            if termo.startswith("c") and len(termo) > 10:
                row = conn.execute(
                    "SELECT compra_uid FROM compras WHERE compra_uid = ? AND revenda_id = ?",
                    (termo, revenda["id"])
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT compra_uid FROM compras WHERE email_conta LIKE ? AND revenda_id = ? ORDER BY criado_em DESC LIMIT 1",
                    (f"%{termo}%", revenda["id"])
                ).fetchone()
            conn.close()

        if row:
            await ver_venda(update, context, row["compra_uid"])
        else:
            await send_simples(update, f"❌ Nenhuma venda encontrada com `{termo}`.")
            await send_or_edit(
                update,
                "O que deseja fazer?",
                keyboard=[[InlineKeyboardButton("🔙 Painel", callback_data="rev_painel")]]
            )

    except Exception as e:
        await send_simples(update, f"❌ Erro na busca: {e}")


# ============================================================
# MEU ACERTO (REFORMULADO COM MENSALIDADE)
# ============================================================

async def meu_acerto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    resumo = db.resumo_para_acerto(revenda["id"])
    info_mens = mensalidade_manager.get_info(revenda["id"])
    total_a_pagar = mensalidade_manager.calcular_total_a_pagar(revenda["id"])

    ultimo = resumo.get("ultimo_acerto_em")
    if ultimo:
        try:
            dt = datetime.fromisoformat(ultimo)
            ultimo_str = dt.strftime("%d/%m/%Y às %H:%M")
        except Exception:
            ultimo_str = ultimo
    else:
        ultimo_str = "nunca"

    qtd_ativ = resumo.get("qtd_ativacoes", 0) or 0
    qtd_reac = resumo.get("qtd_reativacoes", 0) or 0
    reac_reenv = resumo.get("reac_reenvios", 0) or 0
    reac_novas = resumo.get("reac_novas_contas", 0) or 0
    custo_ativ = resumo.get("custo_total", 0) or 0
    valor_total_ativ = resumo.get("valor_total", 0) or 0

    total_pago = db.total_recebido_revenda(revenda["id"])

    # Status mensalidade
    status_mens_txt = mensalidade_manager.texto_status(info_mens) if info_mens.get("ok") else "❓"
    venc_txt = mensalidade_manager.texto_vencimento(info_mens.get("vencimento")) if info_mens.get("ok") else "—"
    valor_mens = info_mens.get("valor", 0) if info_mens.get("ok") else 0

    texto = (
        f"🧾 *MEU ACERTO*\n\n"
        f"📅 Desde: `{ultimo_str}`\n"
        f"📅 Vence: *{venc_txt}*\n"
        f"{status_mens_txt}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"📦 *ATIVAÇÕES*\n"
        f"  🎯 Ativações: *{qtd_ativ}*\n"
        f"  🔄 Reativações: *{qtd_reac}*\n"
        f"     • Reenvios: {reac_reenv}\n"
        f"     • Novas contas: {reac_novas}\n"
        f"  💵 Custo: *{formatar_moeda(custo_ativ)}*\n\n"
        f"💳 *MENSALIDADE*\n"
        f"  💵 Valor: *{formatar_moeda(valor_mens)}*\n\n"
    )

    if total_a_pagar.get("ok"):
        texto += (
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"💰 *TOTAL A PAGAR:*\n"
            f"*{formatar_moeda(total_a_pagar.get('total', 0))}*\n\n"
        )

    texto += f"💵 *Total já pago:* {formatar_moeda(total_pago)}\n\n"
    texto += f"💡 Use o botão *Pagar via PIX* abaixo."

    keyboard = []

    if info_mens.get("status") != "aguardando_ativacao":
        keyboard.append([InlineKeyboardButton(
            f"💰 Pagar via PIX ({formatar_moeda(total_a_pagar.get('total', 0))})",
            callback_data="rev_mens_pagar"
        )])

    keyboard.append([InlineKeyboardButton("📜 Histórico de Acertos", callback_data="rev_acerto_hist")])
    keyboard.append([InlineKeyboardButton("🔙 Voltar", callback_data="rev_painel")])

    await send_or_edit(update, texto, keyboard)


async def meu_acerto_historico(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    acertos = db.listar_acertos(revenda["id"], limite=15)

    if not acertos:
        texto = f"📭 *Nenhum acerto registrado ainda.*"
        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="rev_acerto")]]
        return await send_or_edit(update, texto, keyboard)

    texto = f"📜 *HISTÓRICO DE ACERTOS*\n\n"

    total = 0
    for a in acertos:
        total += a["valor_total"]
        try:
            dt = datetime.fromisoformat(a["criado_em"])
            data_str = dt.strftime("%d/%m/%Y")
        except Exception:
            data_str = a["criado_em"][:10]

        texto += (
            f"📅 *{data_str}*\n"
            f"   💰 {formatar_moeda(a['valor_total'])}\n"
            f"   🎯 {a['qtd_ativacoes']} ativ. | 🔄 {a['qtd_reativacoes']} reativ.\n\n"
        )

    texto += f"━━━━━━━━━━━━━━━━━━━━━\n"
    texto += f"💵 *Total pago:* {formatar_moeda(total)}"

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="rev_acerto")]]
    await send_or_edit(update, texto, keyboard)


# ============================================================
# ESTATÍSTICAS
# ============================================================

async def mostrar_estatisticas(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    try:
        s = db.stats_revenda_simples(revenda["id"])
    except Exception as e:
        return await send_simples(update, f"❌ Erro: {e}")

    hoje = s.get("hoje", {})
    semana = s.get("semana", {})
    mes = s.get("mes", {})
    total = s.get("total", {})
    grafico = s.get("grafico", [])
    top = s.get("top_produtos", [])

    if grafico:
        max_qtd = max((g["qtd"] for g in grafico), default=1) or 1
        linhas_grafico = ""
        for g in grafico:
            qtd = g["qtd"]
            blocos = int((qtd / max_qtd) * 10) if max_qtd > 0 else 0
            barra = "█" * blocos + "░" * (10 - blocos)
            linhas_grafico += f"  `{g['dia']}` {barra} *{qtd}*\n"
    else:
        linhas_grafico = "  (sem dados)\n"

    if top:
        linhas_top = ""
        for i, p in enumerate(top, 1):
            nome = get_nome_produto(p["produto"])
            linhas_top += f"  {i}. {escape_md(nome)} — *{p['total']}x*\n"
    else:
        linhas_top = "  (sem dados)\n"

    texto = (
        f"📊 *ESTATÍSTICAS — {escape_md(revenda['nome'])}*\n\n"
        f"📅 *HOJE*\n"
        f"  🛒 {hoje.get('total', 0)} vendas\n"
        f"  ✅ {hoje.get('ativas', 0)} ativas\n"
        f"  💰 {formatar_moeda(hoje.get('faturamento', 0) or 0)}\n\n"
        f"📅 *ÚLTIMOS 7 DIAS*\n"
        f"  🛒 {semana.get('total', 0)} vendas\n"
        f"  ✅ {semana.get('ativas', 0)} ativas\n"
        f"  💰 {formatar_moeda(semana.get('faturamento', 0) or 0)}\n\n"
        f"📅 *ÚLTIMOS 30 DIAS*\n"
        f"  🛒 {mes.get('total', 0)} vendas\n"
        f"  ✅ {mes.get('ativas', 0)} ativas\n"
        f"  💰 {formatar_moeda(mes.get('faturamento', 0) or 0)}\n\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"📈 *ÚLTIMOS 7 DIAS*\n"
        f"{linhas_grafico}\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🏆 *TOP 5 PRODUTOS*\n"
        f"{linhas_top}\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"💼 *TOTAL GERAL*\n"
        f"  🛒 {total.get('total', 0)} vendas\n"
        f"  ✅ {total.get('ativas', 0)} ativas\n"
        f"  💰 {formatar_moeda(total.get('faturamento', 0) or 0)}\n"
    )

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="rev_painel")]]
    await send_or_edit(update, texto, keyboard)


# ============================================================
# HISTÓRICO (COM PAGINAÇÃO)
# ============================================================

async def mostrar_historico(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    texto = "📜 *HISTÓRICO DE VENDAS*\n\nEscolha o filtro:"

    keyboard = [
        [InlineKeyboardButton("📅 Hoje", callback_data="rev_hist_hoje_0"),
         InlineKeyboardButton("📅 7 dias", callback_data="rev_hist_semana_0")],
        [InlineKeyboardButton("📅 30 dias", callback_data="rev_hist_mes_0"),
         InlineKeyboardButton("📅 Tudo", callback_data="rev_hist_tudo_0")],
        [InlineKeyboardButton("🎬 Netflix", callback_data="rev_hist_netflix_0"),
         InlineKeyboardButton("🎭 HBO", callback_data="rev_hist_hbo_0")],
        [InlineKeyboardButton("📦 Prime", callback_data="rev_hist_prime_0"),
         InlineKeyboardButton("📡 Claro", callback_data="rev_hist_claro_0")],
        [InlineKeyboardButton("🔙 Voltar", callback_data="rev_painel")],
    ]

    await send_or_edit(update, texto, keyboard)


async def processar_historico_filtro(update: Update, context: ContextTypes.DEFAULT_TYPE, filtro: str, pagina: int = 0):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    desde = None
    titulo = ""
    agora = datetime.now()

    if filtro == "hoje":
        desde = agora.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        titulo = "Hoje"
    elif filtro == "semana":
        desde = (agora - timedelta(days=7)).isoformat()
        titulo = "Últimos 7 dias"
    elif filtro == "mes":
        desde = (agora - timedelta(days=30)).isoformat()
        titulo = "Últimos 30 dias"
    elif filtro == "tudo":
        titulo = "Tudo"
    elif filtro == "netflix":
        titulo = "Netflix"
    elif filtro == "hbo":
        titulo = "HBO"
    elif filtro == "prime":
        titulo = "Prime Video"
    elif filtro == "claro":
        titulo = "Claro TV+"

    try:
        if filtro in ("netflix", "hbo", "prime", "claro"):
            todas = db.historico_revenda(revenda["id"], desde=desde, limite=200)
            prefixo = {
                "netflix": "netflix_",
                "hbo": "hbo_",
                "prime": "primevideo_",
                "claro": "clarotv_",
            }.get(filtro, "")
            compras = [c for c in todas if c["produto"].startswith(prefixo)]
        else:
            compras = db.historico_revenda(revenda["id"], desde=desde, limite=100)
    except Exception as e:
        return await send_simples(update, f"❌ Erro: {e}")

    if not compras:
        texto = f"📜 *HISTÓRICO — {titulo}*\n\n📭 Nenhuma venda encontrada."
        keyboard = [[InlineKeyboardButton("🔙 Voltar aos Filtros", callback_data="rev_historico")]]
        return await send_or_edit(update, texto, keyboard)

    total = len(compras)
    faturamento = sum(c["valor_pago"] for c in compras if c["status_pagamento"] == "paid")

    inicio = pagina * HIST_POR_PAGINA
    fim = inicio + HIST_POR_PAGINA
    compras_pagina = compras[inicio:fim]
    total_paginas = (total + HIST_POR_PAGINA - 1) // HIST_POR_PAGINA

    texto = (
        f"📜 *HISTÓRICO — {titulo}*\n"
        f"📊 *{total} vendas* | 💰 {formatar_moeda(faturamento)}\n"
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
            f"   {escape_md(get_nome_produto(c['produto']))} — {formatar_moeda(c['valor_pago'])}\n\n"
        )

        nome_curto = get_nome_produto(c['produto']).replace("Premium", "").replace("(4 telas)", "").strip()
        keyboard.append([
            InlineKeyboardButton(f"{emoji} {c['compra_uid']} | {nome_curto} | {data_str}", callback_data=f"rev_ver_{c['compra_uid']}")
        ])

    nav_buttons = []
    if pagina > 0:
        nav_buttons.append(InlineKeyboardButton("◀ Anterior", callback_data=f"rev_hist_{filtro}_{pagina-1}"))
    if pagina < total_paginas - 1:
        nav_buttons.append(InlineKeyboardButton("Próxima ▶", callback_data=f"rev_hist_{filtro}_{pagina+1}"))

    if nav_buttons:
        keyboard.append(nav_buttons)

    keyboard.append([InlineKeyboardButton("🔙 Voltar aos Filtros", callback_data="rev_historico")])

    await send_or_edit(update, texto, keyboard)


# ============================================================
# VENDA MANUAL (COM BLOQUEIO DE MENSALIDADE)
# ============================================================

async def venda_manual_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return ConversationHandler.END

    if update.callback_query:
        await update.callback_query.answer()

    # 🆕 BLOQUEIO: mensalidade vencida
    pode = mensalidade_manager.pode_vender(revenda["id"])
    if not pode.get("pode"):
        motivo = pode.get("motivo", "mensalidade_vencida")
        if motivo == "mensalidade_vencida":
            info = mensalidade_manager.get_info(revenda["id"])
            total = mensalidade_manager.calcular_total_a_pagar(revenda["id"])
            valor = total.get("total", 0) if total.get("ok") else 0
            await send_simples(
                update,
                f"🔴 *MENSALIDADE VENCIDA*\n\n"
                f"Você precisa regularizar antes de vender.\n\n"
                f"💵 Valor: *{formatar_moeda(valor)}*\n"
                f"📅 Venceu em: *{mensalidade_manager.texto_vencimento(info.get('vencimento'))}*\n\n"
                f"Use o botão abaixo pra pagar."
            )
            await send_or_edit(
                update,
                "O que deseja fazer?",
                keyboard=[
                    [InlineKeyboardButton(f"💰 Pagar ({formatar_moeda(valor)})", callback_data="rev_mens_pagar")],
                    [InlineKeyboardButton("🔙 Voltar", callback_data="rev_painel")],
                ]
            )
        else:
            await send_simples(update, f"❌ Bloqueado: {motivo}")
        return ConversationHandler.END

    context.user_data.clear()

    try:
        grupos = price_manager.listar_precos_por_servico(revenda["id"])
    except Exception as e:
        await send_simples(update, f"❌ Erro: {e}")
        return ConversationHandler.END

    texto = (
        f"🛒 *VENDA MANUAL*\n\n"
        f"Escolha o produto:\n\n"
        f"💡 A venda é ativada direto sem PIX.\n"
    )

    keyboard = []
    for servico, itens in grupos.items():
        for item in itens:
            keyboard.append([InlineKeyboardButton(
                f"{item['nome']} — {formatar_moeda(item['venda'])}",
                callback_data=f"rev_manual_pick_{item['produto']}"
            )])

    keyboard.append([InlineKeyboardButton("❌ Cancelar", callback_data="rev_painel")])

    await send_or_edit(update, texto, keyboard)
    return MANUAL_PRODUTO


async def venda_manual_pick(update: Update, context: ContextTypes.DEFAULT_TYPE, produto: str = None):
    if produto is None and update.callback_query:
        data = update.callback_query.data
        produto = data.replace("rev_manual_pick_", "")
        await update.callback_query.answer()

    revenda = get_revenda_from_update(update)
    if not revenda:
        return ConversationHandler.END

    # 🆕 Bloqueio também no pick
    pode = mensalidade_manager.pode_vender(revenda["id"])
    if not pode.get("pode"):
        await send_simples(update, "🔴 Mensalidade vencida. Regularize primeiro.")
        return ConversationHandler.END

    context.user_data["manual_produto"] = produto
    is_netflix = _is_netflix(produto)

    if is_netflix:
        await executar_venda_manual(update, context, produto, "")
        return ConversationHandler.END

    nome = get_nome_produto(produto)
    await send_or_edit(
        update,
        f"🔢 *Venda manual: {escape_md(nome)}*\n\n"
        f"Digite o *código da TV* que o cliente passou:\n\n"
        f"Ex: `A1B2C3`\n\n"
        f"Ou clique abaixo para voltar:",
        keyboard=[[InlineKeyboardButton("❌ Cancelar", callback_data="rev_painel")]]
    )
    return MANUAL_CODIGO


async def receber_codigo_manual(update: Update, context: ContextTypes.DEFAULT_TYPE):
    produto = context.user_data.get("manual_produto")
    if not produto:
        await send_simples(update, "❌ Sessão expirada.")
        return ConversationHandler.END

    codigo = update.message.text.strip().upper()

    if codigo.lower() in ("/cancelar", "cancelar"):
        await cancelar_conversa(update, context)
        return ConversationHandler.END

    if not codigo or len(codigo) != 6 or not codigo.isalnum():
        await send_simples(update, "❌ Código inválido. Digite 6 caracteres.")
        return MANUAL_CODIGO

    await executar_venda_manual(update, context, produto, codigo)
    context.user_data.pop("manual_produto", None)
    return ConversationHandler.END


async def executar_venda_manual(update: Update, context: ContextTypes.DEFAULT_TYPE, produto: str, codigo: str):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    # 🆕 Bloqueio final (redundância)
    pode = mensalidade_manager.pode_vender(revenda["id"])
    if not pode.get("pode"):
        await send_simples(update, "🔴 Mensalidade vencida. Regularize primeiro.")
        return

    await send_simples(update, f"🔄 Ativando `{produto}`...\nAguarde...")

    try:
        disp = activation_manager.verificar_disponibilidade(produto)
        if not disp.get("disponivel"):
            return await send_simples(update, f"❌ *Produto indisponível*\n\n{escape_md(disp.get('mensagem', 'Sem estoque'))}")

        preco = price_manager.get_preco_completo(revenda["id"], produto)

        compra_uid = db.criar_compra(
            revenda_id=revenda["id"],
            produto=produto,
            valor_pago=preco["venda"],
            custo=preco["custo"],
            usuario_id=None,
            codigo_cliente=codigo if codigo else None,
            payment_id="manual_telegram",
        )
        if not compra_uid:
            return await send_simples(update, "❌ Erro ao criar compra.")

        db.marcar_compra_paga(compra_uid, "manual_telegram")

        resultado = activation_manager.ativar(
            revenda_id=revenda["id"], usuario_id=None, produto=produto, codigo=codigo, compra_uid=compra_uid,
        )

        if not resultado or not resultado.get("success"):
            erro = resultado.get("error") if resultado else "erro_desconhecido"
            db.marcar_compra_falha(compra_uid, erro)
            return await send_simples(update, f"❌ *Falha na ativação*\n\n🆔 `{compra_uid}`\n⚠️ {escape_md(str(erro))}")

        dados = resultado.get("dados_engine", {})
        db.add_log(acao="venda_manual", detalhes=f"{produto} | {compra_uid} | {resultado.get('conta_usada', '?')}", revenda_id=revenda["id"])

        try:
            texto_dev = f"🛒 *VENDA MANUAL*\n\n🏪 Revenda: `{revenda['slug']}`\n📦 Produto: {escape_md(get_nome_produto(produto))}\n🆔 `{compra_uid}`\n👤 Conta: `{resultado.get('conta_usada', '?')}`\n🌍 {resultado.get('pais', '?')}"
            await context.bot.send_message(chat_id=DEV_ID, text=texto_dev, parse_mode="Markdown")
        except Exception:
            pass

        is_netflix = _is_netflix(produto)
        keyboard = [[InlineKeyboardButton("🔙 Painel", callback_data="rev_painel")]]

        if is_netflix:
            phone, tv, expires = dados.get("phone_link", "-"), dados.get("tv_link", "-"), dados.get("expires", "-")
            texto = (
                f"✅ *VENDA MANUAL ATIVADA!*\n\n"
                f"📦 {escape_md(get_nome_produto(produto))}\n"
                f"🆔 `{compra_uid}`\n"
                f"🌍 {resultado.get('pais', '?')}\n\n"
                f"📱 *Link celular:*\n`{phone}`\n\n"
                f"📺 *Link TV:*\n`{tv}`\n\n"
                f"⏰ Expira: {expires}\n\n"
                f"💰 Cobrado no acerto: *{formatar_moeda(preco['venda'])}*"
            )
        else:
            texto = (
                f"✅ *VENDA MANUAL ATIVADA!*\n\n"
                f"📦 {escape_md(get_nome_produto(produto))}\n"
                f"🔢 Código: `{codigo}`\n"
                f"🌍 {resultado.get('pais', '?')}\n\n"
                f"💰 Cobrado no acerto: *{formatar_moeda(preco['venda'])}*"
            )

        await send_or_edit(update, texto, keyboard)

    except Exception as e:
        await send_simples(update, f"❌ Erro: {str(e)[:100]}")


# ============================================================
# VERIFICAR PIX
# ============================================================

async def verificar_pix_revenda(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    compra = db.get_compra(uid)
    if not compra or compra["revenda_id"] != revenda["id"]:
        return await send_simples(update, f"❌ Venda `{uid}` não encontrada.")

    if compra["status_ativacao"] == "ativa":
        return await send_simples(update, f"✅ Essa venda já está *ativa*.\n\n🆔 `{uid}`")

    if not compra["payment_id"]:
        return await send_simples(update, "❌ Essa compra não tem ID de pagamento.")

    await send_simples(update, f"🔍 Verificando PIX de `{uid}`...\nAguarde...")

    try:
        from core import payment_manager
        check = payment_manager.verificar_pagamento(compra["revenda_id"], compra["payment_id"])
    except Exception as e:
        return await send_simples(update, f"❌ Erro ao consultar: {e}")

    if not check.get("success"):
        return await send_simples(update, f"❌ Erro ao consultar PIX: {check.get('error', '?')}")

    status = check.get("status")

    if status == "pending":
        texto = f"🟡 *PIX ainda não foi pago*\n\n🆔 `{uid}`\n\nPeça pro cliente pagar e tente de novo em 1 minuto."
        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"rev_ver_{uid}")]]
        return await send_or_edit(update, texto, keyboard)

    if status != "paid":
        texto = f"⚠️ *PIX com status:* `{status}`\n\n🆔 `{uid}`\n\nVerifique com o cliente."
        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"rev_ver_{uid}")]]
        return await send_or_edit(update, texto, keyboard)

    db.atualizar_compra(uid, status_ativacao="processando")
    db.marcar_compra_paga(uid, compra["payment_id"])

    try:
        resultado = activation_manager.ativar(revenda_id=compra["revenda_id"], usuario_id=compra["usuario_id"], produto=compra["produto"], codigo=compra["codigo_cliente"], compra_uid=uid)
    except Exception as e:
        db.atualizar_compra(uid, status_ativacao="pendente")
        return await send_simples(update, f"❌ Erro na ativação: {str(e)[:100]}")

    if resultado and resultado.get("success"):
        dados = resultado.get("dados_engine", {})
        is_netflix = _is_netflix(compra["produto"])

        try:
            texto_dev = f"✅ *PIX CONFIRMADO MANUALMENTE*\n\n🏪 Revenda: `{revenda['slug']}`\n📦 {escape_md(get_nome_produto(compra['produto']))}\n🆔 `{uid}`"
            await context.bot.send_message(chat_id=DEV_ID, text=texto_dev, parse_mode="Markdown")
        except Exception:
            pass

        if is_netflix:
            texto = f"✅ *PIX CONFIRMADO E ATIVADO!*\n\n🆔 `{uid}`\n📦 {escape_md(get_nome_produto(compra['produto']))}\n🌍 {resultado.get('pais', '?')}\n\n📱 `{dados.get('phone_link', '-')}`\n\n📺 `{dados.get('tv_link', '-')}`\n\n⏰ {dados.get('expires', '-')}"
        else:
            texto = f"✅ *PIX CONFIRMADO E ATIVADO!*\n\n🆔 `{uid}`\n📦 {escape_md(get_nome_produto(compra['produto']))}\n🔢 Código: `{compra.get('codigo_cliente', '-')}`\n🌍 {resultado.get('pais', '?')}"
    else:
        db.atualizar_compra(uid, status_ativacao="pendente")
        erro = resultado.get("motivo") or resultado.get("error") if resultado else "erro"
        texto = f"⚠️ *PIX pago, mas falhou na ativação*\n\n🆔 `{uid}`\n❌ {escape_md(str(erro))}\n\nTente reativar pelo botão '🔄 Reativar'."

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"rev_ver_{uid}")]]
    await send_or_edit(update, texto, keyboard)


# ============================================================
# LISTA DE VENDAS
# ============================================================

async def listar_vendas(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    try:
        compras = db.listar_compras_revenda(revenda["id"], limite=10)
    except Exception as e:
        return await send_simples(update, f"❌ Erro: {e}")

    if not compras:
        texto = "📭 Nenhuma venda ainda."
        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="rev_painel")]]
        return await send_or_edit(update, texto, keyboard)

    texto = f"🛒 *ÚLTIMAS {len(compras)} VENDAS*\n\n"
    keyboard = []

    for c in compras:
        emoji_status = {"ativa": "✅", "falha": "❌", "pendente": "⏳", "expirada": "⌛"}.get(c["status_ativacao"], "❓")
        produto = get_nome_produto(c["produto"])
        criado = c["criado_em"][11:16] if c["criado_em"] else "?"

        texto += f"{emoji_status} `{c['compra_uid']}` — {escape_md(produto)}\n   💰 {formatar_moeda(c['valor_pago'])} | ⏰ {criado}\n\n"

        keyboard.append([
            InlineKeyboardButton(f"📦 {c['compra_uid']} {emoji_status}", callback_data=f"rev_ver_{c['compra_uid']}")
        ])

    keyboard.append([InlineKeyboardButton("🔙 Voltar", callback_data="rev_painel")])
    await send_or_edit(update, texto, keyboard)


# ============================================================
# DETALHES DE UMA VENDA
# ============================================================

async def ver_venda(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    compra = db.get_compra(uid)
    if not compra or compra["revenda_id"] != revenda["id"]:
        return await send_simples(update, f"❌ Venda `{uid}` não encontrada.")

    produto_nome = get_nome_produto(compra["produto"])
    emoji_ativ = {"ativa": "✅", "falha": "❌", "pendente": "⏳", "expirada": "⌛"}.get(compra["status_ativacao"], "❓")
    emoji_pag = {"paid": "💚", "pending": "🟡", "failed": "🔴", "expired": "⌛"}.get(compra["status_pagamento"], "❓")

    texto = (
        f"📦 *VENDA `{compra['compra_uid']}`*\n\n"
        f"🎁 Produto: *{escape_md(produto_nome)}*\n"
        f"💰 Valor: *{formatar_moeda(compra['valor_pago'])}*\n"
        f"💵 Custo: *{formatar_moeda(compra['custo'])}*\n"
        f"📈 Margem: *{formatar_moeda(compra['margem'])}*\n\n"
        f"💳 Pagamento: {emoji_pag} *{compra['status_pagamento']}*\n"
        f"🎯 Ativação: {emoji_ativ} *{compra['status_ativacao']}*\n\n"
    )

    if compra.get("codigo_cliente") and not _is_netflix(compra["produto"]):
        texto += f"🔢 Código: `{compra['codigo_cliente']}`\n"

    if compra.get("email_conta") and compra["email_conta"] != "?":
        texto += f"📧 Email: `{escape_md(compra['email_conta'])}`\n"

    if compra.get("pais"):
        texto += f"🌍 País: {escape_md(compra['pais'])}\n"

    texto += f"\n🔄 Reativações: *{compra.get('reativacoes_count', 0)}*\n🎯 Tentativas: *{compra.get('tentativas', 0)}*\n"

    if compra.get("data_expiracao_re"):
        try:
            exp = datetime.fromisoformat(compra["data_expiracao_re"])
            restam = (exp - datetime.now()).days
            texto += f"⏰ Reativável por: *{restam} dias*\n"
        except Exception:
            pass

    botoes_linha1 = [InlineKeyboardButton("🔍 Consultar", callback_data=f"rev_consultar_{uid}")]
    if compra["status_ativacao"] == "ativa":
        botoes_linha1.append(InlineKeyboardButton("🔄 Reativar", callback_data=f"rev_reativar_{uid}"))

    keyboard = [botoes_linha1]

    if compra["status_pagamento"] == "pending" and compra["status_ativacao"] == "pendente":
        keyboard.append([InlineKeyboardButton("🔍 Verificar PIX", callback_data=f"rev_verificar_{uid}")])

    keyboard.append([InlineKeyboardButton("🗑️ Excluir venda", callback_data=f"rev_excluir_{uid}")])
    keyboard.append([InlineKeyboardButton("🔙 Voltar", callback_data="rev_vendas")])

    await send_or_edit(update, texto, keyboard)


# ============================================================
# EXCLUIR VENDA (COM CONFIRMAÇÃO)
# ============================================================

async def excluir_venda_confirmar(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str):
    """Mostra a tela de confirmação antes de apagar."""
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    compra = db.get_compra(uid)
    if not compra or compra["revenda_id"] != revenda["id"]:
        return await send_simples(update, f"❌ Venda `{uid}` não encontrada.")

    texto = (
        f"🗑️ *EXCLUIR VENDA `{uid}`*\n\n"
        f"📦 {escape_md(get_nome_produto(compra['produto']))}\n"
        f"💰 {formatar_moeda(compra['valor_pago'])}\n"
        f"🎯 Status: *{compra['status_ativacao']}*\n\n"
        f"⚠️ *Atenção:*\n"
        f"• O cliente perde acesso ao suporte automático\n"
        f"• A venda some do histórico\n"
        f"• O acerto *não* é alterado\n"
        f"• Essa ação *não pode ser desfeita*\n\n"
        f"Confirma a exclusão?"
    )

    keyboard = [
        [InlineKeyboardButton("✅ Sim, excluir", callback_data=f"rev_excluir_confirmar_{uid}")],
        [InlineKeyboardButton("❌ Cancelar", callback_data=f"rev_ver_{uid}")],
    ]
    await send_or_edit(update, texto, keyboard)


async def excluir_venda_executar(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str):
    """Executa a exclusão de fato."""
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    if update.callback_query:
        await update.callback_query.answer("🗑️ Excluindo...")

    ok = db.excluir_compra(uid, revenda["id"])

    if ok:
        texto = (
            f"✅ *VENDA EXCLUÍDA*\n\n"
            f"🆔 `{uid}`\n\n"
            f"A compra foi removida do banco.\n"
            f"O cliente não consegue mais usar o suporte automático."
        )
        keyboard = [[InlineKeyboardButton("🔙 Voltar às vendas", callback_data="rev_vendas")]]
    else:
        texto = f"❌ Não foi possível excluir `{uid}`."
        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"rev_ver_{uid}")]]

    await send_or_edit(update, texto, keyboard)


# ============================================================
# CONSULTAR STATUS DA CONTA
# ============================================================

async def consultar_conta(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    compra = db.get_compra(uid)
    if not compra or compra["revenda_id"] != revenda["id"]:
        return await send_simples(update, f"❌ Venda `{uid}` não encontrada.")

    await send_simples(update, f"🔍 Verificando conta `{uid}`...\nAguarde...")

    try:
        from core.verificador_contas import verificar_conta_da_compra
        check = verificar_conta_da_compra(uid)
    except Exception as e:
        return await send_simples(update, f"❌ Erro ao verificar: {e}")

    produto_nome = get_nome_produto(compra["produto"])
    is_nf = _is_netflix(compra["produto"])
    emoji_ativ = {"ativa": "✅", "falha": "❌", "pendente": "⏳"}.get(compra["status_ativacao"], "❓")

    texto = f"🔍 *CONSULTA — `{uid}`*\n\n"
    texto += f"🎁 Produto: *{escape_md(produto_nome)}*\n"
    texto += f"💰 Valor: *{formatar_moeda(compra['valor_pago'])}*\n"
    texto += f"🎯 Ativação: {emoji_ativ} *{compra['status_ativacao']}*\n\n"

    if not check.get("ok"):
        texto += f"⚠️ *Erro ao verificar:* {escape_md(check.get('motivo', '?'))}\n"
        keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"rev_ver_{uid}")]]
        return await send_or_edit(update, texto, keyboard)

    if check.get("ativa"):
        texto += "🟢 *CONTA ONLINE*\n\n"
        if check.get("email"): texto += f"📧 Email: `{escape_md(check.get('email'))}`\n"
        if check.get("pais"): texto += f"🌍 País: {escape_md(check.get('pais'))}\n"
        if check.get("plan"): texto += f"📺 Plano: {escape_md(check.get('plan'))}\n"
        if not is_nf and compra.get("codigo_cliente"): texto += f"🔢 Código: `{compra['codigo_cliente']}`\n"

        pode = db.pode_reativar(uid)
        texto += f"\n🔄 Reativações: *{compra.get('reativacoes_count', 0)}*\n"

        if pode["pode"]:
            texto += f"✅ Pode reativar (restam {pode.get('restantes', '?')})\n"
            if is_nf:
                keyboard = [
                    [InlineKeyboardButton("📤 Reenviar link", callback_data=f"rev_reat_modo_reenvio_{uid}")],
                    [InlineKeyboardButton("🆕 Ativar nova conta", callback_data=f"rev_reat_modo_nova_{uid}")],
                    [InlineKeyboardButton("🔙 Voltar", callback_data=f"rev_ver_{uid}")],
                ]
            else:
                keyboard = [
                    [InlineKeyboardButton("📤 Reenviar código", callback_data=f"rev_reat_modo_reenvio_{uid}")],
                    [InlineKeyboardButton("🆕 Ativar nova conta", callback_data=f"rev_reat_modo_nova_{uid}")],
                    [InlineKeyboardButton("🔙 Voltar", callback_data=f"rev_ver_{uid}")],
                ]
        else:
            texto += f"❌ {pode.get('motivo', '?')}\n"
            keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"rev_ver_{uid}")]]
    else:
        texto += "🔴 *CONTA CAIU*\n\n"
        texto += f"⚠️ Motivo: `{escape_md(check.get('motivo', '?'))}`\n"

        pode = db.pode_reativar(uid)
        texto += f"\n🔄 Reativações: *{compra.get('reativacoes_count', 0)}*\n"

        if pode["pode"]:
            texto += f"✅ Pode ativar nova conta (restam {pode.get('restantes', '?')})\n"
            keyboard = [
                [InlineKeyboardButton("🆕 Ativar nova conta", callback_data=f"rev_reat_modo_nova_{uid}")],
                [InlineKeyboardButton("🔙 Voltar", callback_data=f"rev_ver_{uid}")],
            ]
        else:
            texto += f"❌ {pode.get('motivo', '?')}\n"
            keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"rev_ver_{uid}")]]

    await send_or_edit(update, texto, keyboard)


# ============================================================
# REATIVAÇÃO — PASSO 1
# ============================================================

async def reativar_start(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    compra = db.get_compra(uid)
    if not compra or compra["revenda_id"] != revenda["id"]:
        return await send_simples(update, f"❌ Venda `{uid}` não encontrada.")

    pode = db.pode_reativar(uid)
    if not pode["pode"]:
        return await send_simples(update, f"❌ Não pode reativar: {pode['motivo']}")

    is_nf = _is_netflix(compra["produto"])
    texto = f"🔄 *REATIVAR VENDA `{uid}`*\n\n🎁 Produto: *{escape_md(get_nome_produto(compra['produto']))}*\n"

    if not is_nf:
        texto += f"🔢 Código atual: `{compra.get('codigo_cliente') or '-'}`\n"

    texto += f"Reativações usadas: *{compra.get('reativacoes_count', 0)}*\nRestantes: *{pode.get('restantes', '?')}*\n\n*Escolha o tipo:*"

    if is_nf:
        keyboard = [
            [InlineKeyboardButton("📤 Reenviar link (conta ainda OK)", callback_data=f"rev_reat_modo_reenvio_{uid}")],
            [InlineKeyboardButton("🆕 Nova conta (conta caiu)", callback_data=f"rev_reat_modo_nova_{uid}")],
            [InlineKeyboardButton("🔙 Voltar", callback_data=f"rev_ver_{uid}")],
        ]
    else:
        keyboard = [
            [InlineKeyboardButton("📤 Reenviar código (conta ainda OK)", callback_data=f"rev_reat_modo_reenvio_{uid}")],
            [InlineKeyboardButton("🆕 Nova conta (conta caiu)", callback_data=f"rev_reat_modo_nova_{uid}")],
            [InlineKeyboardButton("🔙 Voltar", callback_data=f"rev_ver_{uid}")],
        ]

    await send_or_edit(update, texto, keyboard)


# ============================================================
# REATIVAÇÃO — MODO REENVIO
# ============================================================

async def reativar_modo_reenvio(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    compra = db.get_compra(uid)
    if not compra:
        return await send_simples(update, "❌ Compra não encontrada.")

    is_nf = _is_netflix(compra["produto"])
    await send_simples(update, "🔄 Reenviando link..." if is_nf else "🔄 Reenviando código...")

    try:
        resultado = activation_manager.reativar(uid, modo="reenvio")
    except Exception as e:
        return await send_simples(update, f"❌ Erro: {e}")

    if resultado.get("success"):
        dados = resultado.get("dados_engine", {})
        db.atualizar_compra(uid, resultado_json=json.dumps(dados, ensure_ascii=False))

        if is_nf:
            texto = (
                f"✅ *LINK REENVIADO*\n\n"
                f"📱 *Link celular:*\n`{dados.get('phone_link', '-')}`\n\n"
                f"📺 *Link TV:*\n`{dados.get('tv_link', '-')}`\n\n"
                f"⏰ *Expira:* {dados.get('expires', '-')}\n"
            )
        else:
            texto = f"✅ *REATIVADO*\n\n🔢 Código: `{compra.get('codigo_cliente') or '-'}`\n\nO cliente pode usar o mesmo código novamente."
    else:
        texto = f"❌ Falha: {resultado.get('error', 'desconhecido')}"

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data=f"rev_ver_{uid}")]]
    await send_or_edit(update, texto, keyboard)


# ============================================================
# REATIVAÇÃO — MODO NOVA CONTA
# ============================================================

async def reativar_modo_nova(update: Update, context: ContextTypes.DEFAULT_TYPE, uid: str = None):
    if uid is None and update.callback_query:
        data = update.callback_query.data
        uid = data.replace("rev_reat_modo_nova_", "")
        await update.callback_query.answer()

    revenda = get_revenda_from_update(update)
    if not revenda:
        return ConversationHandler.END

    compra = db.get_compra(uid)
    if not compra:
        return ConversationHandler.END

    is_nf = _is_netflix(compra["produto"])
    context.user_data["reat_uid"] = uid

    if is_nf:
        await send_simples(update, f"🆕 *Nova conta — Venda `{uid}`*\n\nVou gerar um *novo link* com uma conta nova.\n\nAguarde...")
        try:
            resultado = activation_manager.reativar(uid, modo="nova_conta", novo_codigo="")
        except Exception as e:
            await send_simples(update, f"❌ Erro: {e}")
            context.user_data.pop("reat_uid", None)
            return ConversationHandler.END

        if resultado.get("success"):
            dados = resultado.get("dados_engine", {})
            db.atualizar_compra(uid, resultado_json=json.dumps(dados, ensure_ascii=False))
            texto = (
                f"✅ *NOVA CONTA ATIVADA*\n\n"
                f"📱 *Link celular:*\n`{dados.get('phone_link', '-')}`\n\n"
                f"📺 *Link TV:*\n`{dados.get('tv_link', '-')}`\n\n"
                f"⏰ *Expira:* {dados.get('expires', '-')}\n"
            )
        else:
            texto = f"❌ Falha: {resultado.get('error', 'desconhecido')}"

        await send_simples(update, texto)
        context.user_data.pop("reat_uid", None)
        return ConversationHandler.END

    else:
        await send_or_edit(
            update,
            f"🆕 *Nova conta — Venda `{uid}`*\n\nDigite o *novo código* que o cliente vai usar.\n\nEx: `123456`\n\nOu clique abaixo para voltar:",
            keyboard=[[InlineKeyboardButton("❌ Cancelar", callback_data="rev_painel")]]
        )
        return REAT_CAMPO_CODIGO


async def receber_codigo_novo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = context.user_data.get("reat_uid")
    if not uid:
        await send_simples(update, "❌ Sessão expirada.")
        return ConversationHandler.END

    codigo = update.message.text.strip().upper()
    if not codigo or len(codigo) < 4:
        await send_simples(update, "❌ Código inválido. Tente novamente.")
        return REAT_CAMPO_CODIGO

    await send_simples(update, f"🔄 Ativando nova conta com código `{codigo}`...")

    try:
        resultado = activation_manager.reativar(uid, modo="nova_conta", novo_codigo=codigo)
    except Exception as e:
        await send_simples(update, f"❌ Erro: {e}")
        context.user_data.pop("reat_uid", None)
        return ConversationHandler.END

    if resultado.get("success"):
        dados = resultado.get("dados_engine", {})
        db.atualizar_compra(uid, resultado_json=json.dumps(dados, ensure_ascii=False))
        texto = f"✅ *NOVA CONTA ATIVADA*\n\n🔢 Código: `{codigo}`\n"
    else:
        texto = f"❌ Falha: {resultado.get('error', 'desconhecido')}"

    await send_simples(update, texto)
    context.user_data.pop("reat_uid", None)
    return ConversationHandler.END


# ============================================================
# PREÇOS
# ============================================================

async def ver_precos(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    try:
        grupos = price_manager.listar_precos_por_servico(revenda["id"])
    except Exception as e:
        return await send_simples(update, f"❌ Erro: {e}")

    texto = "💰 *MEUS PREÇOS*\n\n"

    for servico, itens in grupos.items():
        texto += f"*📦 {servico.upper()}*\n"
        for item in itens:
            origem = "✏️" if item["origem"] == "custom" else "📋"
            texto += f"  {origem} `{item['produto']}`\n     {escape_md(item['nome'])}\n     💰 *{formatar_moeda(item['venda'])}*\n"
        texto += "\n"

    texto += "✏️ = editado | 📋 = padrão"

    keyboard = [
        [InlineKeyboardButton("✏️ Editar preço", callback_data="rev_preco_edit")],
        [InlineKeyboardButton("📊 Ajuste em massa", callback_data="rev_preco_ajuste")],
        [InlineKeyboardButton("🔙 Voltar", callback_data="rev_painel")],
    ]

    await send_or_edit(update, texto, keyboard)


async def preco_edit_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return ConversationHandler.END

    if update.callback_query:
        await update.callback_query.answer()

    texto = "✏️ *EDITAR PREÇO*\n\nEscolha o produto:\n\n"
    keyboard = []
    for produto_id, info in PRODUTOS.items():
        keyboard.append([InlineKeyboardButton(info["nome"], callback_data=f"rev_preco_pick_{produto_id}")])
    keyboard.append([InlineKeyboardButton("❌ Cancelar", callback_data="rev_precos")])

    await send_or_edit(update, texto, keyboard)
    return PRECO_PRODUTO


async def preco_pick(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    data = query.data
    if data == "rev_precos":
        await query.edit_message_text("❌ Cancelado.")
        return ConversationHandler.END

    produto_id = data.replace("rev_preco_pick_", "")
    context.user_data["preco_produto"] = produto_id

    revenda = get_revenda_from_update(update)
    if not revenda:
        return ConversationHandler.END

    p = price_manager.get_preco_completo(revenda["id"], produto_id)
    await query.edit_message_text(
        f"✏️ *Editar preço:* {escape_md(p['nome'])}\n\n💰 Atual: *{formatar_moeda(p['venda'])}*\n💵 Custo base: *{formatar_moeda(p['custo'])}*\n\nDigite o *novo valor de venda*:\nEx: `7.50`\n\n/cancelar pra sair.",
        parse_mode="Markdown"
    )
    return PRECO_VALOR


async def preco_receber_valor(update: Update, context: ContextTypes.DEFAULT_TYPE):
    produto_id = context.user_data.get("preco_produto")
    if not produto_id:
        await send_simples(update, "❌ Sessão expirada.")
        return ConversationHandler.END

    texto = update.message.text.strip().replace(",", ".")
    if texto.lower() in ("/cancelar", "cancelar"):
        await cancelar_conversa(update, context)
        return ConversationHandler.END

    try:
        valor = float(texto)
        if valor <= 0: raise ValueError
    except ValueError:
        await send_simples(update, "❌ Valor inválido. Ex: `7.50`")
        return PRECO_VALOR

    revenda = get_revenda_from_update(update)
    if not revenda:
        return ConversationHandler.END

    custo = price_manager.get_preco_custo(revenda["id"], produto_id)
    if valor < custo:
        await send_simples(update, f"❌ Venda não pode ser menor que o custo (*{formatar_moeda(custo)}*).\nDigite novamente:")
        return PRECO_VALOR

    ok = price_manager.set_preco_venda(revenda["id"], produto_id, valor)
    if ok:
        await send_simples(update, f"✅ *Preço atualizado!*\n\n📦 {escape_md(get_nome_produto(produto_id))}\n💰 Novo valor: *{formatar_moeda(valor)}*")
    else:
        await send_simples(update, "❌ Erro ao salvar.")

    context.user_data.pop("preco_produto", None)
    return ConversationHandler.END


async def preco_ajuste_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return ConversationHandler.END

    if update.callback_query:
        await update.callback_query.answer()

    servicos = ["hbo", "netflix", "crunchyroll", "primevideo", "clarotv"]
    texto = "📊 *AJUSTE EM MASSA*\n\nEscolha o serviço:"
    keyboard = []
    for s in servicos:
        keyboard.append([InlineKeyboardButton(f"📦 {s.upper()}", callback_data=f"rev_ajuste_pick_{s}")])
    keyboard.append([InlineKeyboardButton("❌ Cancelar", callback_data="rev_precos")])

    await send_or_edit(update, texto, keyboard)
    return PRECO_PRODUTO


async def preco_ajuste_pick(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    data = query.data
    if data == "rev_precos":
        await query.edit_message_text("❌ Cancelado.")
        return ConversationHandler.END

    servico = data.replace("rev_ajuste_pick_", "")
    context.user_data["ajuste_servico"] = servico

    await query.edit_message_text(
        f"📊 *Ajuste: {servico.upper()}*\n\nDigite o percentual:\n• `+10` → aumenta 10%\n• `-5` → diminui 5%\n\n/cancelar pra sair.",
        parse_mode="Markdown"
    )
    return PRECO_VALOR


async def preco_ajuste_aplicar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    servico = context.user_data.get("ajuste_servico")
    if not servico:
        await send_simples(update, "❌ Sessão expirada.")
        return ConversationHandler.END

    texto = update.message.text.strip()
    if texto.lower() in ("/cancelar", "cancelar"):
        await cancelar_conversa(update, context)
        return ConversationHandler.END

    try:
        percentual = float(texto.replace("+", "").replace(",", "."))
    except ValueError:
        await send_simples(update, "❌ Valor inválido. Ex: `+10` ou `-5`")
        return PRECO_VALOR

    revenda = get_revenda_from_update(update)
    if not revenda:
        return ConversationHandler.END

    n = price_manager.ajustar_precos_por_servico(revenda["id"], servico, percentual)
    if n > 0:
        await send_simples(update, f"✅ *Ajuste aplicado!*\n\n📦 Serviço: *{servico.upper()}*\n📊 Percentual: *{percentual:+.1f}%*\n🔢 Produtos afetados: *{n}*")
    else:
        await send_simples(update, "❌ Nenhum produto ajustado.")

    context.user_data.pop("ajuste_servico", None)
    return ConversationHandler.END


# ============================================================
# MEUS LINKS
# ============================================================

async def mostrar_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    slug = revenda["slug"]
    suporte = revenda.get("link_suporte") or "-"
    grupo = revenda.get("link_grupo") or "-"

    texto = (
        f"🔗 *MEUS LINKS*\n\n"
        f"🌐 *Site:*\n`http://plus-11.bedhosting.com.br:12237/{slug}`\n\n"
        f"🆘 *Suporte:*\n`{suporte}`\n\n"
        f"👥 *Grupo:*\n`{grupo}`\n\n"
        f"💡 *Dicas:*\n• Compartilhe o site em grupos e redes sociais\n• O suporte é pro cliente falar com você\n• O grupo é pra comunidade de clientes\n• Cada cliente cria login próprio no site\n• Pagamento PIX vai direto pra sua MisticPay"
    )

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="rev_painel")]]
    await send_or_edit(update, texto, keyboard)


# ============================================================
# CONFIGURAÇÕES
# ============================================================

async def configuracoes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    mistic_ci = revenda.get("mistic_ci") or "-"
    if mistic_ci and len(mistic_ci) > 8:
        mistic_ci = mistic_ci[:8] + "..."

    suporte = revenda.get("link_suporte") or "-"
    grupo = revenda.get("link_grupo") or "-"

    info_mens = mensalidade_manager.get_info(revenda["id"])

    texto = (
        f"⚙️ *CONFIGURAÇÕES*\n\n"
        f"🔗 Slug: `{revenda['slug']}`\n"
        f"👤 Nome: `{escape_md(revenda['nome'])}`\n"
        f"🆔 ID: `{revenda['id']}`\n\n"
        f"💳 *MisticPay:*\n   CI: `{mistic_ci}`\n\n"
        f"🆘 *Link suporte:*\n   `{suporte}`\n\n"
        f"👥 *Link grupo:*\n   `{grupo}`\n\n"
        f"⏱ *Reativação:*\n   Janela: *{revenda['janela_reativacao']} dias*\n   Máx: *{revenda['max_reativacoes']}x*\n\n"
    )

    if info_mens.get("ok"):
        texto += (
            f"💳 *Mensalidade:*\n"
            f"   Valor: *{formatar_moeda(info_mens.get('valor', 0))}*\n"
            f"   Vencimento: *{mensalidade_manager.texto_vencimento(info_mens.get('vencimento'))}*\n\n"
        )

    texto += f"ℹ️ Para alterar configurações, contate o suporte."

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="rev_painel")]]
    await send_or_edit(update, texto, keyboard)


# ============================================================
# SUPORTE
# ============================================================

async def suporte_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return ConversationHandler.END

    if update.callback_query:
        await update.callback_query.answer()

    context.user_data["suporte_modo"] = True

    await send_or_edit(
        update,
        "💬 *SUPORTE*\n\nDigite sua mensagem que será enviada ao DEV.\n\nOu clique abaixo para voltar:",
        keyboard=[[InlineKeyboardButton("❌ Cancelar", callback_data="rev_painel")]]
    )
    return ConversationHandler.END


async def suporte_enviar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("suporte_modo"):
        return

    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    mensagem = update.message.text.strip()
    context.user_data.pop("suporte_modo", None)

    try:
        texto = f"💬 *SUPORTE*\n\n🏪 Revenda: `{revenda['slug']}` (ID {revenda['id']})\n👤 Nome: {escape_md(revenda['nome'])}\n📱 Telegram: `{update.effective_user.id}`\n\n*Mensagem:*\n{escape_md(mensagem)}"
        await context.bot.send_message(chat_id=DEV_ID, text=texto, parse_mode="Markdown")
        db.add_log(acao="suporte", detalhes=mensagem[:200], revenda_id=revenda["id"])
        await send_simples(update, "✅ Mensagem enviada ao suporte!")
    except Exception as e:
        await send_simples(update, f"❌ Erro: {e}")


# ============================================================
# CALLBACK ROUTER
# ============================================================

async def rev_callback_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    revenda = get_revenda_from_update(update)

    if not revenda:
        await query.answer("❌ Você não é uma revenda.", show_alert=True)
        return

    data = query.data

    # ═══ 🆕 MENSALIDADE ═══
    if data == "rev_mens_ver":
        await query.answer()
        return await mens_ver(update, context)

    if data == "rev_mens_pagar":
        await query.answer()
        return await mens_pagar(update, context)

    if data == "rev_mens_confirmar":
        await query.answer()
        return await mens_confirmar_pagamento(update, context)

    if data == "rev_mens_hist":
        await query.answer()
        return await mens_historico(update, context)

    # ═══ HISTÓRICO — PAGINAÇÃO ═══
    if data.startswith("rev_hist_"):
        await query.answer()
        partes = data.split("_")
        if len(partes) >= 4:
            pagina = int(partes[-1])
            filtro = "_".join(partes[2:-1])
            return await processar_historico_filtro(update, context, filtro, pagina)

    # ═══ VERIFICAR PIX ═══
    if data.startswith("rev_verificar_"):
        await query.answer()
        uid = data.replace("rev_verificar_", "")
        return await verificar_pix_revenda(update, context, uid)

    # ═══ EXCLUIR VENDA ═══
    if data.startswith("rev_excluir_confirmar_"):
        await query.answer()
        uid = data.replace("rev_excluir_confirmar_", "")
        return await excluir_venda_executar(update, context, uid)

    if data.startswith("rev_excluir_"):
        await query.answer()
        uid = data.replace("rev_excluir_", "")
        return await excluir_venda_confirmar(update, context, uid)

    await query.answer()

    # ═══ NAVEGAÇÃO ═══
    if data == "rev_painel":
        return await painel_revenda(update, context, revenda)
    if data == "rev_buscar_btn":
        return await buscar_start(update, context)
    if data == "rev_acerto":
        return await meu_acerto(update, context)
    if data == "rev_acerto_hist":
        return await meu_acerto_historico(update, context)
    if data == "rev_stats":
        return await mostrar_estatisticas(update, context)
    if data == "rev_historico":
        return await mostrar_historico(update, context)
    if data == "rev_vendas":
        return await listar_vendas(update, context)
    if data == "rev_precos":
        return await ver_precos(update, context)
    if data == "rev_preco_edit":
        return await preco_edit_start(update, context)
    if data == "rev_preco_ajuste":
        return await preco_ajuste_start(update, context)
    if data == "rev_link":
        return await mostrar_link(update, context)
    if data == "rev_config":
        return await configuracoes(update, context)
    if data == "rev_suporte":
        return await suporte_start(update, context)
    if data.startswith("rev_ver_"):
        return await ver_venda(update, context, data.replace("rev_ver_", ""))
    if data.startswith("rev_consultar_"):
        return await consultar_conta(update, context, data.replace("rev_consultar_", ""))
    if data.startswith("rev_reativar_"):
        return await reativar_start(update, context, data.replace("rev_reativar_", ""))
    if data.startswith("rev_reat_modo_reenvio_"):
        return await reativar_modo_reenvio(update, context, data.replace("rev_reat_modo_reenvio_", ""))
    if data.startswith("rev_reat_modo_nova_"):
        return await reativar_modo_nova(update, context, data.replace("rev_reat_modo_nova_", ""))


# ============================================================
# COMANDOS DIRETOS
# ============================================================

async def cmd_painel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await painel_revenda(update, context)

async def cmd_vendas(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await listar_vendas(update, context)

async def cmd_venda(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args
    if not args:
        return await send_simples(update, "Uso: `/venda <compra_uid>`")
    await ver_venda(update, context, args[0])

async def cmd_consultar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args
    if not args:
        return await send_simples(update, "Uso: `/consultar <compra_uid>`")
    await consultar_conta(update, context, args[0])

async def cmd_reativar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args
    if not args:
        return await send_simples(update, "Uso: `/reativar <compra_uid>`")
    await reativar_start(update, context, args[0])

async def cmd_precos(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await ver_precos(update, context)

async def cmd_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await mostrar_link(update, context)

async def cmd_suporte(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await suporte_start(update, context)

async def cmd_meu_acerto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await meu_acerto(update, context)

async def cmd_acerto_hist(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await meu_acerto_historico(update, context)

async def cmd_estatisticas(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await mostrar_estatisticas(update, context)

async def cmd_historico(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await mostrar_historico(update, context)

async def cmd_venda_manual(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return await send_simples(update, "❌ Você não é uma revenda.")
    await venda_manual_start(update, context)

async def cmd_mensalidade(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await mens_ver(update, context)

async def cancelar_conversa(update: Update, context: ContextTypes.DEFAULT_TYPE):
    for k in list(context.user_data.keys()):
        context.user_data.pop(k, None)

    revenda = get_revenda_from_update(update)
    if revenda:
        await send_simples(update, "❌ Operação cancelada. Voltando ao painel...")
        return await painel_revenda(update, context, revenda)

    await send_simples(update, "❌ Operação cancelada.")
    return ConversationHandler.END


# ============================================================
# EXPORTS
# ============================================================

__all__ = [
    "painel_revenda", "listar_vendas", "ver_venda", "consultar_conta",
    "reativar_start", "reativar_modo_reenvio", "reativar_modo_nova", "receber_codigo_novo",
    "ver_precos", "preco_edit_start", "preco_pick", "preco_receber_valor",
    "preco_ajuste_start", "preco_ajuste_pick", "preco_ajuste_aplicar",
    "mostrar_link", "configuracoes", "suporte_start", "suporte_enviar",
    "rev_callback_router", "cmd_painel", "cmd_vendas", "cmd_venda",
    "cmd_consultar", "cmd_reativar", "cmd_precos", "cmd_link", "cmd_suporte",
    "cmd_meu_acerto", "cmd_acerto_hist", "cancelar_conversa",
    "meu_acerto", "meu_acerto_historico", "mostrar_estatisticas", "mostrar_historico",
    "processar_historico_filtro", "venda_manual_start", "venda_manual_pick",
    "receber_codigo_manual", "executar_venda_manual", "verificar_pix_revenda",
    "cmd_estatisticas", "cmd_historico", "cmd_venda_manual", "buscar_start",
    "receber_busca", "excluir_venda_confirmar", "excluir_venda_executar",
    "cmd_mensalidade", "mens_ver", "mens_pagar", "mens_confirmar_pagamento", "mens_historico",
    "REAT_CAMPO_CODIGO", "REAT_ESCOLHA", "REAT_CODIGO_NOVO",
    "PRECO_PRODUTO", "PRECO_VALOR", "MANUAL_PRODUTO", "MANUAL_CODIGO",
    "MENS_VALOR_CUSTOM",
]