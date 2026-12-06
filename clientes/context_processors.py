from clientes.carrinho import quantidade_total


def carrinho(request):
    """Disponibiliza `carrinho_qtd` em todos os templates (usado no menu lateral)."""
    session = getattr(request, 'session', None)
    return {'carrinho_qtd': quantidade_total(session) if session is not None else 0}
