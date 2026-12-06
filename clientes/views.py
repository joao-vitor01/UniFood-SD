import logging
import re

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.views import redirect_to_login
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render, redirect
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from cantina.models import Produto
from clientes.models import Cliente, Pedido
from clientes.services import (
    ErroMercadoPago,
    ErroPedido,
    criar_cobranca_pix,
    criar_pedido,
    mercadopago_configurado,
    processar_notificacao_pagamento,
)

from .carrinho import (
    detalhar_carrinho,
    estoque_disponivel,
    limpar_carrinho,
    obter_carrinho,
    salvar_carrinho,
)
from .forms import CadastroClienteForm, normalizar_cpf_formatado

logger = logging.getLogger(__name__)
PEDIDOS_POR_PAGINA = 10


def _enviar_email_boas_vindas(cliente, username, login_url=''):
    assunto = '[UniFood] Bem-vindo(a) à Cantina Universitária!'
    mensagem = (
        f'Olá, {cliente.nome}!\n\n'
        f'Sua conta no UniFood foi criada com sucesso.\n'
        f'Usuário de acesso: {username}\n\n'
        f'Você já pode fazer login para acompanhar o cardápio e seus pedidos.\n\n'
        f'Equipe UniFood'
    )
    html_mensagem = render_to_string(
        'registration/welcome_email.html',
        {
            'nome': cliente.nome,
            'username': username,
            'login_url': login_url or reverse('login'),
        },
    )
    try:
        send_mail(
            subject=assunto,
            message=mensagem,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[cliente.email],
            html_message=html_mensagem,
            fail_silently=True,
        )
    except Exception as exc:
        logger.warning('Falha ao enviar e-mail de boas-vindas para %s: %s', cliente.email, exc)


def _buscar_cliente_sem_login_web(cpf_bruto):
    """Permite vincular conta Web a um Cliente criado antes pelo Bot Telegram (user=None)."""
    digitos = re.sub(r'[^0-9]', '', str(cpf_bruto or ''))
    if len(digitos) != 11:
        return None
    formatado = normalizar_cpf_formatado(digitos)
    return Cliente.objects.filter(cpf__in=[digitos, formatado], user__isnull=True).first()


def cadastrar_cliente(request):
    if request.method == 'POST':
        cliente_sem_login = _buscar_cliente_sem_login_web(request.POST.get('cpf'))
        form = CadastroClienteForm(request.POST, instance=cliente_sem_login)
        if form.is_valid():
            username = form.cleaned_data['username']
            senha = form.cleaned_data['senha']

            if User.objects.filter(username=username).exists():
                messages.error(request, "Este nome de usuário já está em uso.")
                return render(request, 'clientes/cadastro.html', {'form': form})

            with transaction.atomic():
                # Cria o User do Django e vincula ao Cliente (novo ou já existente via Telegram)
                user = User.objects.create_user(
                    username=username,
                    email=form.cleaned_data['email'],
                    password=senha,
                    is_staff=False,
                )
                cliente = form.save(commit=False)
                cliente.user = user
                cliente.save()

            login_url = request.build_absolute_uri(reverse('login'))
            _enviar_email_boas_vindas(cliente, username, login_url=login_url)

            if cliente_sem_login is not None:
                messages.success(
                    request,
                    "Acesso Web vinculado à sua conta UniFood existente! Faça login para continuar.",
                )
            else:
                messages.success(request, "Conta criada com sucesso! Faça login para continuar.")
            return redirect('login')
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

    metodo_bruto = (request.POST.get('metodo_pagamento') or 'PIX').strip()
    metodo_pagamento = 'Balcão' if metodo_bruto.lower() in ('balcao', 'balcão') else 'PIX'

    try:
        pedido = criar_pedido(cliente, list(carrinho.items()), metodo_pagamento=metodo_pagamento)
    except ErroPedido as exc:  # inclui EstoqueInsuficienteError
        messages.error(request, str(exc))
        return redirect('carrinho')

    limpar_carrinho(request.session)

    if metodo_pagamento == 'PIX':
        if mercadopago_configurado():
            try:
                criar_cobranca_pix(pedido)
            except ErroMercadoPago as exc:
                logger.warning('Falha ao gerar Pix na Web para pedido #%s: %s', pedido.pk, exc)
                messages.warning(
                    request,
                    'Seu pedido foi registrado, mas não foi possível gerar o QR Code Pix agora. '
                    'Você pode tentar novamente ou pagar no balcão.',
                )
        messages.success(
            request,
            f'Pedido registrado! Código de retirada: {pedido.codigo_retirada}.',
        )
        return redirect('pagamento_pedido', pedido_id=pedido.id)

    messages.success(
        request,
        f'Pedido registrado! Código de retirada: {pedido.codigo_retirada}. '
        'Pagamento no balcão (pendente até confirmação).',
    )
    return redirect('cardapio_cliente')


def _obter_pedido_autorizado(request, pedido_id):
    qs = Pedido.objects.select_related('cliente', 'pagamento').prefetch_related('itens__produto')
    if request.user.is_staff or request.user.is_superuser:
        return get_object_or_404(qs, pk=pedido_id)
    cliente = getattr(request.user, 'perfil_cliente', None)
    return get_object_or_404(qs, pk=pedido_id, cliente=cliente)


@login_required
def pagamento_pedido(request, pedido_id):
    pedido = _obter_pedido_autorizado(request, pedido_id)
    pagamento = getattr(pedido, 'pagamento', None)
    return render(
        request,
        'clientes/pagamento_pix.html',
        {
            'pedido': pedido,
            'pagamento': pagamento,
            'mp_ativo': mercadopago_configurado(),
        },
    )


@login_required
@require_GET
def status_pagamento_pedido(request, pedido_id):
    pedido = _obter_pedido_autorizado(request, pedido_id)
    pagamento = getattr(pedido, 'pagamento', None)
    return JsonResponse({
        'pedido_id': pedido.id,
        'codigo_retirada': pedido.codigo_retirada,
        'status': pagamento.status if pagamento else 'pendente',
        'status_label': pagamento.get_status_display() if pagamento else 'Pendente',
    })


@login_required
@require_POST
def verificar_pagamento_pedido(request, pedido_id):
    pedido = _obter_pedido_autorizado(request, pedido_id)
    pagamento = getattr(pedido, 'pagamento', None)

    if not pagamento or pagamento.status == 'confirmado':
        return redirect('pagamento_pedido', pedido_id=pedido.id)

    if not mercadopago_configurado():
        messages.info(request, 'Pagamento aguardando confirmação no balcão.')
        return redirect('pagamento_pedido', pedido_id=pedido.id)

    try:
        if not pagamento.external_id and pagamento.metodo.upper() == 'PIX':
            criar_cobranca_pix(pedido)
            messages.success(request, 'QR Code Pix gerado! Escaneie ou copie o código abaixo.')
        elif pagamento.external_id:
            resultado = processar_notificacao_pagamento(pagamento.external_id)
            if resultado['pagamento'] and resultado['pagamento'].status == 'confirmado':
                messages.success(request, 'Pagamento confirmado com sucesso!')
            elif resultado['pagamento'] and resultado['pagamento'].status == 'recusado':
                messages.error(request, 'Este pagamento foi cancelado ou recusado.')
            else:
                messages.info(request, 'Pagamento ainda pendente. Assim que compensar, atualizaremos aqui.')
    except ErroMercadoPago as exc:
        logger.warning('Falha ao consultar/gerar Pix para pedido #%s: %s', pedido.pk, exc)
        messages.warning(request, 'Não foi possível consultar o Mercado Pago no momento. Tente novamente em instantes.')

    return redirect('pagamento_pedido', pedido_id=pedido.id)


@login_required
def meus_pedidos(request):
    cliente = getattr(request.user, 'perfil_cliente', None)
    if cliente is None:
        if request.user.is_staff or request.user.is_superuser:
            return redirect('home')
        pedidos_qs = Pedido.objects.none()
    else:
        pedidos_qs = (
            Pedido.objects.filter(cliente=cliente)
            .select_related('pagamento')
            .prefetch_related('itens__produto')
            .order_by('-criado_em', '-id')
        )

    page_obj = Paginator(pedidos_qs, PEDIDOS_POR_PAGINA).get_page(request.GET.get('page'))
    return render(
        request,
        'clientes/meus_pedidos.html',
        {
            'pedidos': page_obj,
            'page_obj': page_obj,
        },
    )
