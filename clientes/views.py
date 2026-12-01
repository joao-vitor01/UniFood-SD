from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from .forms import CadastroClienteForm
from .models import Pagamento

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

            messages.success(request, "Conta criada com sucesso! Faça login para continuar.")
            return redirect('login')  # <-- Redireciona para o login
    else:
        form = CadastroClienteForm()

    return render(request, 'clientes/cadastro.html', {'form': form})


@login_required
def pagamento(request):
    pagamento = Pagamento.objects.select_related('pedido__cliente').all()
    return render(request, 'cantina/pagamento.html', {'pagamento': pagamento})
