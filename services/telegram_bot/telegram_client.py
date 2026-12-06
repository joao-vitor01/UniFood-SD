import logging

import requests

logger = logging.getLogger(__name__)

TELEGRAM_API_BASE = 'https://api.telegram.org'


class TelegramClient:
    """Cliente HTTP puro para a Telegram Bot API."""

    def __init__(self, token, timeout=10, session=None):
        self.token = token
        self.timeout = timeout
        self.session = session or requests.Session()

    def request(self, metodo, payload=None, timeout=None):
        if not self.token:
            logger.warning('TELEGRAM_BOT_TOKEN não configurado; chamada "%s" ignorada.', metodo)
            return None

        url = f'{TELEGRAM_API_BASE}/bot{self.token}/{metodo}'
        try:
            response = self.session.post(
                url,
                json=payload or {},
                timeout=timeout or self.timeout,
            )
            response.raise_for_status()
            data = response.json()
            if not data.get('ok'):
                logger.error('Erro retornado pela API do Telegram (%s): %s', metodo, data)
                return None
            return data
        except (requests.RequestException, ValueError) as exc:
            logger.error('Falha na comunicação com o Telegram (%s): %s', metodo, exc)
            return None

    def get_me(self):
        return self.request('getMe')

    def get_updates(self, offset=None, timeout=30):
        payload = {
            'timeout': timeout,
            'allowed_updates': ['message', 'callback_query'],
        }
        if offset is not None:
            payload['offset'] = offset
        return self.request('getUpdates', payload=payload, timeout=timeout + 10)

    def send_message(self, chat_id, text, reply_markup=None, parse_mode=None):
        if not chat_id:
            return False
        payload = {'chat_id': str(chat_id), 'text': text}
        if reply_markup is not None:
            payload['reply_markup'] = reply_markup
        if parse_mode is not None:
            payload['parse_mode'] = parse_mode
        return self.request('sendMessage', payload) is not None

    def send_photo(self, chat_id, photo_bytes, caption=None, filename='pix_qrcode.png', parse_mode=None):
        if not chat_id or not photo_bytes:
            return False
        if not self.token:
            logger.warning('TELEGRAM_BOT_TOKEN não configurado; chamada "sendPhoto" ignorada.')
            return False

        url = f'{TELEGRAM_API_BASE}/bot{self.token}/sendPhoto'
        data = {'chat_id': str(chat_id)}
        if caption:
            data['caption'] = caption
        if parse_mode:
            data['parse_mode'] = parse_mode

        try:
            response = self.session.post(
                url,
                data=data,
                files={'photo': (filename, photo_bytes, 'image/png')},
                timeout=self.timeout,
            )
            response.raise_for_status()
            body = response.json()
            if not body.get('ok'):
                logger.error('Erro retornado pela API do Telegram (sendPhoto): %s', body)
                return False
            return True
        except (requests.RequestException, ValueError) as exc:
            logger.error('Falha na comunicação com o Telegram (sendPhoto): %s', exc)
            return False

    def answer_callback_query(self, callback_query_id, text=None):
        if not callback_query_id:
            return False
        payload = {'callback_query_id': str(callback_query_id)}
        if text:
            payload['text'] = text
        return self.request('answerCallbackQuery', payload) is not None
