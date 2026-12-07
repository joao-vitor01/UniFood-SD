import json
import logging
import time

import redis

from formatters import formatar_mensagem_pagamento_confirmado, formatar_mensagem_status

logger = logging.getLogger(__name__)


class EventConsumer:
    """Consome eventos de pedidos na fila Redis e envia notificações via Telegram."""

    def __init__(self, telegram_client, redis_url, queue_name='unifood:eventos:pedidos', canal='telegram'):
        self.tg = telegram_client
        self.redis_url = redis_url
        self.queue_name = queue_name
        self.canal = canal

    def processar_evento_bruto(self, raw_payload):
        if isinstance(raw_payload, bytes):
            raw_payload = raw_payload.decode('utf-8', errors='replace')

        try:
            evento = json.loads(raw_payload)
        except (TypeError, ValueError):
            logger.error('Evento malformado descartado da fila Redis: %r', raw_payload)
            return 0

        if not isinstance(evento, dict):
            return 0

        tipo_evento = evento.get('evento')
        if tipo_evento == 'pedido.status_alterado':
            texto = formatar_mensagem_status(evento)
        elif tipo_evento == 'pagamento.confirmado':
            texto = formatar_mensagem_pagamento_confirmado(evento)
        else:
            return 0
        enviados = 0
        for destino in evento.get('canais') or []:
            if destino.get('canal') == self.canal and destino.get('identificador'):
                if self.tg.send_message(destino['identificador'], texto):
                    enviados += 1
        return enviados

    def executar_loop(self, stop_event, blpop_timeout=5):
        if not self.redis_url:
            logger.warning('REDIS_URL não configurado; consumidor de eventos desativado.')
            return

        logger.info('Consumidor de eventos Redis iniciado na fila "%s".', self.queue_name)
        client = None

        while not stop_event.is_set():
            try:
                if client is None:
                    client = redis.Redis.from_url(
                        self.redis_url,
                        socket_connect_timeout=5,
                        socket_timeout=blpop_timeout + 5,
                    )
                item = client.blpop(self.queue_name, timeout=blpop_timeout)
                if item:
                    _fila, raw_payload = item
                    self.processar_evento_bruto(raw_payload)
            except redis.RedisError as exc:
                logger.error('Erro na conexão com Redis (%s). Reconectando em 3s...', exc)
                client = None
                stop_event.wait(3)
            except Exception:
                logger.exception('Erro inesperado ao processar evento do Redis.')
                time.sleep(1)
