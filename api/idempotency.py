import json
import logging
import re

import redis
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

# Aceita chaves compactas (ex.: UUIDs ou "tg-9001-<uuid>") sem espaços nem caracteres de controle
IDEMPOTENCY_KEY_RE = re.compile(r'^[A-Za-z0-9:._-]{1,128}$')
IDEMPOTENCY_PREFIX = 'unifood:idempotencia:pedidos'
DEFAULT_LOCK_TTL_SECONDS = 30
DEFAULT_RESULT_TTL_SECONDS = 600


def _redis_key(chave):
    return f'{IDEMPOTENCY_PREFIX}:{chave}'


def _ttl_resultado():
    return max(int(getattr(settings, 'IDEMPOTENCY_TTL_SECONDS', DEFAULT_RESULT_TTL_SECONDS)), 60)


def _obter_cliente_redis():
    redis_url = getattr(settings, 'REDIS_URL', '').strip()
    if not redis_url:
        return None
    return redis.Redis.from_url(
        redis_url,
        socket_connect_timeout=2,
        socket_timeout=2,
        decode_responses=True,
    )


def extrair_idempotency_key(request):
    """Lê e valida o cabeçalho HTTP Idempotency-Key (opcional)."""
    bruto = (request.headers.get('Idempotency-Key') or '').strip()
    if not bruto:
        return None, None
    if not IDEMPOTENCY_KEY_RE.match(bruto):
        return None, 'Cabeçalho Idempotency-Key inválido. Use até 128 caracteres [A-Za-z0-9:._-].'
    return bruto, None


def adquirir_ou_recuperar(chave):
    """Tenta adquirir o lock atômico da chave ou devolve a resposta já concluída.

    Retorna uma tupla (situacao, registro):
    - ('adquirido', None): primeira execução; o caller pode criar o pedido.
    - ('reproduzir', {'status_code': ..., 'body': ...}): chave já finalizada; devolver cache.
    - ('em_andamento', None): outra requisição com a mesma chave está em execução.
    - ('indisponivel', None): Redis falhou; segue sem bloquear o pedido.
    """
    chave_cache = _redis_key(chave)
    marcador = {'estado': 'em_andamento'}

    client = _obter_cliente_redis()
    if client is not None:
        try:
            adquirido = client.set(
                chave_cache,
                json.dumps(marcador),
                nx=True,
                ex=DEFAULT_LOCK_TTL_SECONDS,
            )
            if adquirido:
                return 'adquirido', None

            bruto = client.get(chave_cache)
            if not bruto:
                return 'adquirido', None
            registro = json.loads(bruto)
        except (redis.RedisError, ValueError, TypeError) as exc:
            logger.warning('Falha ao consultar Idempotency-Key "%s" no Redis: %s', chave, exc)
            return 'indisponivel', None
    else:
        # Fallback para o cache do Django quando REDIS_URL não está configurado (ex.: dev/testes)
        if cache.add(chave_cache, marcador, timeout=DEFAULT_LOCK_TTL_SECONDS):
            return 'adquirido', None
        registro = cache.get(chave_cache)
        if not isinstance(registro, dict):
            return 'adquirido', None

    if registro.get('estado') == 'concluido' and 'body' in registro:
        return 'reproduzir', registro
    return 'em_andamento', None


def registrar_sucesso(chave, status_code, body):
    """Armazena a resposta bem-sucedida da chave com TTL para replay idempotente."""
    chave_cache = _redis_key(chave)
    registro = {
        'estado': 'concluido',
        'status_code': status_code,
        'body': body,
    }
    ttl = _ttl_resultado()

    client = _obter_cliente_redis()
    if client is not None:
        try:
            client.setex(chave_cache, ttl, json.dumps(registro, ensure_ascii=False))
        except redis.RedisError as exc:
            logger.warning('Falha ao gravar Idempotency-Key "%s" no Redis: %s', chave, exc)
        return

    cache.set(chave_cache, registro, timeout=ttl)


def liberar_chave(chave):
    """Remove o lock temporário quando a requisição falha antes de concluir o pedido."""
    chave_cache = _redis_key(chave)

    client = _obter_cliente_redis()
    if client is not None:
        try:
            client.delete(chave_cache)
        except redis.RedisError as exc:
            logger.warning('Falha ao liberar Idempotency-Key "%s" no Redis: %s', chave, exc)
        return

    cache.delete(chave_cache)
