import random
import string

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from cantina.models import EstoqueDiario, Produto
from clientes.models import ItemPedido, Pagamento, Pedido
from clientes.services.eventos import publicar_evento_pagamento_confirmado


class ErroPedido(Exception):
    """Erro base para regras de negócio de pedidos."""


class EstoqueInsuficienteError(ErroPedido):
    """Lançada quando não há estoque suficiente para atender um item do pedido."""


class TransicaoStatusInvalidaError(ErroPedido):
    """Lançada quando uma mudança de status do pedido não é permitida."""


FLUXO_STATUS_KANBAN = {
    'recebido': 'preparo',
    'preparo': 'pronto',
    'pronto': 'entregue',
}


def proximo_status_kanban(status_atual):
    return FLUXO_STATUS_KANBAN.get(status_atual)


def obter_estoque_atual(produto_ou_id, for_update=False):
    produto_id = produto_ou_id.pk if isinstance(produto_ou_id, Produto) else produto_ou_id
    qs = EstoqueDiario.objects.filter(produto_id=produto_id).order_by('-data', '-id')
    if for_update:
        qs = qs.select_for_update()
    return qs.first()


def listar_produtos_disponiveis(categoria_id=None):
    qs = Produto.objects.select_related('categoria').order_by('nome')
    if categoria_id is not None:
        qs = qs.filter(categoria_id=categoria_id)

    disponiveis = []
    for produto in qs:
        estoque = obter_estoque_atual(produto.pk)
        if estoque and estoque.quantidade > 0:
            disponiveis.append((produto, estoque.quantidade))
    return disponiveis


def gerar_codigo_retirada():
    for _ in range(30):
        letra = random.choice(string.ascii_uppercase)
        numero = random.randint(100, 999)
        codigo = f'{letra}{numero}'
        if not Pedido.objects.filter(codigo_retirada=codigo).exists():
            return codigo

    while True:
        sufixo = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
        codigo = f'P{sufixo}'
        if not Pedido.objects.filter(codigo_retirada=codigo).exists():
            return codigo


def _normalizar_itens(itens):
    if not itens:
        raise ErroPedido('O pedido precisa conter pelo menos um item.')

    pares = []
    if isinstance(itens, dict):
        pares = list(itens.items())
    else:
        for item in itens:
            if isinstance(item, dict):
                prod = item.get('produto', item.get('produto_id'))
                qtd = item.get('quantidade')
                pares.append((prod, qtd))
            else:
                prod, qtd = item
                pares.append((prod, qtd))

    acumulado = {}
    for prod, qtd in pares:
        produto_id = prod.pk if isinstance(prod, Produto) else prod
        if not produto_id:
            raise ErroPedido('Produto inválido no item do pedido.')
        if not isinstance(qtd, int) or isinstance(qtd, bool) or qtd <= 0:
            raise ErroPedido('A quantidade de cada item deve ser um inteiro maior que zero.')
        acumulado[int(produto_id)] = acumulado.get(int(produto_id), 0) + qtd

    return sorted(acumulado.items(), key=lambda par: par[0])


def criar_pedido(cliente, itens, metodo_pagamento='PIX'):
    itens_normalizados = _normalizar_itens(itens)

    with transaction.atomic():
        produtos_por_id = {
            p.pk: p
            for p in Produto.objects.filter(pk__in=[pid for pid, _ in itens_normalizados])
        }

        itens_validados = []
        for produto_id, quantidade in itens_normalizados:
            produto = produtos_por_id.get(produto_id)
            if produto is None:
                raise ErroPedido(f'Produto #{produto_id} não encontrado.')

            estoque = obter_estoque_atual(produto_id, for_update=True)
            disponivel = estoque.quantidade if estoque else 0
            if disponivel < quantidade:
                raise EstoqueInsuficienteError(
                    f'Estoque insuficiente para "{produto.nome}" '
                    f'(disponível: {disponivel}, solicitado: {quantidade}).'
                )

            estoque.quantidade = F('quantidade') - quantidade
            estoque.save(update_fields=['quantidade'])
            itens_validados.append((produto, quantidade))

        pedido = Pedido.objects.create(
            cliente=cliente,
            status='recebido',
            codigo_retirada=gerar_codigo_retirada(),
        )

        ItemPedido.objects.bulk_create([
            ItemPedido(pedido=pedido, produto=produto, quantidade=quantidade)
            for produto, quantidade in itens_validados
        ])

        Pagamento.objects.create(
            pedido=pedido,
            status='pendente',
            metodo=metodo_pagamento,
        )

    return pedido


def avancar_status_pedido(pedido, novo_status=None):
    proximo = proximo_status_kanban(pedido.status)

    if novo_status is None:
        if proximo is None:
            return pedido
        destino = proximo
    else:
        if novo_status != proximo:
            raise TransicaoStatusInvalidaError(
                f'Transição inválida de "{pedido.status}" para "{novo_status}".'
            )
        destino = novo_status

    pedido.status = destino
    pedido.save(update_fields=['status'])

    return pedido


def confirmar_pagamento(pagamento_ou_pedido, external_id=None, publicar_evento=True):
    """Confirma um pagamento de forma transacional e idempotente, notificando o cliente no Redis."""
    if isinstance(pagamento_ou_pedido, Pedido):
        pagamento_id = pagamento_ou_pedido.pagamento.pk
    else:
        pagamento_id = pagamento_ou_pedido.pk

    pedido_id = None
    with transaction.atomic():
        # Trava a linha do pagamento para impedir confirmações duplicadas em webhooks concorrentes
        pagamento = Pagamento.objects.select_for_update().get(pk=pagamento_id)
        if pagamento.status == 'confirmado':
            return False

        campos = ['status', 'confirmado_em']
        pagamento.status = 'confirmado'
        pagamento.confirmado_em = timezone.now()
        if external_id and not pagamento.external_id:
            pagamento.external_id = str(external_id)
            campos.append('external_id')
        pagamento.save(update_fields=campos)
        pedido_id = pagamento.pedido_id

    # Publica no Redis apenas após o commit no banco para não notificar um pagamento não persistido
    if publicar_evento and pedido_id:
        pedido = (
            Pedido.objects.select_related('cliente', 'pagamento')
            .prefetch_related('cliente__canais', 'itens__produto')
            .get(pk=pedido_id)
        )
        publicar_evento_pagamento_confirmado(pedido)

    return True


def recusar_pagamento(pagamento_ou_pedido):
    """Marca pagamento pendente como recusado sem reverter pagamentos já confirmados."""
    if isinstance(pagamento_ou_pedido, Pedido):
        pagamento_id = pagamento_ou_pedido.pagamento.pk
    else:
        pagamento_id = pagamento_ou_pedido.pk

    with transaction.atomic():
        pagamento = Pagamento.objects.select_for_update().get(pk=pagamento_id)
        if pagamento.status != 'pendente':
            return False
        pagamento.status = 'recusado'
        pagamento.save(update_fields=['status'])

    return True
