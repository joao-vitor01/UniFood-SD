from decimal import Decimal
import json
from unittest.mock import MagicMock, patch
import redis

from django.test import TestCase, override_settings

from cantina.models import Categoria, Produto
from clientes.models import CanalCliente, Cliente, ItemPedido, Pedido
from clientes.services import (
    montar_evento_status_pedido,
    publicar_evento,
    publicar_evento_status_pedido,
)


class EventosServiceTests(TestCase):
    def setUp(self):
        self.categoria = Categoria.objects.create(nome='Salgados')
        self.produto = Produto.objects.create(
            categoria=self.categoria,
            nome='Empada',
            preco=Decimal('7.50'),
        )
        self.cliente = Cliente.objects.create(
            nome='Lucas Oliveira',
            cpf='529.982.247-25',
            email='lucas@univasf.edu.br',
        )
        self.pedido = Pedido.objects.create(
            cliente=self.cliente,
            status='pronto',
            codigo_retirada='B202',
        )
        ItemPedido.objects.create(pedido=self.pedido, produto=self.produto, quantidade=2)

    def test_montar_evento_inclui_multiplos_canais_e_total(self):
        CanalCliente.objects.create(
            cliente=self.cliente,
            canal=CanalCliente.Canal.TELEGRAM,
            identificador='987654',
        )
        CanalCliente.objects.create(
            cliente=self.cliente,
            canal=CanalCliente.Canal.WHATSAPP,
            identificador='5587999990000',
        )

        evento = montar_evento_status_pedido(self.pedido)
        self.assertEqual(evento['evento'], 'pedido.status_alterado')
        self.assertEqual(evento['codigo_retirada'], 'B202')
        self.assertEqual(evento['status'], 'pronto')
        self.assertEqual(evento['total'], '15.00')
        self.assertEqual(len(evento['canais']), 2)

    @override_settings(REDIS_URL='')
    @patch('clientes.services.eventos.redis.Redis.from_url')
    def test_publicar_evento_sem_redis_url_ignora_silenciosamente(self, mock_from_url):
        self.assertFalse(publicar_evento({'evento': 'teste'}))
        mock_from_url.assert_not_called()

    @override_settings(REDIS_URL='redis://redis:6379/0', REDIS_EVENT_QUEUE='unifood:eventos:pedidos')
    @patch('clientes.services.eventos.redis.Redis.from_url')
    def test_publicar_evento_status_pedido_envia_json_para_fila_redis(self, mock_from_url):
        mock_redis = MagicMock()
        mock_from_url.return_value = mock_redis

        # Sem canais vinculados -> não publica
        self.assertFalse(publicar_evento_status_pedido(self.pedido))
        mock_redis.rpush.assert_not_called()

        # Com canal vinculado -> publica na fila
        CanalCliente.objects.create(
            cliente=self.cliente,
            canal=CanalCliente.Canal.TELEGRAM,
            identificador='987654',
        )
        self.assertTrue(publicar_evento_status_pedido(self.pedido))
        mock_redis.rpush.assert_called_once()
        fila, payload_str = mock_redis.rpush.call_args[0]
        self.assertEqual(fila, 'unifood:eventos:pedidos')
        payload = json.loads(payload_str)
        self.assertEqual(payload['codigo_retirada'], 'B202')
        self.assertEqual(payload['canais'][0]['canal'], 'telegram')

    @override_settings(REDIS_URL='redis://redis:6379/0')
    @patch(
        'clientes.services.eventos.redis.Redis.from_url',
        side_effect=redis.ConnectionError('redis offline'),
    )
    def test_publicar_evento_trata_redis_offline_sem_quebrar(self, _mock_from_url):
        self.assertFalse(publicar_evento({'evento': 'pedido.status_alterado'}))
