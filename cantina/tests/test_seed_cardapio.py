from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from cantina.models import Categoria, EstoqueDiario, Produto
from clientes.models import Cliente, Pedido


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
