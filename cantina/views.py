from functools import wraps

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.views.decorators.http import require_POST

from .forms import CategoriaForm, ProdutoForm
from .models import Categoria, Produto, EstoqueDiario
from clientes.models import Pedido, Pagamento
from clientes.services import (
    avancar_status_pedido as avancar_status_pedido_service,
    confirmar_pagamento,
    obter_estoque_atual,
    publicar_evento_status_pedido,
)
from clientes.carrinho import obter_carrinho

ITENS_POR_PAGINA = 10


def _apenas_equipe_cantina(view_func):
    """Restringe views operacionais da cantina a usuários staff ou superusuários."""
    @login_required
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not (request.user.is_staff or request.user.is_superuser):
            return redirect('cardapio_cliente')
        return view_func(request, *args, **kwargs)
    return _wrapped


def _paginar_queryset(request, queryset, por_pagina=ITENS_POR_PAGINA):
    paginator = Paginator(queryset, por_pagina)
    return paginator.get_page(request.GET.get('page'))


# Decisão de rota pós-login
@login_required
def redirecionar_pos_login(request):
    if request.user.is_staff or request.user.is_superuser:
        return redirect('home')

    return redirect('cardapio_cliente')


# Página inicial do sistema (Kanban da Cantina)
@_apenas_equipe_cantina
def home(request):
    pedidos = (
        Pedido.objects.select_related('cliente', 'pagamento')
        .prefetch_related('itens__produto')
        .all()
    )

    context = {
        'col_recebido': pedidos.filter(status='recebido'),
        'col_preparo': pedidos.filter(status='preparo'),
        'col_pronto': pedidos.filter(status='pronto'),
        'col_entregue': pedidos.filter(status='entregue').order_by('-criado_em')[:5],
    }
    return render(request, 'cantina/home.html', context)


# Lista os Produtos e Categorias
@_apenas_equipe_cantina
def listar_produtos(request):
    categorias = Categoria.objects.order_by('nome')
    produtos_qs = Produto.objects.select_related('categoria').order_by('categoria__nome', 'nome')
    page_obj = _paginar_queryset(request, produtos_qs)

    return render(
        request,
        'cantina/produtos.html',
        {
            'categorias': categorias,
            'produtos': page_obj,
            'page_obj': page_obj,
        },
    )


# Página de cadastrar categoria
@_apenas_equipe_cantina
def cadastrar_categoria(request):
    if request.method == 'POST':
        form = CategoriaForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Categoria cadastrada com sucesso!')
            return redirect('produtos')
        else:
            messages.error(request, 'Erro no formulário. Verifique os dados.')
    else:
        form = CategoriaForm()

    return render(request, 'cantina/categoria_form.html', {'form': form})


# Página de cadastrar produto (com opção de já registrar o estoque inicial)
@_apenas_equipe_cantina
def cadastrar_produto(request):
    if request.method == 'POST':
        form = ProdutoForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                produto = form.save()
                estoque_inicial = form.cleaned_data.get('estoque_inicial')
                if estoque_inicial is not None:
                    EstoqueDiario.objects.create(
                        produto=produto,
                        quantidade=estoque_inicial,
                    )
            messages.success(request, f'Produto "{produto.nome}" cadastrado com sucesso!')
            return redirect('produtos')
        else:
            messages.error(request, 'Erro no formulário. Verifique os dados informados.')
    else:
        form = ProdutoForm()

    return render(request, 'cantina/produto_form.html', {'form': form})


# Avança o status do pedido no Kanban
@_apenas_equipe_cantina
def avancar_status_pedido(request, pedido_id):
    pedido = get_object_or_404(
        Pedido.objects.select_related('cliente').prefetch_related('cliente__canais', 'itens__produto'),
        id=pedido_id,
    )
    status_anterior = pedido.status
    avancar_status_pedido_service(pedido)
    if pedido.status != status_anterior:
        publicar_evento_status_pedido(pedido)

    return redirect('home')


# Cardápio público: visitantes anônimos podem ver os produtos e montar o carrinho.
# O login só é exigido ao finalizar o pedido (clientes.views.finalizar_pedido).
def cardapio_cliente(request):
    categorias = Categoria.objects.prefetch_related('produto_set').all()

    # Anota cada produto com o estoque atual e a quantidade que já está no carrinho
    carrinho = obter_carrinho(request.session)
    for categoria in categorias:
        for produto in categoria.produto_set.all():
            estoque = obter_estoque_atual(produto)
            produto.estoque_disponivel = estoque.quantidade if estoque else 0
            produto.qtd_no_carrinho = carrinho.get(produto.pk, 0)

    meus_pedidos = []
    if hasattr(request.user, 'perfil_cliente'):
        meus_pedidos = Pedido.objects.filter(
            cliente=request.user.perfil_cliente
        ).exclude(status='entregue').order_by('-criado_em') 

    context = {
        'categorias': categorias,
        'meus_pedidos': meus_pedidos,
    }
    return render(request, 'clientes/cardapio.html', context)


@_apenas_equipe_cantina
def estoque_diario(request):
    estoque_qs = EstoqueDiario.objects.select_related('produto__categoria').order_by('-data', 'produto__nome')
    page_obj = _paginar_queryset(request, estoque_qs)
    return render(
        request,
        'cantina/estoque.html',
        {
            'estoque_diario': page_obj,
            'page_obj': page_obj,
        },
    )


@_apenas_equipe_cantina
@require_POST
def atualizar_estoque(request, estoque_id):
    estoque = get_object_or_404(EstoqueDiario.objects.select_related('produto'), pk=estoque_id)
    try:
        nova_qtd = int(request.POST.get('quantidade', ''))
    except (TypeError, ValueError):
        messages.error(request, 'Informe uma quantidade inteira válida.')
        return redirect('estoque_diario')

    if nova_qtd < 0:
        messages.error(request, 'A quantidade em estoque não pode ser negativa.')
        return redirect('estoque_diario')

    estoque.quantidade = nova_qtd
    estoque.save(update_fields=['quantidade'])
    messages.success(
        request,
        f'Estoque de "{estoque.produto.nome}" atualizado para {nova_qtd} un.',
    )
    return redirect('estoque_diario')


@_apenas_equipe_cantina
def pagamento(request):
    pagamentos_qs = (
        Pagamento.objects.select_related('pedido__cliente')
        .prefetch_related('pedido__itens__produto')
        .order_by('-pedido__criado_em', '-id')
    )
    page_obj = _paginar_queryset(request, pagamentos_qs)
    return render(
        request,
        'cantina/pagamento.html',
        {
            'pagamento': page_obj,
            'page_obj': page_obj,
        },
    )


@_apenas_equipe_cantina
@require_POST
def confirmar_pagamento_balcao(request, pagamento_id):
    pag = get_object_or_404(Pagamento.objects.select_related('pedido'), pk=pagamento_id)
    if confirmar_pagamento(pag):
        messages.success(
            request,
            f'Pagamento do pedido {pag.pedido.codigo_retirada} confirmado!',
        )
    else:
        messages.info(
            request,
            f'O pagamento do pedido {pag.pedido.codigo_retirada} já estava confirmado.',
        )
    return redirect('pagamento')
