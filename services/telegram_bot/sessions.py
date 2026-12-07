import json
import logging

import redis

logger = logging.getLogger(__name__)

DEFAULT_SESSION_TTL = 7200  # 2 horas de inatividade por padrão
DEFAULT_SESSION_PREFIX = 'unifood:bot:sessao'


def nova_sessao():
    """Retorna a estrutura padrão de uma sessão conversacional vazia."""
    return {
        'etapa': None,
        'cadastro': {},
        'carrinho': {},
        'acao_pendente': None,
        'checkout_key': None,
    }


def normalizar_sessao(dados):
    """Garante tipos consistentes ao desserializar sessões (ex.: IDs de produto como int)."""
    if not isinstance(dados, dict):
        return nova_sessao()

    carrinho_normalizado = {}
    bruto_carrinho = dados.get('carrinho') or {}
    if isinstance(bruto_carrinho, dict):
        for chave, qtd in bruto_carrinho.items():
            try:
                prod_id = int(chave)
                quantidade = int(qtd)
            except (TypeError, ValueError):
                continue
            if quantidade > 0:
                carrinho_normalizado[prod_id] = quantidade

    cadastro_bruto = dados.get('cadastro')
    return {
        'etapa': dados.get('etapa'),
        'cadastro': dict(cadastro_bruto) if isinstance(cadastro_bruto, dict) else {},
        'carrinho': carrinho_normalizado,
        'acao_pendente': dados.get('acao_pendente'),
        'checkout_key': dados.get('checkout_key'),
    }


def sessao_vazia(sessao):
    """Indica se a sessão não possui estado pendente para manter armazenado."""
    return not (
        sessao.get('etapa')
        or sessao.get('cadastro')
        or sessao.get('carrinho')
        or sessao.get('acao_pendente')
    )


class InMemorySessionStore:
    """Armazenamento em memória usado em testes unitários ou fallback local."""

    def __init__(self):
        self._dados = {}

    def carregar(self, chat_id):
        bruto = self._dados.get(str(chat_id))
        return normalizar_sessao(bruto) if bruto is not None else nova_sessao()

    def salvar(self, chat_id, sessao):
        chave = str(chat_id)
        normalizada = normalizar_sessao(sessao)
        if sessao_vazia(normalizada):
            self._dados.pop(chave, None)
            return
        self._dados[chave] = normalizada

    def limpar(self, chat_id):
        self._dados.pop(str(chat_id), None)

    def limpar_todas(self):
        self._dados.clear()


class RedisSessionStore:
    """Armazena sessões conversacionais do bot no Redis com expiração automática (TTL).

    Permite que o serviço do bot seja stateless (sobrevivendo a reinícios/deploys)
    e mantém fallback em memória caso o Redis fique temporariamente indisponível.
    """

    def __init__(
        self,
        redis_url,
        ttl_seconds=DEFAULT_SESSION_TTL,
        key_prefix=DEFAULT_SESSION_PREFIX,
        redis_client=None,
    ):
        self.redis_url = (redis_url or '').strip()
        self.ttl_seconds = max(int(ttl_seconds), 60)
        self.key_prefix = (key_prefix or DEFAULT_SESSION_PREFIX).rstrip(':')
        self._client = redis_client
        self._client_externo = redis_client is not None
        self._fallback = InMemorySessionStore()

    def _chave(self, chat_id):
        return f'{self.key_prefix}:{chat_id}'

    def _obter_cliente(self):
        if self._client is not None:
            return self._client
        if not self.redis_url:
            return None
        self._client = redis.Redis.from_url(
            self.redis_url,
            socket_connect_timeout=3,
            socket_timeout=3,
            decode_responses=True,
        )
        return self._client

    def _resetar_cliente(self):
        if not self._client_externo:
            self._client = None

    def carregar(self, chat_id):
        client = self._obter_cliente()
        if client is None:
            return self._fallback.carregar(chat_id)

        try:
            bruto = client.get(self._chave(chat_id))
        except redis.RedisError as exc:
            logger.warning('Falha ao ler sessão no Redis (chat=%s): %s. Usando fallback em memória.', chat_id, exc)
            self._resetar_cliente()
            return self._fallback.carregar(chat_id)

        if not bruto:
            return nova_sessao()

        if isinstance(bruto, bytes):
            bruto = bruto.decode('utf-8', errors='replace')

        try:
            dados = json.loads(bruto)
        except (TypeError, ValueError):
            logger.warning('Sessão corrompida no Redis para chat=%s; reiniciando estado.', chat_id)
            self.limpar(chat_id)
            return nova_sessao()

        return normalizar_sessao(dados)

    def salvar(self, chat_id, sessao):
        normalizada = normalizar_sessao(sessao)
        if sessao_vazia(normalizada):
            self.limpar(chat_id)
            return

        client = self._obter_cliente()
        if client is None:
            self._fallback.salvar(chat_id, normalizada)
            return

        payload = {
            'etapa': normalizada['etapa'],
            'cadastro': normalizada['cadastro'],
            # JSON exige chaves string; ao carregar, normalizar_sessao converte de volta para int
            'carrinho': {str(k): v for k, v in normalizada['carrinho'].items()},
            'acao_pendente': normalizada['acao_pendente'],
            'checkout_key': normalizada['checkout_key'],
        }

        try:
            client.setex(
                self._chave(chat_id),
                self.ttl_seconds,
                json.dumps(payload, ensure_ascii=False),
            )
            self._fallback.limpar(chat_id)
        except redis.RedisError as exc:
            logger.warning('Falha ao salvar sessão no Redis (chat=%s): %s. Usando fallback em memória.', chat_id, exc)
            self._resetar_cliente()
            self._fallback.salvar(chat_id, normalizada)

    def limpar(self, chat_id):
        self._fallback.limpar(chat_id)
        client = self._obter_cliente()
        if client is None:
            return
        try:
            client.delete(self._chave(chat_id))
        except redis.RedisError as exc:
            logger.warning('Falha ao remover sessão no Redis (chat=%s): %s.', chat_id, exc)
            self._resetar_cliente()

    def limpar_todas(self):
        self._fallback.limpar_todas()
        client = self._obter_cliente()
        if client is None:
            return
        try:
            chaves = list(client.scan_iter(f'{self.key_prefix}:*'))
            if chaves:
                client.delete(*chaves)
        except redis.RedisError as exc:
            logger.warning('Falha ao limpar sessões no Redis: %s.', exc)
            self._resetar_cliente()
