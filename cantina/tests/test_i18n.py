from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse


class InternacionalizacaoTests(TestCase):
    """Garante alternância de idioma (PT-BR / EN) via Django i18n."""

    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='operador_i18n',
            password='senha-segura-123',
            is_staff=True,
        )

    def test_idioma_padrao_renderiza_portugues(self):
        resp_login = self.client.get(reverse('login'))
        self.assertEqual(resp_login.status_code, 200)
        self.assertContains(resp_login, 'Entrar no UniFood')
        self.assertContains(resp_login, 'Esqueci minha senha')

        resp_cardapio = self.client.get(reverse('cardapio_cliente'))
        self.assertEqual(resp_cardapio.status_code, 200)
        self.assertContains(resp_cardapio, 'Faça seu pedido')

    def test_set_language_alterna_para_ingles_e_volta_para_portugues(self):
        # Ativa inglês via endpoint oficial do Django i18n
        resp_en = self.client.post(
            reverse('set_language'),
            {'language': 'en', 'next': reverse('login')},
        )
        self.assertEqual(resp_en.status_code, 302)

        resp_login_en = self.client.get(reverse('login'))
        self.assertContains(resp_login_en, 'Sign in to UniFood')
        self.assertContains(resp_login_en, 'Forgot password')

        resp_cardapio_en = self.client.get(reverse('cardapio_cliente'))
        self.assertContains(resp_cardapio_en, 'Place your order')
        self.assertContains(resp_cardapio_en, 'My Orders')

        resp_carrinho_en = self.client.get(reverse('carrinho'))
        self.assertContains(resp_carrinho_en, 'Your cart is empty.')

        # Operador também vê o painel Kanban traduzido em inglês
        self.client.force_login(self.staff_user)
        resp_home_en = self.client.get(reverse('home'))
        self.assertContains(resp_home_en, 'Order queue')
        self.assertContains(resp_home_en, 'Daily Stock')

        # Volta para português e valida tanto o painel da cantina quanto o cardápio público
        resp_pt = self.client.post(
            reverse('set_language'),
            {'language': 'pt-br', 'next': reverse('home')},
        )
        self.assertEqual(resp_pt.status_code, 302)

        resp_home_pt = self.client.get(reverse('home'))
        self.assertContains(resp_home_pt, 'Fila de pedidos')
        self.assertContains(resp_home_pt, 'Estoque Diário')

        self.client.logout()
        resp_cardapio_pt = self.client.get(reverse('cardapio_cliente'))
        self.assertContains(resp_cardapio_pt, 'Faça seu pedido')
        self.assertContains(resp_cardapio_pt, 'Meus Pedidos')
