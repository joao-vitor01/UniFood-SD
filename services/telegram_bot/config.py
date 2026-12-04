import os


TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '')
UNIFOOD_API_URL = os.environ.get('UNIFOOD_API_URL', 'http://web:8000/api/v1').rstrip('/')
UNIFOOD_API_KEY = os.environ.get('UNIFOOD_API_KEY', 'unifood-dev-api-key')
REDIS_URL = os.environ.get('REDIS_URL', 'redis://redis:6379/0')
REDIS_EVENT_QUEUE = os.environ.get('REDIS_EVENT_QUEUE', 'unifood:eventos:pedidos')
POLLING_TIMEOUT = int(os.environ.get('POLLING_TIMEOUT', '30'))
