from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from cantina.forms import CategoriaForm
from cantina.models import Categoria, EstoqueDiario, Produto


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
