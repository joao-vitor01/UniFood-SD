from decimal import Decimal

from django.test import TestCase

from cantina.models import Categoria, EstoqueDiario, Produto
from clientes.models import Cliente, Pagamento, Pedido
from clientes.services import (
    ErroPedido,
    EstoqueInsuficienteError,
    TransicaoStatusInvalidaError,
    avancar_status_pedido,
    criar_pedido,
    listar_produtos_disponiveis,
)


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
