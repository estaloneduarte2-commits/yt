# handlers/revenda_handlers.py (trechos atualizados para PagBank)
# ============================================================
# Aplique estas alterações nos blocos mens_pagar, mostrar_link
# e configuracoes do seu handlers/revenda_handlers.py
# ============================================================

# 1) Em mens_pagar(), substitua o mapa_erros por:
    if not resultado.get("ok"):
        erro = resultado.get("erro", "desconhecido")
        mapa_erros = {
            "sem_credenciais_bot": "⚙️ Configuração do bot incompleta. Fale com o suporte.",
            "valor_invalido": "❌ Valor inválido.",
            "pagbank_offline": "📡 PagBank offline. Tente mais tarde.",
            "pagbank_timeout": "⏱ PagBank demorou pra responder. Tente de novo.",
            "pagbank_token_invalido": "🔑 Token PagBank inválido. Contate o suporte.",
            "pagbank_erro": "❌ Erro na API PagBank. Tente novamente.",
            "mistic_offline": "📡 MisticPay offline. Tente mais tarde.",
            "mistic_timeout": "⏱ MisticPay demorou pra responder. Tente de novo.",
        }
        msg = mapa_erros.get(erro, f"❌ Erro: {erro}")
        return await send_simples(update, msg)


# 2) Em mostrar_link(), atualize a última linha da dica:
        "• Pagamento PIX vai direto para a conta configurada (PagBank / Gateway)"


# 3) Em configuracoes(), exiba também o gateway PagBank:
async def configuracoes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    revenda = get_revenda_from_update(update)
    if not revenda:
        return

    gateway = (revenda.get("gateway_pagamento") or "pagbank").upper()
    pb_token = revenda.get("pagbank_token") or ""
    pb_mask = (pb_token[:8] + "...") if len(pb_token) > 8 else ("-" if not pb_token else "***")
    pb_env = revenda.get("pagbank_env") or "production"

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
        f"💳 *Gateway ativo:* `{gateway}`\n"
        f"🏦 *PagBank:*\n   Token: `{pb_mask}` (`{pb_env}`)\n"
        f"   MisticPay CI: `{mistic_ci}`\n\n"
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

    texto += "ℹ️ Para alterar configurações, contate o suporte."

    keyboard = [[InlineKeyboardButton("🔙 Voltar", callback_data="rev_painel")]]
    await send_or_edit(update, texto, keyboard)
