from django.urls import path

from api.views import (
    cardapio,
    cliente_por_canal,
    criar_cliente,
    criar_pedido_api,
    health,
    listar_pedidos_cliente,
    vincular_canal,
    webhook_mercadopago,
)

urlpatterns = [
    path('health/', health, name='api_health'),
    path('cardapio/', cardapio, name='api_cardapio'),
    path('clientes/por-canal/', cliente_por_canal, name='api_cliente_por_canal'),
    path('clientes/vincular-canal/', vincular_canal, name='api_vincular_canal'),
    path('clientes/', criar_cliente, name='api_criar_cliente'),
    path('clientes/<int:cliente_id>/pedidos/', listar_pedidos_cliente, name='api_listar_pedidos_cliente'),
    path('pedidos/', criar_pedido_api, name='api_criar_pedido'),
    path('webhooks/mercadopago/', webhook_mercadopago, name='api_webhook_mercadopago'),
]
