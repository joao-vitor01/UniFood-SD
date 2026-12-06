from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from cantina.models import Categoria, EstoqueDiario, Produto
from clientes.models import Cliente, ItemPedido, Pagamento, Pedido


class MeusPedidosTests(TestCase):
    """Tela "Meus Pedidos": o cliente logado vê o histórico dos próprios pedidos."""

    def setUp(self):
        categoria = Categoria.objects.create(nome='Salgados')
        self.coxinha = Produto.objects.create(categoria=categoria, nome='Coxinha', preco=Decimal('6.00'))
        EstoqueDiario.objects.create(produto=self.coxinha, quantidade=50)

        self.ana = self._criar_cliente('ana', 'Ana Souza', '529.982.247-25')
        self.beto = self._criar_cliente('beto', 'Beto Lima', '111.444.777-35')

    def _criar_cliente(self, username, nome, cpf):
        user = User.objects.create_user(username, f'{username}@univasf.edu.br', 'SenhaSegura#2026')
        return Cliente.objects.create(nome=nome, cpf=cpf, email=user.email, user=user)

    def _criar_pedido(self, cliente, codigo, quantidade=1, status='recebido'):
        pedido = Pedido.objects.create(cliente=cliente, codigo_retirada=codigo, status=status)
        ItemPedido.objects.create(pedido=pedido, produto=self.coxinha, quantidade=quantidade)
        Pagamento.objects.create(pedido=pedido)
        return pedido

    def _entrar_como(self, username):
        self.client.login(username=username, password='SenhaSegura#2026')

    def test_exige_login(self):
        resp = self.client.get(reverse('meus_pedidos'))
        self.assertRedirects(
            resp,
            f"{reverse('login')}?next={reverse('meus_pedidos')}",
            fetch_redirect_response=False,
        )

    def test_mostra_codigo_status_itens_total_e_pagamento(self):
        self._criar_pedido(self.ana, 'A111', quantidade=3, status='preparo')
        self._entrar_como('ana')

        resp = self.client.get(reverse('meus_pedidos'))

        self.assertContains(resp, 'A111')
        self.assertContains(resp, 'Em Preparo')
        self.assertContains(resp, '3x Coxinha')
        self.assertContains(resp, '18,00')  # 3 x 6,00
        self.assertContains(resp, 'Pagamento pendente')

    def test_nao_mostra_pedidos_de_outros_clientes(self):
        self._criar_pedido(self.ana, 'A111')
        self._criar_pedido(self.beto, 'B222')
        self._entrar_como('ana')

        resp = self.client.get(reverse('meus_pedidos'))

        self.assertContains(resp, 'A111')
        self.assertNotContains(resp, 'B222')

    def test_pedido_mais_novo_aparece_primeiro(self):
        self._criar_pedido(self.ana, 'ANTIGO')
        self._criar_pedido(self.ana, 'NOVO')
        self._entrar_como('ana')

        conteudo = self.client.get(reverse('meus_pedidos')).content.decode()

        self.assertLess(conteudo.index('NOVO'), conteudo.index('ANTIGO'))

    def test_pedido_pronto_mostra_dica_de_retirada(self):
        self._criar_pedido(self.ana, 'P999', status='pronto')
        self._entrar_como('ana')

        resp = self.client.get(reverse('meus_pedidos'))

        self.assertContains(resp, 'Retire no balcão')

    def test_sem_pedidos_mostra_mensagem_e_link_para_o_cardapio(self):
        self._entrar_como('ana')

        resp = self.client.get(reverse('meus_pedidos'))

        self.assertContains(resp, 'ainda não fez nenhum pedido')
        self.assertContains(resp, reverse('cardapio_cliente'))

    def test_lista_e_dividida_em_paginas(self):
        for numero in range(7):  # 7 pedidos, 5 por página
            self._criar_pedido(self.ana, f'COD{numero}')
        self._entrar_como('ana')

        pagina_1 = self.client.get(reverse('meus_pedidos'))
        pagina_2 = self.client.get(reverse('meus_pedidos'), {'page': 2})

        self.assertEqual(len(pagina_1.context['pedidos']), 5)
        self.assertEqual(len(pagina_2.context['pedidos']), 2)

    def test_conta_de_funcionario_volta_para_a_pagina_inicial(self):
        User.objects.create_user('func', 'func@unifood.local', 'SenhaSegura#2026', is_staff=True)
        self._entrar_como('func')

        resp = self.client.get(reverse('meus_pedidos'))

        self.assertRedirects(resp, reverse('home'), fetch_redirect_response=False)

    def test_menu_lateral_tem_link_para_meus_pedidos(self):
        self._entrar_como('ana')

        resp = self.client.get(reverse('cardapio_cliente'))

        self.assertContains(resp, f'href="{reverse("meus_pedidos")}"')

    def test_ao_finalizar_o_pedido_o_cliente_vai_para_meus_pedidos(self):
        self._entrar_como('ana')
        self.client.post(reverse('carrinho_adicionar', args=[self.coxinha.pk]))

        resp = self.client.post(reverse('carrinho_finalizar'))

        self.assertRedirects(resp, reverse('meus_pedidos'))
