from decimal import Decimal
from io import StringIO
from unittest.mock import patch
import redis

from django.contrib import admin
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from cantina.forms import CategoriaForm
from cantina.models import Categoria, EstoqueDiario, Produto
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


class ValidadoresCantinaTests(TestCase):
    def setUp(self):
        self.categoria = Categoria.objects.create(nome='Salgados')
        self.produto = Produto.objects.create(
            categoria=self.categoria,
            nome='Empada',
            preco=Decimal('6.50'),
        )

    def test_produto_rejeita_preco_zero_ou_negativo(self):
        for preco_invalido in (Decimal('0.00'), Decimal('-2.50')):
            produto = Produto(categoria=self.categoria, nome='Teste', preco=preco_invalido)
            with self.assertRaises(ValidationError):
                produto.full_clean()

        produto_valido = Produto(categoria=self.categoria, nome='Balinha', preco=Decimal('0.01'))
        produto_valido.full_clean()

    def test_estoque_rejeita_quantidade_negativa(self):
        estoque_invalido = EstoqueDiario(produto=self.produto, quantidade=-1)
        with self.assertRaises(ValidationError):
            estoque_invalido.full_clean()

        estoque_zerado = EstoqueDiario(produto=self.produto, quantidade=0)
        estoque_zerado.full_clean()

    def test_categoria_form_rejeita_numeros_com_mensagem_clara(self):
        form_invalido = CategoriaForm(data={'nome': 'Bebidas 2026'})
        self.assertFalse(form_invalido.is_valid())
        self.assertIn(
            'O nome da categoria não pode conter números.',
            form_invalido.errors['nome'],
        )

        form_valido = CategoriaForm(data={'nome': 'Bebidas Geladas'})
        self.assertTrue(form_valido.is_valid())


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


class SeedCardapioCommandTests(TestCase):
    def test_seed_cardapio_eh_idempotente_e_preserva_dados_existentes(self):
        out_1 = StringIO()
        call_command('seed_cardapio', stdout=out_1)

        self.assertEqual(Categoria.objects.count(), 4)
        self.assertEqual(Produto.objects.count(), 20)
        self.assertEqual(EstoqueDiario.objects.count(), 20)
        self.assertIn('4 categoria(s), 20 produto(s) e 20 estoque(s)', out_1.getvalue())

        # Altera preço de um produto e cria um pedido real antes de rodar novamente
        coxinha = Produto.objects.get(nome='Coxinha de Frango com Catupiry')
        coxinha.preco = Decimal('9.90')
        coxinha.save()

        cliente = Cliente.objects.create(
            nome='João Teste',
            cpf='529.982.247-25',
            email='joao@univasf.edu.br',
        )
        pedido = Pedido.objects.create(
            cliente=cliente,
            status='recebido',
            codigo_retirada='S001',
        )

        out_2 = StringIO()
        call_command('seed_cardapio', stdout=out_2)

        self.assertEqual(Categoria.objects.count(), 4)
        self.assertEqual(Produto.objects.count(), 20)
        self.assertEqual(EstoqueDiario.objects.count(), 20)
        self.assertIn('0 categoria(s), 0 produto(s) e 0 estoque(s)', out_2.getvalue())

        coxinha.refresh_from_db()
        self.assertEqual(coxinha.preco, Decimal('9.90'))
        self.assertTrue(Pedido.objects.filter(id=pedido.id).exists())

    def test_seed_cardapio_rejeita_estoque_negativo(self):
        with self.assertRaises(CommandError):
            call_command('seed_cardapio', estoque_padrao=-1)
