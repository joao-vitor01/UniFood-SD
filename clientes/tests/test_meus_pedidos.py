from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from cantina.models import Categoria, Produto
from clientes.models import Cliente, ItemPedido, Pagamento, Pedido


class MeusPedidosViewTests(TestCase):
    def setUp(self):
        self.categoria = Categoria.objects.create(nome='Salgados')
        self.produto = Produto.objects.create(
            categoria=self.categoria,
            nome='Empada',
            preco=Decimal('6.50'),
        )
        self.user_ana = User.objects.create_user('ana_hist', 'ana@univasf.edu.br', 'SenhaSegura#2026')
        self.cliente_ana = Cliente.objects.create(
            nome='Ana Souza',
            cpf='529.982.247-25',
            email='ana@univasf.edu.br',
            user=self.user_ana,
        )
        self.user_bruno = User.objects.create_user('bruno_hist', 'bruno@univasf.edu.br', 'SenhaSegura#2026')
        self.cliente_bruno = Cliente.objects.create(
            nome='Bruno Lima',
            cpf='111.444.777-35',
            email='bruno@univasf.edu.br',
            user=self.user_bruno,
        )

        for idx in range(1, 13):
            pedido = Pedido.objects.create(
                cliente=self.cliente_ana,
                status='recebido',
                codigo_retirada=f'A{idx:03d}',
            )
            ItemPedido.objects.create(pedido=pedido, produto=self.produto, quantidade=1)
            Pagamento.objects.create(pedido=pedido, status='pendente', metodo='PIX')

        pedido_bruno = Pedido.objects.create(
            cliente=self.cliente_bruno,
            status='pronto',
            codigo_retirada='B999',
        )
        ItemPedido.objects.create(pedido=pedido_bruno, produto=self.produto, quantidade=1)
        Pagamento.objects.create(pedido=pedido_bruno, status='confirmado', metodo='Balcão')

    def test_meus_pedidos_exige_login(self):
        resp = self.client.get(reverse('meus_pedidos'))
        self.assertRedirects(resp, f"{reverse('login')}?next={reverse('meus_pedidos')}")

    def test_meus_pedidos_lista_com_paginacao_apenas_do_proprio_cliente(self):
        self.client.force_login(self.user_ana)

        resp_p1 = self.client.get(reverse('meus_pedidos'))
        self.assertEqual(resp_p1.status_code, 200)
        self.assertEqual(len(resp_p1.context['page_obj']), 10)
        self.assertContains(resp_p1, 'Mostrando 1–10 de 12 registros')
        self.assertContains(resp_p1, 'Página 1 de 2')
        self.assertNotContains(resp_p1, 'B999')

        resp_p2 = self.client.get(f"{reverse('meus_pedidos')}?page=2")
        self.assertEqual(resp_p2.status_code, 200)
        self.assertEqual(len(resp_p2.context['page_obj']), 2)
        self.assertContains(resp_p2, 'Página 2 de 2')
