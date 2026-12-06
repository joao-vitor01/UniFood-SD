"""Carrinho de compras guardado na sessão do Django.

Como fica na sessão (e não no banco), funciona também para visitantes anônimos:
o login só é exigido na hora de finalizar o pedido.

Formato na sessão: {"<produto_id>": quantidade}. As chaves viram texto porque a
sessão é serializada em JSON; aqui elas voltam a ser inteiros.
"""
from decimal import Decimal

from cantina.models import Produto
from clientes.services import obter_estoque_atual

CHAVE_SESSAO = 'carrinho'


def obter_carrinho(session):
    """Lê o carrinho da sessão como {produto_id (int): quantidade (int)}."""
    bruto = session.get(CHAVE_SESSAO, {})
    carrinho = {}
    if not isinstance(bruto, dict):
        return carrinho

    for chave, quantidade in bruto.items():
        try:
            produto_id, quantidade = int(chave), int(quantidade)
        except (TypeError, ValueError):
            continue
        if quantidade > 0:
            carrinho[produto_id] = quantidade
    return carrinho


def salvar_carrinho(session, carrinho):
    session[CHAVE_SESSAO] = {str(pid): qtd for pid, qtd in carrinho.items() if qtd > 0}
    session.modified = True


def limpar_carrinho(session):
    session.pop(CHAVE_SESSAO, None)
    session.modified = True


def quantidade_total(session):
    return sum(obter_carrinho(session).values())


def estoque_disponivel(produto):
    estoque = obter_estoque_atual(produto)
    return estoque.quantidade if estoque else 0


def detalhar_carrinho(carrinho):
    """Transforma {produto_id: qtd} em linhas prontas para o template + total."""
    produtos = Produto.objects.select_related('categoria').in_bulk(list(carrinho.keys()))
    itens = []
    total = Decimal('0.00')

    for produto_id, quantidade in sorted(carrinho.items()):
        produto = produtos.get(produto_id)
        if produto is None:  # produto apagado depois de entrar no carrinho
            continue
        disponivel = estoque_disponivel(produto)
        subtotal = produto.preco * quantidade
        total += subtotal
        itens.append({
            'produto': produto,
            'quantidade': quantidade,
            'subtotal': subtotal,
            'disponivel': disponivel,
            'sem_estoque': quantidade > disponivel,
        })
    return itens, total
