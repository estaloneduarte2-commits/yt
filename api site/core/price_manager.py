# core/price_manager.py
# ============================================================
# Gerenciador de preços por revenda
# ============================================================
# - Junta config.PRODUTOS (padrão) com tabela `precos` (customizado)
# - Fallback: se a revenda não configurou, usa padrão
# - Aplica preços padrão ao criar revenda
# ============================================================

from typing import Optional, Dict, List

from config import PRODUTOS, get_produto, get_nome_produto, listar_produtos
from core import database as db


# ============================================================
# PREÇOS PADRÃO (fallback)
# ============================================================

def _custo_padrao(produto: str) -> float:
    p = get_produto(produto)
    return float(p["custo_padrao"]) if p else 0.0


def _venda_padrao(produto: str) -> float:
    p = get_produto(produto)
    return float(p["venda_padrao"]) if p else 0.0


# ============================================================
# APLICAR PREÇOS PADRÃO
# ============================================================

def aplicar_precos_padrao(revenda_id: int) -> int:
    """
    Insere os preços padrão para todos os produtos de uma revenda.
    Chamado ao criar uma revenda nova.
    Retorna quantos produtos foram inseridos.
    """
    count = 0
    for produto_id, info in PRODUTOS.items():
        ok = db.set_preco(
            revenda_id=revenda_id,
            produto=produto_id,
            custo=info["custo_padrao"],
            venda=info["venda_padrao"],
        )
        if ok:
            count += 1
    return count


# ============================================================
# OBTER PREÇO (com fallback)
# ============================================================

def get_preco_venda(revenda_id: int, produto: str) -> float:
    """
    Preço de venda da revenda para o produto.
    Se não configurado, usa padrão.
    """
    p = db.get_preco(revenda_id, produto)
    if p:
        return float(p["venda"])
    return _venda_padrao(produto)


def get_preco_custo(revenda_id: int, produto: str) -> float:
    """
    Custo base (o que a revenda paga pro dev).
    Se não configurado, usa padrão.
    """
    p = db.get_preco(revenda_id, produto)
    if p:
        return float(p["custo"])
    return _custo_padrao(produto)


def get_preco_completo(revenda_id: int, produto: str) -> Dict:
    """
    Retorna dict com custo, venda, margem e origem.
    """
    p = db.get_preco(revenda_id, produto)
    if p:
        custo = float(p["custo"])
        venda = float(p["venda"])
        origem = "custom"
    else:
        custo = _custo_padrao(produto)
        venda = _venda_padrao(produto)
        origem = "padrao"

    return {
        "produto": produto,
        "nome": get_nome_produto(produto),
        "custo": custo,
        "venda": venda,
        "margem": round(venda - custo, 2),
        "origem": origem,
    }


# ============================================================
# LISTAR PREÇOS DE UMA REVENDA
# ============================================================

def listar_precos_por_servico(revenda_id: int) -> Dict[str, List[Dict]]:
    """
    Agrupa os produtos por serviço.
    Retorna:
        {
          "hbo": [...],
          "netflix": [...],
          "crunchyroll": [...],
          ...
        }
    """
    resultado: Dict[str, List[Dict]] = {}

    for produto_id, info in PRODUTOS.items():
        servico = info["servico"]
        preco = get_preco_completo(revenda_id, produto_id)
        resultado.setdefault(servico, []).append(preco)

    return resultado


def listar_precos_simples(revenda_id: int) -> List[Dict]:
    """
    Lista plana com todos os produtos e preços.
    Útil para montar tabelas no Telegram.
    """
    itens = []
    for produto_id in listar_produtos():
        itens.append(get_preco_completo(revenda_id, produto_id))
    return itens


# ============================================================
# ATUALIZAR PREÇO
# ============================================================

def set_preco_manual(revenda_id: int, produto: str, custo: float, venda: float) -> bool:
    """
    Define custo E venda manualmente (usado pelo painel DEV).
    """
    if produto not in PRODUTOS:
        return False
    if custo < 0 or venda < 0:
        return False
    return db.set_preco(revenda_id, produto, custo, venda)


def set_preco_venda(revenda_id: int, produto: str, venda: float) -> bool:
    """Atualiza só o preço de venda mantendo o custo."""
    if produto not in PRODUTOS:
        return False
    if venda <= 0:
        return False

    custo = get_preco_custo(revenda_id, produto)
    return db.set_preco(revenda_id, produto, custo, venda)


def set_preco_custo(revenda_id: int, produto: str, custo: float) -> bool:
    """Atualiza só o custo (uso do DEV)."""
    if produto not in PRODUTOS:
        return False
    if custo < 0:
        return False

    venda = get_preco_venda(revenda_id, produto)
    return db.set_preco(revenda_id, produto, custo, venda)


def set_precos_lote(revenda_id: int, precos: Dict[str, Dict[str, float]]) -> int:
    """
    Atualiza vários preços de uma vez.
    Formato: {"produto": {"custo": 1.0, "venda": 5.0}, ...}
    Retorna quantos foram atualizados.
    """
    count = 0
    for produto, valores in precos.items():
        if produto not in PRODUTOS:
            continue
        custo = valores.get("custo", get_preco_custo(revenda_id, produto))
        venda = valores.get("venda", get_preco_venda(revenda_id, produto))
        if db.set_preco(revenda_id, produto, custo, venda):
            count += 1
    return count


# ============================================================
# APLICAR AUMENTO/REDUÇÃO EM MASSA
# ============================================================

def ajustar_precos_por_servico(
    revenda_id: int,
    servico: str,
    percentual: float,
) -> int:
    """
    Aplica um % de aumento/redução em todos os produtos de um serviço.
    Ex: ajustar_precos_por_servico(1, "netflix", 10) → +10% em todos os Netflix.
    """
    count = 0
    for produto_id, info in PRODUTOS.items():
        if info["servico"] != servico:
            continue

        venda_atual = get_preco_venda(revenda_id, produto_id)
        nova_venda = round(venda_atual * (1 + percentual / 100), 2)

        if nova_venda <= 0:
            continue

        custo = get_preco_custo(revenda_id, produto_id)
        if db.set_preco(revenda_id, produto_id, custo, nova_venda):
            count += 1

    return count


def resetar_precos_padrao(revenda_id: int) -> int:
    """Restaura todos os preços para o padrão do config."""
    return aplicar_precos_padrao(revenda_id)


# ============================================================
# VALIDAÇÕES
# ============================================================

def validar_produto(produto: str) -> bool:
    return produto in PRODUTOS


def validar_venda_maior_custo(revenda_id: int, produto: str, venda: float) -> bool:
    """Garante que a revenda não venda abaixo do custo."""
    custo = get_preco_custo(revenda_id, produto)
    return venda >= custo


# ============================================================
# HELPERS DE EXIBIÇÃO
# ============================================================

def formatar_preco_tabela(revenda_id: int, servico: str = None) -> str:
    """
    Monta uma tabela formatada para exibir no Telegram.
    """
    linhas = []
    grupos = listar_precos_por_servico(revenda_id)

    servicos_ordem = ["hbo", "netflix", "crunchyroll", "primevideo", "clarotv"]

    for srv in servicos_ordem:
        if srv not in grupos:
            continue
        if servico and srv != servico:
            continue

        linhas.append(f"\n*📦 {srv.upper()}*")
        for item in grupos[srv]:
            origem_icon = "✏️" if item["origem"] == "custom" else "📋"
            linhas.append(
                f"  {origem_icon} {item['nome']}\n"
                f"     💰 Venda: R$ {item['venda']:.2f}\n"
                f"     💵 Custo: R$ {item['custo']:.2f}\n"
                f"     📈 Margem: R$ {item['margem']:.2f}"
            )

    return "\n".join(linhas) if linhas else "Nenhum preço configurado."


def resumo_precos(revenda_id: int) -> Dict:
    """Resumo rápido: total de produtos, margem média, etc."""
    itens = listar_precos_simples(revenda_id)

    if not itens:
        return {
            "total": 0,
            "custom": 0,
            "padrao": 0,
            "margem_media": 0,
            "venda_media": 0,
        }

    total = len(itens)
    custom = sum(1 for i in itens if i["origem"] == "custom")
    padrao = total - custom
    margem_total = sum(i["margem"] for i in itens)
    venda_total = sum(i["venda"] for i in itens)

    return {
        "total": total,
        "custom": custom,
        "padrao": padrao,
        "margem_media": round(margem_total / total, 2),
        "venda_media": round(venda_total / total, 2),
    }


# ============================================================
# SERVIÇOS DISPONÍVEIS
# ============================================================

def listar_servicos() -> List[str]:
    """Retorna lista de serviços únicos."""
    servicos = set()
    for info in PRODUTOS.values():
        servicos.add(info["servico"])
    return sorted(servicos)


def listar_produtos_por_servico(servico: str) -> List[Dict]:
    """Retorna lista de produtos de um serviço específico."""
    return [
        {"id": pid, **info}
        for pid, info in PRODUTOS.items()
        if info["servico"] == servico
    ]