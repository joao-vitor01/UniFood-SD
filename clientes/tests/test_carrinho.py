from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from cantina.models import Categoria, EstoqueDiario, Produto
from clientes.models import Cliente, ItemPedido, Pedido


class CarrinhoEFechamentoPedidoTests(TestCase):
    """Fluxo do cliente: cardápio público -> carrinho (sessão) -> login -> fechamento."""

    def setUp(self):
        self.categoria = Categoria.objects.create(nome='Salgados')
        self.coxinha = Produto.objects.create(
            categoria=self.categoria, nome='Coxinha', preco=Decimal('6.00'),
        )
        self.suco = Produto.objects.create(
            categoria=self.categoria, nome='Suco', preco=Decimal('4.50'),
        )
        self.esgotado = Produto.objects.create(
            categoria=self.categoria, nome='Pastel Esgotado', preco=Decimal('5.00'),
        )
        self.estoque_coxinha = EstoqueDiario.objects.create(produto=self.coxinha, quantidade=3)
        EstoqueDiario.objects.create(produto=self.suco, quantidade=10)
        EstoqueDiario.objects.create(produto=self.esgotado, quantidade=0)

        self.user = User.objects.create_user('ana', 'ana@univasf.edu.br', 'SenhaSegura#2026')
        self.cliente = Cliente.objects.create(
            nome='Ana Souza', cpf='529.982.247-25', email='ana@univasf.edu.br', user=self.user,
        )

    def _adicionar(self, produto, vezes=1):
        for _ in range(vezes):
            self.client.post(reverse('carrinho_adicionar', args=[produto.pk]))

    # --- cardápio público ---

    def test_cardapio_e_publico_e_marca_produto_esgotado(self):
        resp = self.client.get(reverse('cardapio_cliente'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Coxinha')
        self.assertContains(resp, 'Esgotado')
        # só os produtos com estoque têm botão de adicionar
        self.assertContains(resp, reverse('carrinho_adicionar', args=[self.coxinha.pk]))
        self.assertNotContains(resp, reverse('carrinho_adicionar', args=[self.esgotado.pk]))

    # --- carrinho na sessão (visitante anônimo) ---

    def test_visitante_anonimo_adiciona_ao_carrinho_pela_sessao(self):
        self._adicionar(self.coxinha, 2)
        self.assertEqual(self.client.session['carrinho'], {str(self.coxinha.pk): 2})

        resp = self.client.get(reverse('carrinho'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Coxinha')
        self.assertContains(resp, '12,00')  # 2 x 6,00

    def test_adicionar_respeita_o_limite_do_estoque(self):
        self._adicionar(self.coxinha, 5)  # estoque = 3
        self.assertEqual(self.client.session['carrinho'], {str(self.coxinha.pk): 3})

    def test_nao_adiciona_produto_esgotado(self):
        self._adicionar(self.esgotado)
        self.assertEqual(self.client.session.get('carrinho', {}), {})

    def test_atualizar_mais_menos_e_remover(self):
        self._adicionar(self.suco)
        url = reverse('carrinho_atualizar', args=[self.suco.pk])

        self.client.post(url, {'acao': 'mais'})
        self.assertEqual(self.client.session['carrinho'][str(self.suco.pk)], 2)

        self.client.post(url, {'acao': 'menos'})
        self.assertEqual(self.client.session['carrinho'][str(self.suco.pk)], 1)

        self.client.post(url, {'acao': 'menos'})  # chegou a zero: sai do carrinho
        self.assertNotIn(str(self.suco.pk), self.client.session['carrinho'])

        self._adicionar(self.suco)
        self.client.post(url, {'acao': 'remover'})
        self.assertEqual(self.client.session['carrinho'], {})

    def test_carrinho_vazio_mostra_aviso(self):
        resp = self.client.get(reverse('carrinho'))
        self.assertContains(resp, 'Seu carrinho está vazio')

    def test_endpoints_do_carrinho_so_aceitam_post(self):
        self.assertEqual(self.client.get(reverse('carrinho_adicionar', args=[self.coxinha.pk])).status_code, 405)
        self.assertEqual(self.client.get(reverse('carrinho_finalizar')).status_code, 405)

    def test_menu_mostra_quantidade_de_itens_no_carrinho(self):
        self._adicionar(self.coxinha, 2)
        self._adicionar(self.suco)
        resp = self.client.get(reverse('cardapio_cliente'))
        self.assertContains(resp, 'Carrinho (3)')

    # --- fechamento do pedido ---

    def test_finalizar_sem_login_redireciona_para_login_e_mantem_carrinho(self):
        self._adicionar(self.coxinha)
        resp = self.client.post(reverse('carrinho_finalizar'))
        self.assertRedirects(
            resp,
            f"{reverse('login')}?next={reverse('carrinho')}",
            fetch_redirect_response=False,
        )
        self.assertEqual(Pedido.objects.count(), 0)
        self.assertEqual(self.client.session['carrinho'], {str(self.coxinha.pk): 1})

    def test_carrinho_sobrevive_ao_login(self):
        self._adicionar(self.coxinha, 2)
        resp = self.client.post(
            reverse('login'),
            {'username': 'ana', 'password': 'SenhaSegura#2026', 'next': reverse('carrinho')},
        )
        self.assertRedirects(resp, reverse('carrinho'))
        self.assertEqual(self.client.session['carrinho'], {str(self.coxinha.pk): 2})

    def test_finalizar_logado_cria_pedido_desconta_estoque_e_limpa_carrinho(self):
        self.client.login(username='ana', password='SenhaSegura#2026')
        self._adicionar(self.coxinha, 2)
        self._adicionar(self.suco)

        resp = self.client.post(reverse('carrinho_finalizar'), follow=True)

        pedido = Pedido.objects.get()
        self.assertEqual(pedido.cliente, self.cliente)
        self.assertEqual(pedido.status, 'recebido')
        self.assertEqual(ItemPedido.objects.filter(pedido=pedido).count(), 2)
        self.assertEqual(pedido.pagamento.status, 'pendente')
        self.estoque_coxinha.refresh_from_db()
        self.assertEqual(self.estoque_coxinha.quantidade, 1)
        self.assertEqual(self.client.session.get('carrinho', {}), {})
        self.assertContains(resp, pedido.codigo_retirada)

    def test_finalizar_com_estoque_insuficiente_mantem_carrinho_e_nao_cria_pedido(self):
        self.client.login(username='ana', password='SenhaSegura#2026')
        self._adicionar(self.coxinha, 3)
        # outra pessoa leva as coxinhas antes do fechamento
        EstoqueDiario.objects.filter(produto=self.coxinha).update(quantidade=1)

        resp = self.client.post(reverse('carrinho_finalizar'), follow=True)

        self.assertEqual(Pedido.objects.count(), 0)
        self.assertEqual(self.client.session['carrinho'], {str(self.coxinha.pk): 3})
        self.assertContains(resp, 'Estoque insuficiente')

    def test_finalizar_com_carrinho_vazio_nao_cria_pedido(self):
        self.client.login(username='ana', password='SenhaSegura#2026')
        resp = self.client.post(reverse('carrinho_finalizar'), follow=True)
        self.assertEqual(Pedido.objects.count(), 0)
        self.assertContains(resp, 'carrinho está vazio')

    def test_conta_sem_perfil_de_cliente_nao_faz_pedido(self):
        User.objects.create_user('func', 'func@unifood.local', 'SenhaSegura#2026', is_staff=True)
        self.client.login(username='func', password='SenhaSegura#2026')
        self._adicionar(self.coxinha)

        resp = self.client.post(reverse('carrinho_finalizar'), follow=True)

        self.assertEqual(Pedido.objects.count(), 0)
        self.assertContains(resp, 'Apenas contas de cliente')
