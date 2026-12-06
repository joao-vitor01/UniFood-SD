from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from cantina.models import Categoria, EstoqueDiario, Produto


class GestaoCantinaEPermissoesTests(TestCase):
    def setUp(self):
        self.operador = User.objects.create_user(
            username='op_cantina',
            password='SenhaSegura#2026',
            is_staff=True,
        )
        self.aluno = User.objects.create_user(
            username='aluno_comum',
            password='SenhaSegura#2026',
            is_staff=False,
        )
        self.categoria = Categoria.objects.create(nome='Salgados')
        self.produto = Produto.objects.create(
            categoria=self.categoria,
            nome='Coxinha',
            preco=Decimal('7.50'),
        )
        self.estoque = EstoqueDiario.objects.create(produto=self.produto, quantidade=20)

    def test_aluno_e_bloqueado_em_todas_as_views_operacionais_da_cantina(self):
        self.client.force_login(self.aluno)
        rotas_get = (
            reverse('home'),
            reverse('produtos'),
            reverse('nova_categoria'),
            reverse('novo_produto'),
            reverse('estoque_diario'),
            reverse('pagamento'),
        )
        for url in rotas_get:
            resp = self.client.get(url)
            self.assertRedirects(resp, reverse('cardapio_cliente'))

        resp_post_estoque = self.client.post(
            reverse('atualizar_estoque', args=[self.estoque.id]),
            {'quantidade': '99'},
        )
        self.assertRedirects(resp_post_estoque, reverse('cardapio_cliente'))
        self.estoque.refresh_from_db()
        self.assertEqual(self.estoque.quantidade, 20)

    def test_operador_cadastra_novo_produto_com_estoque_inicial_e_navega_sem_links_mortos(self):
        self.client.force_login(self.operador)

        resp_produtos = self.client.get(reverse('produtos'))
        self.assertEqual(resp_produtos.status_code, 200)
        self.assertContains(resp_produtos, reverse('novo_produto'))
        self.assertContains(resp_produtos, reverse('estoque_diario'))
        self.assertContains(resp_produtos, reverse('pagamento'))
        self.assertNotContains(resp_produtos, 'href="#"')

        resp_post = self.client.post(
            reverse('novo_produto'),
            {
                'nome': 'Kibe Assado',
                'categoria': self.categoria.id,
                'preco': '8.25',
                'estoque_inicial': '15',
            },
            follow=True,
        )
        self.assertEqual(resp_post.status_code, 200)
        self.assertContains(resp_post, 'Kibe Assado')
        novo = Produto.objects.get(nome='Kibe Assado')
        self.assertEqual(novo.preco, Decimal('8.25'))
        self.assertEqual(EstoqueDiario.objects.get(produto=novo).quantidade, 15)

    def test_operador_atualiza_estoque_e_rejeita_valores_negativos(self):
        self.client.force_login(self.operador)
        url = reverse('atualizar_estoque', args=[self.estoque.id])

        resp_ok = self.client.post(url, {'quantidade': '45'}, follow=True)
        self.assertEqual(resp_ok.status_code, 200)
        self.estoque.refresh_from_db()
        self.assertEqual(self.estoque.quantidade, 45)
        self.assertContains(resp_ok, 'atualizado para 45 un.')

        resp_neg = self.client.post(url, {'quantidade': '-3'}, follow=True)
        self.assertEqual(resp_neg.status_code, 200)
        self.estoque.refresh_from_db()
        self.assertEqual(self.estoque.quantidade, 45)
        self.assertContains(resp_neg, 'não pode ser negativa')
