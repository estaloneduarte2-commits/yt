# core/mensalidade_manager.py
# ============================================================
# Gerenciador de MENSALIDADE das revendas
# ============================================================
# Regras:
#   - Cada revenda tem uma mensalidade (valor definido pelo DEV)
#   - Revenda paga: mensalidade + custo das ativações do período
#   - Ciclo: 30 dias corridos
#   - Vencida → bloqueia vendas (bot + API)
#   - PIX gerado com credenciais do BOT (MISTIC_CI_FALLBACK)
#
# ⚠️ IMPORT DENTRO DAS FUNÇÕES (evita circular com database.py)
# ============================================================

import time
import json
import requests
from typing import Optional, Dict, List
from datetime import datetime, timedelta

from config import (
    MISTIC_BASE_URL,
    MISTIC_CI_FALLBACK,
    MISTIC_CS_FALLBACK,
)


# ============================================================
# CONSTANTES
# ============================================================

MENSALIDADE_PADRAO = 20.00
DIAS_CICLO = 30
DIAS_AVISO_ANTES = 3

STATUS_AGUARDANDO = "aguardando_ativacao"
STATUS_EM_DIA = "em_dia"
STATUS_VENCIDA = "vencida"


# ============================================================
# HELPERS INTERNOS
# ============================================================

def _agora() -> datetime:
    return datetime.now()


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _parse_data(data_str: Optional[str]) -> Optional[datetime]:
    if not data_str:
        return None
    try:
        return datetime.fromisoformat(data_str)
    except Exception:
        return None


def _dias_restantes(vencimento: Optional[str]) -> Optional[int]:
    dt = _parse_data(vencimento)
    if not dt:
        return None
    delta = (dt - _agora()).days
    return delta


def _headers_bot() -> Optional[Dict]:
    """Credenciais do BOT (não da revenda)."""
    if not MISTIC_CI_FALLBACK or not MISTIC_CS_FALLBACK:
        return None
    return {
        "ci": MISTIC_CI_FALLBACK,
        "cs": MISTIC_CS_FALLBACK,
        "Content-Type": "application/json",
        "User-Agent": "RevendaBot-Mensalidade/1.0",
    }


# ============================================================
# INFO DA MENSALIDADE
# ============================================================

def get_info(revenda_id: int) -> Dict:
    """
    Retorna tudo que precisa saber sobre a mensalidade da revenda.
    """
    from core import database as db

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return {"ok": False, "motivo": "revenda_nao_encontrada"}

    valor = float(revenda.get("mensalidade_valor") or MENSALIDADE_PADRAO)
    status = revenda.get("mensalidade_status") or STATUS_AGUARDANDO
    vencimento = revenda.get("mensalidade_vencimento")
    ativada_em = revenda.get("mensalidade_ativada_em")

    dias_rest = _dias_restantes(vencimento)
    vencida = False
    proxima_vencimento = None

    if status == STATUS_EM_DIA and dias_rest is not None:
        if dias_rest < 0:
            vencida = True
        proxima_vencimento = vencimento

    return {
        "ok": True,
        "revenda_id": revenda_id,
        "slug": revenda.get("slug"),
        "nome": revenda.get("nome"),
        "valor": valor,
        "status": status,
        "vencimento": vencimento,
        "ativada_em": ativada_em,
        "dias_restantes": dias_rest,
        "vencida": vencida,
        "precisa_aviso_3d": (
            status == STATUS_EM_DIA
            and dias_rest is not None
            and 0 <= dias_rest <= DIAS_AVISO_ANTES
        ),
        "precisa_aviso_hoje": (
            status == STATUS_EM_DIA
            and dias_rest is not None
            and dias_rest == 0
        ),
        "pode_vender": status == STATUS_EM_DIA and not vencida,
    }


# ============================================================
# AÇÕES DO DEV
# ============================================================

def iniciar(revenda_id: int) -> Dict:
    """
    DEV clica 'Iniciar' — começa a contar os 30 dias.
    Revendas antigas começam em 'aguardando_ativacao'.
    """
    from core import database as db

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return {"ok": False, "erro": "revenda_nao_encontrada"}

    if revenda.get("mensalidade_status") != STATUS_AGUARDANDO:
        return {"ok": False, "erro": "ja_iniciada"}

    agora = _agora()
    vencimento = agora + timedelta(days=DIAS_CICLO)

    ok = db.atualizar_revenda(
        revenda_id,
        mensalidade_status=STATUS_EM_DIA,
        mensalidade_vencimento=_iso(vencimento),
        mensalidade_ativada_em=_iso(agora),
    )

    if ok:
        db.add_log(
            acao="mensalidade_iniciada",
            detalhes=f"Vencimento: {vencimento.strftime('%d/%m/%Y')}",
            revenda_id=revenda_id,
        )

    return {
        "ok": ok,
        "vencimento": _iso(vencimento),
    }


def set_valor(revenda_id: int, valor: float) -> Dict:
    """DEV edita o valor da mensalidade."""
    from core import database as db

    if valor < 0:
        return {"ok": False, "erro": "valor_invalido"}

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return {"ok": False, "erro": "revenda_nao_encontrada"}

    ok = db.atualizar_revenda(revenda_id, mensalidade_valor=round(float(valor), 2))

    if ok:
        db.add_log(
            acao="mensalidade_valor_alterado",
            detalhes=f"Novo valor: R$ {valor:.2f}",
            revenda_id=revenda_id,
        )

    return {"ok": ok, "valor": round(float(valor), 2)}


def renovar(revenda_id: int, dias: int = DIAS_CICLO) -> Dict:
    """
    Renova após pagamento confirmado.
    Conta +30 dias a partir de:
      - Hoje (se venceu)
      - Vencimento atual (se ainda em dia)
    """
    from core import database as db

    info = get_info(revenda_id)
    if not info.get("ok"):
        return {"ok": False, "erro": "revenda_nao_encontrada"}

    agora = _agora()
    venc_atual = _parse_data(info.get("vencimento"))

    if venc_atual and venc_atual > agora:
        base = venc_atual
    else:
        base = agora

    novo_venc = base + timedelta(days=dias)

    ok = db.atualizar_revenda(
        revenda_id,
        mensalidade_status=STATUS_EM_DIA,
        mensalidade_vencimento=_iso(novo_venc),
    )

    if ok:
        db.add_log(
            acao="mensalidade_renovada",
            detalhes=f"Novo vencimento: {novo_venc.strftime('%d/%m/%Y')}",
            revenda_id=revenda_id,
        )

    return {"ok": ok, "vencimento": _iso(novo_venc)}


def marcar_vencida(revenda_id: int) -> bool:
    """Job automático chama isso quando passa do vencimento."""
    from core import database as db

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return False

    if revenda.get("mensalidade_status") != STATUS_EM_DIA:
        return False

    info = get_info(revenda_id)
    if not info.get("vencida"):
        return False

    ok = db.atualizar_revenda(revenda_id, mensalidade_status=STATUS_VENCIDA)

    if ok:
        db.add_log(
            acao="mensalidade_vencida",
            detalhes=f"Venceu em {info.get('vencimento')}",
            revenda_id=revenda_id,
        )

    return ok


# ============================================================
# PIX DA MENSALIDADE
# ============================================================

def criar_pix(revenda_id: int, valor: float, descricao: str = None) -> Dict:
    """
    Cria PIX usando as credenciais do BOT.
    Retorna dict com pix_code e transaction_id.
    """
    from core import database as db

    headers = _headers_bot()
    if not headers:
        return {"ok": False, "erro": "sem_credenciais_bot"}

    if valor <= 0:
        return {"ok": False, "erro": "valor_invalido"}

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return {"ok": False, "erro": "revenda_nao_encontrada"}

    tx_id = f"mens_{revenda_id}_{int(time.time() * 1000)}"
    descricao = descricao or f"Mensalidade - {revenda.get('nome', 'Revenda')}"

    payload = {
        "amount": round(float(valor), 2),
        "payerName": "Revenda",
        "payerDocument": "11111111111",
        "transactionId": tx_id,
        "description": descricao[:140],
    }

    try:
        r = requests.post(
            f"{MISTIC_BASE_URL}/transactions/create",
            json=payload,
            headers=headers,
            timeout=30,
        )

        if r.status_code not in (200, 201):
            return {
                "ok": False,
                "erro": "mistic_erro",
                "http_status": r.status_code,
                "detalhe": r.text[:200],
            }

        data = r.json()
        tx = data.get("data") or {}

        pix_code = (
            tx.get("copyPaste")
            or tx.get("pixCode")
            or tx.get("qrcode")
            or tx.get("qrCode")
        )

        if not pix_code:
            return {"ok": False, "erro": "sem_pix_code", "raw": data}

        # Registra cobrança no banco
        cobranca_id = db.mens_criar_cobranca(
            revenda_id=revenda_id,
            valor=round(float(valor), 2),
            transaction_id=tx_id,
            pix_code=pix_code,
        )

        return {
            "ok": True,
            "transaction_id": tx_id,
            "pix_code": pix_code,
            "valor": round(float(valor), 2),
            "cobranca_id": cobranca_id,
        }

    except requests.exceptions.Timeout:
        return {"ok": False, "erro": "mistic_timeout"}
    except requests.exceptions.ConnectionError:
        return {"ok": False, "erro": "mistic_offline"}
    except Exception as e:
        return {"ok": False, "erro": "excecao", "detalhe": str(e)[:200]}


def verificar_pix(transaction_id: str) -> Dict:
    """Verifica status do PIX na Mistic."""
    headers = _headers_bot()
    if not headers:
        return {"ok": False, "erro": "sem_credenciais_bot"}

    if not transaction_id:
        return {"ok": False, "erro": "tx_id_invalido"}

    payload = {"transactionId": str(transaction_id)}

    try:
        r = requests.post(
            f"{MISTIC_BASE_URL}/transactions/check",
            json=payload,
            headers=headers,
            timeout=30,
        )

        if r.status_code not in (200, 201):
            return {"ok": False, "erro": "mistic_erro", "http_status": r.status_code}

        data = r.json()
        tx = data.get("transaction") or {}
        estado = str(tx.get("transactionState", "")).upper()

        if estado == "COMPLETO":
            return {"ok": True, "status": "paid"}
        elif estado == "PENDENTE":
            return {"ok": True, "status": "pending"}
        elif estado in ("CANCELADO", "CANCELED"):
            return {"ok": True, "status": "canceled"}
        elif estado in ("FALHA", "FALHOU", "FAILED", "EXPIRADO", "EXPIRED"):
            return {"ok": True, "status": "failed"}
        else:
            return {"ok": True, "status": "unknown", "estado": estado}

    except requests.exceptions.Timeout:
        return {"ok": False, "erro": "mistic_timeout"}
    except requests.exceptions.ConnectionError:
        return {"ok": False, "erro": "mistic_offline"}
    except Exception as e:
        return {"ok": False, "erro": "excecao", "detalhe": str(e)[:200]}


# ============================================================
# VALOR TOTAL A PAGAR
# ============================================================

def calcular_total_a_pagar(revenda_id: int) -> Dict:
    """
    Calcula o valor total do acerto:
        mensalidade + custo das ativações (desde último acerto)
    """
    from core import database as db

    info = get_info(revenda_id)
    if not info.get("ok"):
        return {"ok": False, "erro": "revenda_nao_encontrada"}

    resumo = db.resumo_para_acerto(revenda_id)

    custo_ativacoes = float(resumo.get("custo_total", 0) or 0)
    valor_mensalidade = float(info.get("valor", 0) or 0)
    qtd_ativacoes = int(resumo.get("qtd_ativacoes", 0) or 0)
    qtd_reac = int(resumo.get("qtd_reativacoes", 0) or 0)

    total = custo_ativacoes + valor_mensalidade

    return {
        "ok": True,
        "mensalidade": round(valor_mensalidade, 2),
        "custo_ativacoes": round(custo_ativacoes, 2),
        "qtd_ativacoes": qtd_ativacoes,
        "qtd_reativacoes": qtd_reac,
        "total": round(total, 2),
        "status": info.get("status"),
        "vencimento": info.get("vencimento"),
        "dias_restantes": info.get("dias_restantes"),
        "vencida": info.get("vencida"),
    }


# ============================================================
# CONFIRMAÇÃO DE PAGAMENTO
# ============================================================

def confirmar_pagamento(
    revenda_id: int,
    valor: float,
    tipo: str = "manual",
    observacao: str = None,
    comprovante_txid: str = None,
) -> Dict:
    """
    DEV confirma o pagamento:
      - Registra no histórico
      - Renova (+30 dias)
      - Zera o contador de acerto (fecha_acerto)
    """
    from core import database as db

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return {"ok": False, "erro": "revenda_nao_encontrada"}

    # Registra pagamento
    db.mens_registrar_pagamento(
        revenda_id=revenda_id,
        valor=round(float(valor), 2),
        tipo=tipo,
        observacao=observacao,
        comprovante_txid=comprovante_txid,
    )

    # Fecha o acerto (zera ativações)
    try:
        db.fechar_acerto(revenda_id, observacao=f"Pago via {tipo}")
    except Exception:
        pass

    # Renova mensalidade
    result = renovar(revenda_id)

    # Marca cobranças abertas como pagas
    db.mens_marcar_cobrancas_pagas(revenda_id, valor)

    db.add_log(
        acao="mensalidade_paga",
        detalhes=f"R$ {valor:.2f} | tipo={tipo}",
        revenda_id=revenda_id,
    )

    return {
        "ok": True,
        "vencimento": result.get("vencimento"),
    }


# ============================================================
# LISTAGEM (PAINEL DEV)
# ============================================================

def listar_por_status() -> Dict:
    """
    Retorna revendas agrupadas por status:
      - aguardando
      - em_dia
      - vencidas
    """
    from core import database as db

    todas = db.listar_revendas(status="ativo")
    grupos = {
        "aguardando": [],
        "em_dia": [],
        "vencidas": [],
    }

    for r in todas:
        info = get_info(r["id"])
        if not info.get("ok"):
            continue

        total = calcular_total_a_pagar(r["id"])
        item = {
            "revenda": r,
            "info": info,
            "total_a_pagar": total.get("total", 0) if total.get("ok") else 0,
            "custo_ativacoes": total.get("custo_ativacoes", 0) if total.get("ok") else 0,
            "qtd_ativacoes": total.get("qtd_ativacoes", 0) if total.get("ok") else 0,
        }

        status = info.get("status")
        if status == STATUS_AGUARDANDO:
            grupos["aguardando"].append(item)
        elif status == STATUS_VENCIDA or info.get("vencida"):
            grupos["vencidas"].append(item)
        else:
            grupos["em_dia"].append(item)

    return grupos


# ============================================================
# VERIFICAÇÃO DE BLOQUEIO
# ============================================================

def pode_vender(revenda_id: int) -> Dict:
    """
    Chamado antes de qualquer venda (bot ou API).
    Se vencida → bloqueia.
    """
    from core import database as db

    revenda = db.get_revenda_por_id(revenda_id)
    if not revenda:
        return {"pode": False, "motivo": "revenda_nao_encontrada"}

    status = revenda.get("mensalidade_status") or STATUS_AGUARDANDO

    if status == STATUS_AGUARDANDO:
        return {"pode": True, "motivo": "aguardando_inicio"}

    if status == STATUS_VENCIDA:
        info = get_info(revenda_id)
        return {
            "pode": False,
            "motivo": "mensalidade_vencida",
            "vencimento": info.get("vencimento"),
            "dias_restantes": info.get("dias_restantes"),
        }

    # STATUS_EM_DIA → checa se expirou na prática
    info = get_info(revenda_id)
    if info.get("vencida"):
        return {
            "pode": False,
            "motivo": "mensalidade_vencida",
            "vencimento": info.get("vencimento"),
            "dias_restantes": info.get("dias_restantes"),
        }

    return {"pode": True, "motivo": "em_dia"}


# ============================================================
# JOBS — NOTIFICAÇÕES
# ============================================================

def revendas_para_aviso() -> List[Dict]:
    """
    Retorna revendas que precisam aviso:
      - 3 dias antes
      - No dia do vencimento
    """
    from core import database as db

    todas = db.listar_revendas(status="ativo")
    avisos = []

    for r in todas:
        info = get_info(r["id"])
        if not info.get("ok"):
            continue

        if info.get("status") != STATUS_EM_DIA:
            continue

        dias = info.get("dias_restantes")

        if dias == DIAS_AVISO_ANTES or dias == 0:
            avisos.append({
                "revenda": r,
                "info": info,
                "tipo": f"aviso_{dias}d" if dias else "aviso_hoje",
            })

    return avisos


def processar_vencidas() -> List[Dict]:
    """
    Marca como vencida quem passou do prazo.
    Retorna lista das que foram marcadas.
    """
    from core import database as db

    todas = db.listar_revendas(status="ativo")
    marcadas = []

    for r in todas:
        info = get_info(r["id"])
        if not info.get("ok"):
            continue

        if info.get("status") == STATUS_EM_DIA and info.get("vencida"):
            if marcar_vencida(r["id"]):
                marcadas.append(r)

    return marcadas


# ============================================================
# MIGRAÇÃO — REVENDAS ANTIGAS
# ============================================================

def migrar_revendas_existentes() -> Dict:
    """
    Roda 1x no startup.
    Coloca todas as revendas antigas em 'aguardando_ativacao'.
    Revendas já com status definido NÃO são tocadas.
    """
    from core import database as db

    todas = db.listar_revendas()
    migradas = 0
    puladas = 0

    for r in todas:
        status = r.get("mensalidade_status")

        if status and status in (STATUS_EM_DIA, STATUS_VENCIDA):
            puladas += 1
            continue

        # Se já está aguardando, também pula
        if status == STATUS_AGUARDANDO:
            puladas += 1
            continue

        # Coloca em aguardando
        ok = db.atualizar_revenda(
            r["id"],
            mensalidade_status=STATUS_AGUARDANDO,
            mensalidade_valor=r.get("mensalidade_valor") or MENSALIDADE_PADRAO,
        )

        if ok:
            migradas += 1
            db.add_log(
                acao="migracao_mensalidade",
                detalhes=f"Revenda migrada para {STATUS_AGUARDANDO}",
                revenda_id=r["id"],
            )

    print(f"✅ Migração mensalidade: {migradas} migradas, {puladas} puladas", flush=True)
    return {"migradas": migradas, "puladas": puladas}


# ============================================================
# FORMATAÇÃO PRA TELEGRAM
# ============================================================

def formatar_moeda(valor) -> str:
    try:
        return f"R$ {float(valor):.2f}".replace(".", ",")
    except Exception:
        return "R$ 0,00"


def texto_status(info: Dict) -> str:
    """Retorna um texto colorido com o status."""
    status = info.get("status")
    dias = info.get("dias_restantes")

    if status == STATUS_AGUARDANDO:
        return "⏸ Aguardando início"
    if status == STATUS_VENCIDA:
        return "🔴 Vencida"
    if status == STATUS_EM_DIA:
        if dias is None:
            return "🟢 Em dia"
        if dias < 0:
            return f"🔴 Venceu há {abs(dias)}d"
        if dias == 0:
            return "🟡 Vence hoje"
        if dias <= DIAS_AVISO_ANTES:
            return f"🟡 Vence em {dias}d"
        return f"🟢 Em dia ({dias}d)"


def texto_vencimento(vencimento: Optional[str]) -> str:
    dt = _parse_data(vencimento)
    if not dt:
        return "—"
    return dt.strftime("%d/%m/%Y")