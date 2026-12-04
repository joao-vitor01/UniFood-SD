from decimal import Decimal
from unittest.mock import patch
import redis

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from cantina.models import Categoria, Produto
from clientes.models import CanalCliente, Cliente, ItemPedido, Pagamento, Pedido


class KanbanEventoViewTests(TestCase):
    def setUp(self):
        self.funcionario = User.objects.create_user(
            username='operador',
            password='senha123',
            is_staff=True,
        )
        self.aluno = User.objects.create_user(
            username='aluno',
            password='senha123',
            is_staff=False,
        )
        self.categoria = Categoria.objects.create(nome='Salgados')
        self.produto = Produto.objects.create(
            categoria=self.categoria,
            nome='Coxinha',
            preco=Decimal('7.50'),
        )
        self.cliente = Cliente.objects.create(
            user=self.aluno,
            nome='Ana Souza',
            cpf='529.982.247-25',
            email='ana@univasf.edu.br',
        )
        CanalCliente.objects.create(
            cliente=self.cliente,
            canal=CanalCliente.Canal.TELEGRAM,
            identificador='123456',
        )
        self.pedido = Pedido.objects.create(
            cliente=self.cliente,
            status='recebido',
            codigo_retirada='A101',
        )
        ItemPedido.objects.create(pedido=self.pedido, produto=self.produto, quantidade=1)
        Pagamento.objects.create(pedido=self.pedido, status='pendente', metodo='PIX')

    @patch('cantina.views.publicar_evento_status_pedido')
    def test_funcionario_avanca_kanban_e_publica_eventos(self, mock_publicar):
        self.client.force_login(self.funcionario)
        url = reverse('avancar_status_pedido', args=[self.pedido.id])

        for esperado in ('preparo', 'pronto', 'entregue'):
            response = self.client.get(url)
            self.assertRedirects(response, reverse('home'))
            self.pedido.refresh_from_db()
            self.assertEqual(self.pedido.status, esperado)

        # Clicar em pedido já entregue não publica evento duplicado
        self.client.get(url)
        self.assertEqual(mock_publicar.call_count, 3)

    @patch('cantina.views.publicar_evento_status_pedido')
    def test_aluno_nao_pode_avancar_status_no_kanban(self, mock_publicar):
        self.client.force_login(self.aluno)
        url = reverse('avancar_status_pedido', args=[self.pedido.id])

        response = self.client.get(url)
        self.assertRedirects(response, reverse('cardapio_cliente'))
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.status, 'recebido')
        mock_publicar.assert_not_called()

    @override_settings(REDIS_URL='redis://redis:6379/0')
    @patch(
        'clientes.services.eventos.redis.Redis.from_url',
        side_effect=redis.ConnectionError('redis offline'),
    )
    def test_kanban_continua_funcionando_se_redis_estiver_offline(self, _mock_redis):
        self.client.force_login(self.funcionario)
        url = reverse('avancar_status_pedido', args=[self.pedido.id])

        response = self.client.get(url)
        self.assertRedirects(response, reverse('home'))
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.status, 'preparo')
