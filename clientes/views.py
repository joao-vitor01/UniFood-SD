import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.models import User
from django.core.mail import send_mail
from django.shortcuts import render, redirect

from .forms import CadastroClienteForm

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
