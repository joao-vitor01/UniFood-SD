import json
import logging

import redis
from django.conf import settings

logger = logging.getLogger(__name__)

REDIS_TIMEOUT_SECONDS = 2


def montar_evento_status_pedido(pedido):
    canais = [
        {'canal': item.canal, 'identificador': item.identificador}
        for item in pedido.cliente.canais.all()
    ]
    return {
        'evento': 'pedido.status_alterado',
        'pedido_id': pedido.id,
        'codigo_retirada': pedido.codigo_retirada,
        'status': pedido.status,
        'status_label': pedido.get_status_display(),
        'total': f'{pedido.total:.2f}',
        'canais': canais,
    }


def publicar_evento(payload):
    redis_url = getattr(settings, 'REDIS_URL', '')
    if not redis_url:
        logger.debug('REDIS_URL não configurado; publicação de evento ignorada.')
        return False

    fila = getattr(settings, 'REDIS_EVENT_QUEUE', 'unifood:eventos:pedidos')
    try:
        client = redis.Redis.from_url(
            redis_url,
            socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
            socket_timeout=REDIS_TIMEOUT_SECONDS,
        )
        client.rpush(fila, json.dumps(payload))
        return True
    except redis.RedisError as exc:
        logger.error('Falha ao publicar evento no Redis (%s): %s', fila, exc)
        return False


def montar_evento_pagamento_confirmado(pedido):
    canais = [
        {'canal': item.canal, 'identificador': item.identificador}
        for item in pedido.cliente.canais.all()
    ]
    pagamento = getattr(pedido, 'pagamento', None)
    return {
        'evento': 'pagamento.confirmado',
        'pedido_id': pedido.id,
        'codigo_retirada': pedido.codigo_retirada,
        'status': pedido.status,
        'status_label': pedido.get_status_display(),
        'metodo': pagamento.metodo if pagamento else 'PIX',
        'total': f'{pedido.total:.2f}',
        'canais': canais,
    }


def publicar_evento_status_pedido(pedido):
    payload = montar_evento_status_pedido(pedido)
    if not payload['canais']:
        return False
    return publicar_evento(payload)


def publicar_evento_pagamento_confirmado(pedido):
    payload = montar_evento_pagamento_confirmado(pedido)
    if not payload['canais']:
        return False
    return publicar_evento(payload)
