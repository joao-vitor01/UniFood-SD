import logging

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from api.serializers import ler_json
from clientes.services import (
    ErroMercadoPago,
    mercadopago_configurado,
    processar_notificacao_pagamento,
    validar_assinatura_webhook,
)

logger = logging.getLogger(__name__)


# Endpoint público (sem X-API-Key): recebe notificações assíncronas do Mercado Pago.
# A autenticidade é garantida validando a assinatura HMAC (x-signature) e reconsultando
# o status real da ordem diretamente na API do Mercado Pago antes de confirmar o pagamento.
@csrf_exempt
@require_POST
def webhook_mercadopago(request):
    dados = ler_json(request) or {}
    tipo = (
        dados.get('type')
        or request.GET.get('type')
        or dados.get('topic')
        or request.GET.get('topic')
        or ''
    ).strip().lower()

    data_obj = dados.get('data') if isinstance(dados.get('data'), dict) else {}
    data_id = str(
        request.GET.get('data.id')
        or data_obj.get('id')
        or request.GET.get('id')
        or ''
    ).strip()

    # 1) Bloqueia notificações forjadas quando MERCADOPAGO_WEBHOOK_SECRET está configurado
    if not validar_assinatura_webhook(request, data_id=data_id):
        logger.warning('Webhook Mercado Pago rejeitado: assinatura x-signature inválida.')
        return JsonResponse({'erro': 'Assinatura inválida.'}, status=401)

    # 2) Ignora eventos de outros tópicos sem retornar erro (evita retentativas infinitas do MP)
    if tipo not in ('order', 'payment') or not data_id:
        return JsonResponse({'ok': True, 'ignorado': True}, status=200)

    if not mercadopago_configurado():
        return JsonResponse({'ok': False, 'erro': 'Mercado Pago não configurado.'}, status=503)

    # 3) Consulta o status real na origem e atualiza o pedido de forma idempotente
    try:
        resultado = processar_notificacao_pagamento(data_id)
    except ErroMercadoPago as exc:
        logger.warning('Erro ao consultar pagamento %s no Mercado Pago: %s', data_id, exc)
        return JsonResponse({'erro': 'Falha ao validar pagamento na origem.'}, status=502)

    return JsonResponse(
        {
            'ok': True,
            'encontrado': resultado['encontrado'],
            'status': resultado['mp_status'],
            'alterado': resultado['alterado'],
        },
        status=200,
    )
