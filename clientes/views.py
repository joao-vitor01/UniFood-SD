import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.views import redirect_to_login
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, render, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from cantina.models import Produto
from clientes.services import ErroPedido, criar_pedido

from .carrinho import (
    detalhar_carrinho,
    estoque_disponivel,
    limpar_carrinho,
    obter_carrinho,
    salvar_carrinho,
)
from .forms import CadastroClienteForm
from .models import Pedido

logger = logging.getLogger(__name__)


def _enviar_email_boas_vindas(cliente, username):
    assunto = '[UniFood] Bem-vindo(a) à Cantina Universitária!'
    mensagem = (
        f'Olá, {cliente.nome}!\n\n'
        f'Sua conta no UniFood foi criada com sucesso.\n'
        f'Usuário de acesso: {username}\n\n'
        f'Você já pode fazer login para acompanhar o cardápio e seus pedidos.\n\n'
        f'Equipe UniFood'
    )
    try:
        send_mail(
            subject=assunto,
            message=mensagem,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[cliente.email],
            fail_silently=True,
        )
    except Exception as exc:
        logger.warning('Falha ao enviar e-mail de boas-vindas para %s: %s', cliente.email, exc)


def cadastrar_cliente(request):
    if request.method == 'POST':
        form = CadastroClienteForm(request.POST)
        if form.is_valid():
            username = form.cleaned_data['username']
            senha = form.cleaned_data['senha']
            
            if User.objects.filter(username=username).exists():
                messages.error(request, "Este nome de usuário já está em uso.")
                return render(request, 'clientes/cadastro.html', {'form': form})

            # Cria o User do Django
            user = User.objects.create_user(
                username=username,
                email=form.cleaned_data['email'],
                password=senha,
                is_staff=False
            )

            # Cria o registro do Cliente associado
            cliente = form.save(commit=False)
            cliente.user = user
            cliente.save()

            _enviar_email_boas_vindas(cliente, username)

            messages.success(request, "Conta criada com sucesso! Faça login para continuar.")
            return redirect('login')  # <-- Redireciona para o login
    else:
        form = CadastroClienteForm()

    return render(request, 'clientes/cadastro.html', {'form': form})


# ---------------------------------------------------------------------------
# Carrinho e fechamento do pedido
# O carrinho fica na sessão, então qualquer visitante pode montar o seu.
# O login só é exigido em `finalizar_pedido`.
# ---------------------------------------------------------------------------

def ver_carrinho(request):
    itens, total = detalhar_carrinho(obter_carrinho(request.session))
    return render(request, 'clientes/carrinho.html', {
        'itens': itens,
        'total': total,
        'tem_problema_estoque': any(item['sem_estoque'] for item in itens),
    })


@require_POST
def adicionar_ao_carrinho(request, produto_id):
    produto = get_object_or_404(Produto, pk=produto_id)
    carrinho = obter_carrinho(request.session)
    disponivel = estoque_disponivel(produto)
    nova_quantidade = carrinho.get(produto.pk, 0) + 1

    if disponivel <= 0:
        messages.warning(request, f'"{produto.nome}" está esgotado.')
    elif nova_quantidade > disponivel:
        messages.warning(
            request,
            f'Você já colocou no carrinho todas as unidades disponíveis de "{produto.nome}" ({disponivel}).',
        )
    else:
        carrinho[produto.pk] = nova_quantidade
        salvar_carrinho(request.session, carrinho)
        messages.success(request, f'"{produto.nome}" adicionado ao carrinho.')

    return redirect('cardapio_cliente')


@require_POST
def atualizar_carrinho(request, produto_id):
    """Ações aceitas no campo `acao`: mais, menos ou remover."""
    carrinho = obter_carrinho(request.session)
    if produto_id not in carrinho:
        return redirect('carrinho')

    acao = request.POST.get('acao')
    produto = get_object_or_404(Produto, pk=produto_id)

    if acao == 'mais':
        if carrinho[produto_id] + 1 > estoque_disponivel(produto):
            messages.warning(request, f'Não há mais unidades de "{produto.nome}" em estoque.')
        else:
            carrinho[produto_id] += 1
    elif acao == 'menos':
        carrinho[produto_id] -= 1  # chegando a zero, o item sai do carrinho
    elif acao == 'remover':
        carrinho.pop(produto_id)

    salvar_carrinho(request.session, carrinho)
    return redirect('carrinho')


@require_POST
def finalizar_pedido(request):
    if not request.user.is_authenticated:
        messages.info(request, 'Entre na sua conta para finalizar o pedido. Seu carrinho foi guardado.')
        return redirect_to_login(reverse('carrinho'))

    cliente = getattr(request.user, 'perfil_cliente', None)
    if cliente is None:
        messages.error(request, 'Apenas contas de cliente podem fazer pedidos.')
        return redirect('carrinho')

    carrinho = obter_carrinho(request.session)
    if not carrinho:
        messages.warning(request, 'Seu carrinho está vazio.')
        return redirect('cardapio_cliente')

    try:
        pedido = criar_pedido(cliente, list(carrinho.items()))
    except ErroPedido as exc:  # inclui EstoqueInsuficienteError
        messages.error(request, str(exc))
        return redirect('carrinho')

    limpar_carrinho(request.session)
    messages.success(
        request,
        f'Pedido registrado! Código de retirada: {pedido.codigo_retirada}. '
        'Status do pagamento: pendente.',
    )
    # Depois de pedir, o cliente cai em "Meus Pedidos" para acompanhar o pedido
    return redirect('meus_pedidos')



PEDIDOS_POR_PAGINA = 5


@login_required
def meus_pedidos(request):
    """Mostra os pedidos feitos pelo cliente logado, do mais novo para o mais antigo."""

    cliente = getattr(request.user, 'perfil_cliente', None)
    if cliente is None:
        messages.error(request, 'Apenas contas de cliente têm histórico de pedidos.')
        return redirect('home')

    pedidos = (
        Pedido.objects
        .filter(cliente=cliente)
        .select_related('pagamento')
        .prefetch_related('itens__produto')
        .order_by('-criado_em', '-id')
    )

    paginator = Paginator(pedidos, PEDIDOS_POR_PAGINA)
    pagina = paginator.get_page(request.GET.get('page'))

  
    return render(request, 'clientes/meus_pedidos.html', {
        'pedidos': pagina,
        'page_obj': pagina,
    })
