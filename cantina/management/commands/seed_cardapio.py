from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from cantina.models import Categoria, EstoqueDiario, Produto
from cantina.seed_data import CARDAPIO_REAL


class Command(BaseCommand):
    help = (
        'Popula de forma idempotente o cardápio inicial (categorias, produtos e estoque padrão) '
        'sem apagar ou sobrescrever registros existentes.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--estoque-padrao',
            type=int,
            default=30,
            help='Quantidade inicial de estoque para produtos sem registro de estoque (padrão: 30).',
        )

    @transaction.atomic
    def handle(self, *args, **options):
        estoque_padrao = options['estoque_padrao']
        if estoque_padrao < 0:
            raise CommandError('--estoque-padrao deve ser maior ou igual a zero.')

        categorias_criadas = 0
        produtos_criados = 0
        estoques_criados = 0

        for nome_categoria, itens in CARDAPIO_REAL.items():
            categoria, cat_criada = Categoria.objects.get_or_create(nome=nome_categoria)
            if cat_criada:
                categorias_criadas += 1

            for nome_produto, preco_produto in itens:
                produto, prod_criado = Produto.objects.get_or_create(
                    categoria=categoria,
                    nome=nome_produto,
                    defaults={'preco': Decimal(str(preco_produto))},
                )
                if prod_criado:
                    produtos_criados += 1

                if not EstoqueDiario.objects.filter(produto=produto).exists():
                    EstoqueDiario.objects.create(
                        produto=produto,
                        quantidade=estoque_padrao,
                    )
                    estoques_criados += 1

        self.stdout.write(
            self.style.SUCCESS(
                f'Cardápio sincronizado: {categorias_criadas} categoria(s), '
                f'{produtos_criados} produto(s) e {estoques_criados} estoque(s) inicial(is) criado(s).'
            )
        )
