from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from cantina.models import Categoria, EstoqueDiario, Produto
from clientes.models import Cliente, ItemPedido, Pagamento, Pedido


class PaginacaoEHumanizeViewsTests(TestCase):
    def setUp(self):
        self.funcionario = User.objects.create_user(
            username='staff_pag',
            password='senha123',
            is_staff=True,
        )
        self.client.force_login(self.funcionario)
        self.categoria = Categoria.objects.create(nome='Salgados')
        self.cliente = Cliente.objects.create(
            nome='Maria Oliveira',
            cpf='529.982.247-25',
            email='maria@univasf.edu.br',
        )

        self.produtos = []
        for idx in range(1, 16):
            prod = Produto.objects.create(
                categoria=self.categoria,
                nome=f'Produto {idx:02d}',
                preco=Decimal('1250.50') if idx == 1 else Decimal('5.00'),
            )
            self.produtos.append(prod)
            EstoqueDiario.objects.create(
                produto=prod,
                quantidade=1500 if idx == 1 else 20,
            )
            pedido = Pedido.objects.create(
                cliente=self.cliente,
                status='recebido',
                codigo_retirada=f'P{idx:03d}',
            )
            ItemPedido.objects.create(pedido=pedido, produto=prod, quantidade=1)
            Pagamento.objects.create(pedido=pedido, status='confirmado', metodo='PIX')

    def test_paginacao_em_produtos_estoque_e_pagamentos(self):
        for nome_rota in ('produtos', 'estoque_diario', 'pagamento'):
            url = reverse(nome_rota)

            resp_p1 = self.client.get(url)
            self.assertEqual(resp_p1.status_code, 200)
            self.assertEqual(len(resp_p1.context['page_obj']), 10)
            self.assertEqual(resp_p1.context['page_obj'].paginator.num_pages, 2)
            self.assertContains(resp_p1, 'Mostrando 1–10 de 15 registros')
            self.assertContains(resp_p1, 'Página 1 de 2')

            resp_p2 = self.client.get(f'{url}?page=2')
            self.assertEqual(resp_p2.status_code, 200)
            self.assertEqual(len(resp_p2.context['page_obj']), 5)
            self.assertContains(resp_p2, 'Página 2 de 2')

            resp_invalida = self.client.get(f'{url}?page=abc')
            self.assertEqual(resp_invalida.status_code, 200)
            self.assertEqual(resp_invalida.context['page_obj'].number, 1)

            resp_fora_limite = self.client.get(f'{url}?page=999')
            self.assertEqual(resp_fora_limite.status_code, 200)
            self.assertEqual(resp_fora_limite.context['page_obj'].number, 2)

    def test_humanize_renderiza_formatos_pt_br_nas_views(self):
        resp_home = self.client.get(reverse('home'))
        self.assertEqual(resp_home.status_code, 200)
        self.assertContains(resp_home, 'R$ 1.250,50')

        resp_estoque = self.client.get(reverse('estoque_diario'))
        self.assertEqual(resp_estoque.status_code, 200)
        self.assertContains(resp_estoque, '1.500')
        self.assertContains(resp_estoque, 'Hoje')

        resp_pagamento = self.client.get(f"{reverse('pagamento')}?page=2")
        self.assertEqual(resp_pagamento.status_code, 200)
        self.assertContains(resp_pagamento, 'R$ 1.250,50')
