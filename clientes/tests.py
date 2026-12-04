from decimal import Decimal
import json
from unittest.mock import MagicMock, patch
import redis

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase, override_settings

from cantina.models import Categoria, EstoqueDiario, Produto
from clientes.models import CanalCliente, Cliente, ItemPedido, Pagamento, Pedido
from clientes.services import (
    ErroPedido,
    EstoqueInsuficienteError,
    TransicaoStatusInvalidaError,
    avancar_status_pedido,
    criar_pedido,
    listar_produtos_disponiveis,
    montar_evento_status_pedido,
    publicar_evento,
    publicar_evento_status_pedido,
)


class ClientesDomainModelTests(TestCase):
    def setUp(self):
        self.cliente = Cliente.objects.create(
            nome='Ana Souza',
            cpf='529.982.247-25',
            email='ana@univasf.edu.br',
        )
        self.outro_cliente = Cliente.objects.create(
            nome='Carlos Lima',
            cpf='111.444.777-35',
            email='carlos@univasf.edu.br',
        )

    def test_cliente_cpf_validator_aceita_valido_e_rejeita_invalido(self):
        self.cliente.full_clean()

        invalido = Cliente(
            nome='Teste Invalido',
            cpf='111.111.111-11',
            email='invalido@univasf.edu.br',
        )
        with self.assertRaises(ValidationError):
            invalido.full_clean()

    def test_canal_cliente_suporta_multiplos_canais_e_unicidade_por_par(self):
        CanalCliente.objects.create(
            cliente=self.cliente,
            canal=CanalCliente.Canal.TELEGRAM,
            identificador='123456',
        )
        CanalCliente.objects.create(
            cliente=self.cliente,
            canal=CanalCliente.Canal.WHATSAPP,
            identificador='123456',
        )
        self.assertEqual(self.cliente.canais.count(), 2)

        with self.assertRaises(IntegrityError):
            CanalCliente.objects.create(
                cliente=self.outro_cliente,
                canal=CanalCliente.Canal.TELEGRAM,
                identificador='123456',
            )

    def test_configuracao_api_e_redis_disponivel(self):
        self.assertTrue(bool(settings.UNIFOOD_API_KEY))
        self.assertTrue(hasattr(settings, 'REDIS_URL'))
        self.assertTrue(bool(settings.REDIS_EVENT_QUEUE))
        self.assertTrue(callable(redis.Redis.from_url))


class PedidosServiceTests(TestCase):
    def setUp(self):
        self.categoria = Categoria.objects.create(nome='Lanches')
        self.coxinha = Produto.objects.create(
            categoria=self.categoria,
            nome='Coxinha',
            preco=Decimal('6.00'),
        )
        self.suco = Produto.objects.create(
            categoria=self.categoria,
            nome='Suco',
            preco=Decimal('4.50'),
        )
        self.esgotado = Produto.objects.create(
            categoria=self.categoria,
            nome='Pastel Esgotado',
            preco=Decimal('5.00'),
        )
        self.estoque_coxinha = EstoqueDiario.objects.create(produto=self.coxinha, quantidade=5)
        self.estoque_suco = EstoqueDiario.objects.create(produto=self.suco, quantidade=2)
        EstoqueDiario.objects.create(produto=self.esgotado, quantidade=0)
        self.cliente = Cliente.objects.create(
            nome='Beatriz Lima',
            cpf='390.533.447-05',
            email='beatriz@univasf.edu.br',
        )

    def test_listar_produtos_disponiveis_filtra_estoque_positivo(self):
        disponiveis = listar_produtos_disponiveis(categoria_id=self.categoria.id)
        nomes = [produto.nome for produto, _qtd in disponiveis]
        self.assertEqual(nomes, ['Coxinha', 'Suco'])

    def test_criar_pedido_desconta_estoque_e_cria_pagamento(self):
        pedido = criar_pedido(
            self.cliente,
            [(self.coxinha.id, 2), (self.suco.id, 1), (self.coxinha.id, 1)],
        )

        self.assertEqual(pedido.status, 'recebido')
        self.assertTrue(pedido.codigo_retirada)
        self.assertEqual(pedido.total, Decimal('22.50'))
        self.assertEqual(pedido.itens.count(), 2)
        self.assertEqual(pedido.pagamento.status, 'pendente')
        self.assertEqual(pedido.pagamento.metodo, 'PIX')

        self.estoque_coxinha.refresh_from_db()
        self.estoque_suco.refresh_from_db()
        self.assertEqual(self.estoque_coxinha.quantidade, 2)
        self.assertEqual(self.estoque_suco.quantidade, 1)

    def test_criar_pedido_estoque_insuficiente_faz_rollback(self):
        with self.assertRaises(EstoqueInsuficienteError):
            criar_pedido(self.cliente, [(self.coxinha.id, 2), (self.suco.id, 3)])

        self.assertEqual(Pedido.objects.count(), 0)
        self.assertEqual(Pagamento.objects.count(), 0)
        self.estoque_coxinha.refresh_from_db()
        self.estoque_suco.refresh_from_db()
        self.assertEqual(self.estoque_coxinha.quantidade, 5)
        self.assertEqual(self.estoque_suco.quantidade, 2)

    def test_criar_pedido_invalido_lanca_erro(self):
        with self.assertRaises(ErroPedido):
            criar_pedido(self.cliente, [])
        with self.assertRaises(ErroPedido):
            criar_pedido(self.cliente, [(self.coxinha.id, 0)])

    def test_avancar_status_pedido_fluxo_completo_e_transicao_invalida(self):
        pedido = criar_pedido(self.cliente, [(self.coxinha.id, 1)])

        avancar_status_pedido(pedido)
        self.assertEqual(pedido.status, 'preparo')
        avancar_status_pedido(pedido)
        self.assertEqual(pedido.status, 'pronto')
        avancar_status_pedido(pedido)
        self.assertEqual(pedido.status, 'entregue')
        avancar_status_pedido(pedido)
        self.assertEqual(pedido.status, 'entregue')

        with self.assertRaises(TransicaoStatusInvalidaError):
            avancar_status_pedido(pedido, 'pronto')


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

