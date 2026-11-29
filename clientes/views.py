from django.shortcuts import render, redirect
from django.contrib import messages
from .models import Cliente, Pedido, ItemPedido, Pagamento


# Create your views here.
def pagamento(request):
    pagamento = Pagamento.objects.all()
    return render(request, 'cantina/pagamento.html', {'pagamento': pagamento})
