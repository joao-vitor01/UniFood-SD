import logging

import requests

logger = logging.getLogger(__name__)


class UnifoodApiError(Exception):
    def __init__(self, mensagem, status_code=None, codigo=None):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.status_code = status_code
        self.codigo = codigo


class UnifoodApiClient:
    """Cliente HTTP puro para a API REST /api/v1 do UniFood Core."""

    def __init__(self, base_url, api_key, timeout=10, session=None):
        self.base_url = base_url.rstrip('/')
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.update({
            'X-API-Key': api_key,
            'Accept': 'application/json',
        })

    def _request(self, method, path, params=None, json_body=None, headers=None):
        url = f'{self.base_url}{path}'
        try:
            response = self.session.request(
                method,
                url,
                params=params,
                json=json_body,
                headers=headers,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            logger.error('Falha de comunicação com o UniFood Core (%s %s): %s', method, path, exc)
            raise UnifoodApiError(
                'O sistema da cantina está temporariamente indisponível. Tente novamente em instantes.',
                status_code=503,
                codigo='api_indisponivel',
            ) from exc

        try:
            data = response.json()
        except ValueError:
            data = {}

        if response.status_code >= 400:
            raise UnifoodApiError(
                data.get('erro') or 'Erro ao processar a solicitação.',
                status_code=response.status_code,
                codigo=data.get('codigo'),
            )

        return data

    def obter_cardapio(self, categoria_id=None):
        params = {'categoria_id': categoria_id} if categoria_id is not None else None
        dados = self._request('GET', '/cardapio/', params=params)
        return dados.get('categorias', [])

    def buscar_cliente_por_canal(self, identificador, canal='telegram'):
        try:
            dados = self._request(
                'GET',
                '/clientes/por-canal/',
                params={'canal': canal, 'identificador': str(identificador)},
            )
            return dados.get('cliente')
        except UnifoodApiError as exc:
            if exc.status_code == 404:
                return None
            raise

    def vincular_canal(self, cpf, identificador, canal='telegram'):
        dados = self._request(
            'POST',
            '/clientes/vincular-canal/',
            json_body={
                'cpf': cpf,
                'canal': canal,
                'identificador': str(identificador),
            },
        )
        return dados['cliente']

    def criar_cliente(self, nome, cpf, email, identificador, canal='telegram'):
        dados = self._request(
            'POST',
            '/clientes/',
            json_body={
                'nome': nome,
                'cpf': cpf,
                'email': email,
                'canal': canal,
                'identificador': str(identificador),
            },
        )
        return dados['cliente']

    def criar_pedido(self, cliente_id, itens, metodo_pagamento='PIX', idempotency_key=None):
        payload_itens = [
            {'produto_id': int(produto_id), 'quantidade': int(qtd)}
            for produto_id, qtd in itens.items()
        ]
        headers = {'Idempotency-Key': str(idempotency_key)} if idempotency_key else None
        dados = self._request(
            'POST',
            '/pedidos/',
            json_body={
                'cliente_id': cliente_id,
                'itens': payload_itens,
                'metodo_pagamento': metodo_pagamento,
            },
            headers=headers,
        )
        return dados['pedido']

    def listar_pedidos_cliente(self, cliente_id, limite=5):
        dados = self._request(
            'GET',
            f'/clientes/{cliente_id}/pedidos/',
            params={'limite': limite},
        )
        return dados.get('pedidos', [])
