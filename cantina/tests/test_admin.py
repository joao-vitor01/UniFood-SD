from decimal import Decimal

from django.contrib import admin
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from cantina.models import Categoria, EstoqueDiario, Produto
from clientes.models import CanalCliente, Cliente, ItemPedido, Pagamento, Pedido


@override_settings(
    STATICFILES_STORAGE='django.contrib.staticfiles.storage.StaticFilesStorage'
)
class AdminCustomizacaoTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_superuser(
            username='admin_teste',
            email='admin@unifood.local',
            password='senha123',
        )
        self.categoria = Categoria.objects.create(nome='Bebidas')
        self.produto = Produto.objects.create(
            categoria=self.categoria,
            nome='Café Coado',
            preco=Decimal('3.00'),
        )
        self.cliente = Cliente.objects.create(
            nome='Carlos Silva',
            cpf='529.982.247-25',
            email='carlos@univasf.edu.br',
        )
        self.pedido = Pedido.objects.create(
            cliente=self.cliente,
            status='recebido',
            codigo_retirada='B201',
        )
        ItemPedido.objects.create(pedido=self.pedido, produto=self.produto, quantidade=2)
        Pagamento.objects.create(pedido=self.pedido, status='pendente', metodo='PIX')

    def test_modelos_registrados_com_fieldsets_e_inlines(self):
        self.assertEqual(admin.site.site_header, 'UniFood — Administração da Cantina')
        modelos_com_fieldsets = (
            Categoria,
            Produto,
            EstoqueDiario,
            Cliente,
            CanalCliente,
            Pedido,
            Pagamento,
        )
        for modelo in modelos_com_fieldsets:
            model_admin = admin.site._registry[modelo]
            self.assertTrue(
                model_admin.fieldsets,
                f'{modelo.__name__}Admin deve definir fieldsets.',
            )

        self.assertTrue(admin.site._registry[Produto].inlines)
        self.assertTrue(admin.site._registry[Cliente].inlines)
        self.assertEqual(len(admin.site._registry[Pedido].inlines), 2)

    def test_superuser_acessa_changelist_e_edicao_no_admin(self):
        self.client.force_login(self.admin_user)

        for rota in (
            reverse('admin:cantina_produto_changelist'),
            reverse('admin:cantina_produto_change', args=[self.produto.id]),
            reverse('admin:clientes_pedido_changelist'),
            reverse('admin:clientes_pedido_change', args=[self.pedido.id]),
        ):
            response = self.client.get(rota)
            self.assertEqual(response.status_code, 200)

        pedido_page = self.client.get(reverse('admin:clientes_pedido_changelist'))
        self.assertContains(pedido_page, 'R$ 6,00')
