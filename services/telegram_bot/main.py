import logging
import signal
import threading
import time

import config
from api_client import UnifoodApiClient
from event_consumer import EventConsumer
from handlers import BotHandlers
from sessions import InMemorySessionStore, RedisSessionStore
from telegram_client import TelegramClient

logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s %(name)s: %(message)s',
)
logger = logging.getLogger('bot_service')


def main():
    if not config.TELEGRAM_BOT_TOKEN:
        logger.warning(
            'TELEGRAM_BOT_TOKEN não configurado. Defina o token no arquivo .env para ativar o bot.'
        )
        return

    tg = TelegramClient(config.TELEGRAM_BOT_TOKEN)
    me = tg.get_me()
    if not me or not me.get('result'):
        logger.error(
            'Não foi possível autenticar na API do Telegram. '
            'Verifique TELEGRAM_BOT_TOKEN e a conexão com a internet.'
        )
        return

    bot_username = me['result'].get('username', 'UniFoodBot')
    logger.info('Bot @%s autenticado (API Core: %s).', bot_username, config.UNIFOOD_API_URL)

    api = UnifoodApiClient(config.UNIFOOD_API_URL, config.UNIFOOD_API_KEY)
    if config.REDIS_URL:
        session_store = RedisSessionStore(
            redis_url=config.REDIS_URL,
            ttl_seconds=config.BOT_SESSION_TTL,
            key_prefix=config.REDIS_SESSION_PREFIX,
        )
        logger.info(
            'Sessões do bot configuradas no Redis (prefixo=%s, TTL=%ss).',
            config.REDIS_SESSION_PREFIX,
            config.BOT_SESSION_TTL,
        )
    else:
        session_store = InMemorySessionStore()
        logger.warning('REDIS_URL não configurado; usando sessões do bot em memória.')

    handlers = BotHandlers(api, tg, session_store=session_store)
    stop_event = threading.Event()

    def _handle_signal(_signum, _frame):
        logger.info('Sinal de encerramento recebido; finalizando bot_service...')
        stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    consumer = EventConsumer(
        telegram_client=tg,
        redis_url=config.REDIS_URL,
        queue_name=config.REDIS_EVENT_QUEUE,
    )
    consumer_thread = threading.Thread(
        target=consumer.executar_loop,
        args=(stop_event,),
        daemon=True,
        name='redis-event-consumer',
    )
    consumer_thread.start()

    offset = None
    while not stop_event.is_set():
        resposta = tg.get_updates(offset=offset, timeout=config.POLLING_TIMEOUT)
        if resposta is None:
            stop_event.wait(3)
            continue

        for update in resposta.get('result') or []:
            update_id = update.get('update_id')
            if update_id is not None:
                offset = update_id + 1
            try:
                handlers.processar_update(update)
            except Exception:
                logger.exception('Erro inesperado ao processar update %s.', update_id)

        if stop_event.is_set():
            break
        time.sleep(0.05)

    logger.info('bot_service encerrado.')


if __name__ == '__main__':
    main()
