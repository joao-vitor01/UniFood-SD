from django.urls import path

from api.views import (
    cardapio,
    cliente_por_canal,
    criar_cliente,
    criar_pedido_api,
    health,
    listar_pedidos_cliente,
    vincular_canal,
)
from api.webhooks import webhook_mercadopago

urlpatterns = [
    # Monitoramento público (Docker healthcheck / CI / Azure)
    path('health/', health, name='api_health'),

    # API REST interna autenticada por header X-API-Key (consumida pelo bot Telegram)
    path('cardapio/', cardapio, name='api_cardapio'),
    path('clientes/por-canal/', cliente_por_canal, name='api_cliente_por_canal'),
    path('clientes/vincular-canal/', vincular_canal, name='api_vincular_canal'),
    path('clientes/', criar_cliente, name='api_criar_cliente'),
    path('clientes/<int:cliente_id>/pedidos/', listar_pedidos_cliente, name='api_listar_pedidos_cliente'),
    path('pedidos/', criar_pedido_api, name='api_criar_pedido'),

    # Webhooks externos (autenticados por assinatura HMAC da origem)
    path('webhooks/mercadopago/', webhook_mercadopago, name='api_webhook_mercadopago'),
]
