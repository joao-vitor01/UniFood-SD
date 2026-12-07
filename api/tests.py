from decimal import Decimal
import json
from unittest.mock import MagicMock, patch

import redis
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from cantina.models import Categoria, EstoqueDiario, Produto
from clientes.models import CanalCliente, Cliente, Pedido


@override_settings(UNIFOOD_API_KEY='test-secret-key')
class ApiV1Tests(TestCase):
    def setUp(self):
        cache.clear()
        self.headers = {'HTTP_X_API_KEY': 'test-secret-key'}
        self.cat_salgados = Categoria.objects.create(nome='Salgados')
        self.cat_vazia = Categoria.objects.create(nome='Vazia')
        self.coxinha = Produto.objects.create(
            categoria=self.cat_salgados,
            nome='Coxinha',
            preco=Decimal('6.50'),
        )
        self.esgotado = Produto.objects.create(
            categoria=self.cat_salgados,
            nome='Pastel',
            preco=Decimal('7.00'),
        )
        self.estoque_coxinha = EstoqueDiario.objects.create(produto=self.coxinha, quantidade=3)
        EstoqueDiario.objects.create(produto=self.esgotado, quantidade=0)
        self.cliente = Cliente.objects.create(
            nome='Ana Souza',
            cpf='529.982.247-25',
            email='ana@univasf.edu.br',
        )

    def _post_json(self, url, payload, headers=None):
        return self.client.post(
            url,
            data=json.dumps(payload),
            content_type='application/json',
            **(headers if headers is not None else self.headers),
        )

    def test_rejeita_requisicao_sem_ou_com_api_key_invalida(self):
        url = reverse('api_cardapio')
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(url, HTTP_X_API_KEY='errada').status_code, 401)

    def test_cardapio_retorna_apenas_categorias_e_produtos_com_estoque(self):
        resp = self.client.get(reverse('api_cardapio'), **self.headers)
        self.assertEqual(resp.status_code, 200)
        dados = resp.json()
        self.assertEqual(len(dados['categorias']), 1)
        cat = dados['categorias'][0]
        self.assertEqual(cat['nome'], 'Salgados')
        self.assertEqual(len(cat['produtos']), 1)
        self.assertEqual(cat['produtos'][0]['nome'], 'Coxinha')
        self.assertEqual(cat['produtos'][0]['preco'], '6.50')
        self.assertEqual(cat['produtos'][0]['estoque'], 3)

    def test_vincular_e_consultar_cliente_por_canal(self):
        # Antes de vincular -> 404
        resp_404 = self.client.get(
            reverse('api_cliente_por_canal'),
            {'canal': 'telegram', 'identificador': '9901'},
            **self.headers,
        )
        self.assertEqual(resp_404.status_code, 404)

        # Vincula por CPF sem pontuação -> 200
        resp_link = self._post_json(
            reverse('api_vincular_canal'),
            {'cpf': '52998224725', 'canal': 'telegram', 'identificador': '9901'},
        )
        self.assertEqual(resp_link.status_code, 200)
        self.assertEqual(resp_link.json()['cliente']['id'], self.cliente.id)

        # Outro identificador tentando vincular o mesmo CPF no mesmo canal -> 409
        resp_conflict = self._post_json(
            reverse('api_vincular_canal'),
            {'cpf': '52998224725', 'canal': 'telegram', 'identificador': '9902'},
        )
        self.assertEqual(resp_conflict.status_code, 409)
        self.assertEqual(resp_conflict.json()['codigo'], 'cpf_ja_vinculado')

        # Consulta por canal -> 200
        resp_get = self.client.get(
            reverse('api_cliente_por_canal'),
            {'canal': 'telegram', 'identificador': '9901'},
            **self.headers,
        )
        self.assertEqual(resp_get.status_code, 200)
        self.assertEqual(resp_get.json()['cliente']['nome'], 'Ana Souza')

    def test_criar_cliente_com_canal_e_validacoes(self):
        # CPF inválido -> 400
        resp_cpf = self._post_json(
            reverse('api_criar_cliente'),
            {'nome': 'Mariana', 'cpf': '11111111111', 'email': 'm@univasf.edu.br'},
        )
        self.assertEqual(resp_cpf.status_code, 400)
        self.assertEqual(resp_cpf.json()['codigo'], 'cpf_invalido')

        # CPF já existente -> 409
        resp_dup = self._post_json(
            reverse('api_criar_cliente'),
            {'nome': 'Duplicada', 'cpf': '52998224725', 'email': 'nova@univasf.edu.br'},
        )
        self.assertEqual(resp_dup.status_code, 409)
        self.assertEqual(resp_dup.json()['codigo'], 'cpf_duplicado')

        # Cadastro válido com vínculo Telegram -> 201
        resp_ok = self._post_json(
            reverse('api_criar_cliente'),
            {
                'nome': 'Mariana Costa',
                'cpf': '11144477735',
                'email': 'mariana@univasf.edu.br',
                'canal': 'telegram',
                'identificador': '8801',
            },
        )
        self.assertEqual(resp_ok.status_code, 201)
        novo_id = resp_ok.json()['cliente']['id']
        self.assertTrue(
            CanalCliente.objects.filter(
                cliente_id=novo_id, canal='telegram', identificador='8801'
            ).exists()
        )

    def test_criar_e_listar_pedidos_e_tratar_estoque_insuficiente(self):
        resp_ok = self._post_json(
            reverse('api_criar_pedido'),
            {
                'cliente_id': self.cliente.id,
                'itens': [{'produto_id': self.coxinha.id, 'quantidade': 2}],
            },
        )
        self.assertEqual(resp_ok.status_code, 201)
        pedido_json = resp_ok.json()['pedido']
        self.assertEqual(pedido_json['status'], 'recebido')
        self.assertEqual(pedido_json['total'], '13.00')
        self.assertEqual(pedido_json['pagamento_status'], 'pendente')

        self.estoque_coxinha.refresh_from_db()
        self.assertEqual(self.estoque_coxinha.quantidade, 1)

        # Tentar pedir 2 quando só resta 1 -> 409 sem criar pedido extra
        resp_sem_estoque = self._post_json(
            reverse('api_criar_pedido'),
            {
                'cliente_id': self.cliente.id,
                'itens': [{'produto_id': self.coxinha.id, 'quantidade': 2}],
            },
        )
        self.assertEqual(resp_sem_estoque.status_code, 409)
        self.assertEqual(resp_sem_estoque.json()['codigo'], 'estoque_insuficiente')
        self.assertEqual(Pedido.objects.count(), 1)

        # Listagem dos pedidos do cliente -> 200
        resp_lista = self.client.get(
            reverse('api_listar_pedidos_cliente', args=[self.cliente.id]),
            **self.headers,
        )
        self.assertEqual(resp_lista.status_code, 200)
        pedidos = resp_lista.json()['pedidos']
        self.assertEqual(len(pedidos), 1)
        self.assertEqual(pedidos[0]['codigo_retirada'], pedido_json['codigo_retirada'])

    def test_idempotency_key_evita_pedido_duplicado_e_retorna_replay(self):
        payload = {
            'cliente_id': self.cliente.id,
            'itens': [{'produto_id': self.coxinha.id, 'quantidade': 2}],
            'metodo_pagamento': 'Balcão',
        }
        headers_idem = {**self.headers, 'HTTP_IDEMPOTENCY_KEY': 'tg-9001-checkout-abc'}

        with override_settings(REDIS_URL=''):
            resp_1 = self._post_json(reverse('api_criar_pedido'), payload, headers=headers_idem)
            resp_2 = self._post_json(reverse('api_criar_pedido'), payload, headers=headers_idem)

        self.assertEqual(resp_1.status_code, 201)
        self.assertEqual(resp_2.status_code, 201)
        self.assertEqual(resp_2.get('Idempotency-Replayed'), 'true')
        self.assertEqual(resp_1.json()['pedido']['id'], resp_2.json()['pedido']['id'])
        # Pedido criado apenas uma vez e estoque descontado apenas uma vez (3 - 2 = 1)
        self.assertEqual(Pedido.objects.count(), 1)
        self.estoque_coxinha.refresh_from_db()
        self.assertEqual(self.estoque_coxinha.quantidade, 1)

    def test_idempotency_key_invalida_retorna_400_e_erro_libera_chave(self):
        # Chave com espaço -> 400
        headers_invalida = {**self.headers, 'HTTP_IDEMPOTENCY_KEY': 'chave invalida com espaco'}
        resp_inv = self._post_json(
            reverse('api_criar_pedido'),
            {'cliente_id': self.cliente.id, 'itens': [{'produto_id': self.coxinha.id, 'quantidade': 1}]},
            headers=headers_invalida,
        )
        self.assertEqual(resp_inv.status_code, 400)
        self.assertEqual(resp_inv.json()['codigo'], 'idempotency_key_invalida')

        # Se a primeira tentativa falhar (estoque insuficiente), a chave é liberada para nova tentativa válida
        headers_retry = {**self.headers, 'HTTP_IDEMPOTENCY_KEY': 'tg-retry-key-1'}
        with override_settings(REDIS_URL=''):
            resp_err = self._post_json(
                reverse('api_criar_pedido'),
                {'cliente_id': self.cliente.id, 'itens': [{'produto_id': self.coxinha.id, 'quantidade': 99}]},
                headers=headers_retry,
            )
            self.assertEqual(resp_err.status_code, 409)

            resp_ok = self._post_json(
                reverse('api_criar_pedido'),
                {'cliente_id': self.cliente.id, 'itens': [{'produto_id': self.coxinha.id, 'quantidade': 1}]},
                headers=headers_retry,
            )
            self.assertEqual(resp_ok.status_code, 201)
            self.assertEqual(Pedido.objects.count(), 1)

    @patch('api.idempotency._obter_cliente_redis')
    def test_idempotency_key_em_andamento_no_redis_retorna_409(self, mock_get_redis):
        fake_redis = MagicMock()
        fake_redis.set.return_value = False
        fake_redis.get.return_value = json.dumps({'estado': 'em_andamento'})
        mock_get_redis.return_value = fake_redis

        headers_idem = {**self.headers, 'HTTP_IDEMPOTENCY_KEY': 'tg-concurrent-1'}
        resp = self._post_json(
            reverse('api_criar_pedido'),
            {'cliente_id': self.cliente.id, 'itens': [{'produto_id': self.coxinha.id, 'quantidade': 1}]},
            headers=headers_idem,
        )
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()['codigo'], 'requisicao_em_andamento')
        self.assertEqual(Pedido.objects.count(), 0)


class HealthEndpointTests(TestCase):
    def test_health_sem_redis_configurado_retorna_200(self):
        with override_settings(REDIS_URL=''):
            resp = self.client.get(reverse('api_health'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.json(),
            {
                'status': 'ok',
                'checks': {'database': 'ok', 'redis': 'unconfigured'},
            },
        )

    @patch('api.views.redis.Redis.from_url')
    def test_health_com_redis_ok_retorna_200(self, mock_from_url):
        mock_client = MagicMock()
        mock_client.ping.return_value = True
        mock_from_url.return_value = mock_client

        with override_settings(REDIS_URL='redis://redis:6379/0'):
            resp = self.client.get(reverse('api_health'))

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.json(),
            {
                'status': 'ok',
                'checks': {'database': 'ok', 'redis': 'ok'},
            },
        )
        mock_client.ping.assert_called_once()

    @patch('api.views.redis.Redis.from_url')
    def test_health_com_redis_offline_retorna_503(self, mock_from_url):
        mock_client = MagicMock()
        mock_client.ping.side_effect = redis.ConnectionError('redis indisponivel')
        mock_from_url.return_value = mock_client

        with override_settings(REDIS_URL='redis://redis:6379/0'):
            resp = self.client.get(reverse('api_health'))

        self.assertEqual(resp.status_code, 503)
        self.assertEqual(
            resp.json(),
            {
                'status': 'degraded',
                'checks': {'database': 'ok', 'redis': 'error'},
            },
        )

    @patch('api.views.connection.cursor', side_effect=RuntimeError('db down'))
    def test_health_com_banco_offline_retorna_503(self, _mock_cursor):
        with override_settings(REDIS_URL=''):
            resp = self.client.get(reverse('api_health'))

        self.assertEqual(resp.status_code, 503)
        self.assertEqual(
            resp.json(),
            {
                'status': 'degraded',
                'checks': {'database': 'error', 'redis': 'unconfigured'},
            },
        )

    def test_health_rejeita_post(self):
        resp = self.client.post(reverse('api_health'))
        self.assertEqual(resp.status_code, 405)
