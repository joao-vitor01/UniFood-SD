import redis

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase

from clientes.models import CanalCliente, Cliente


class ClientesDomainModelTests(TestCase):
    def setUp(self):
        self.cliente = Cliente.objects.create(
            nome='Ana Souza',
            cpf='529.982.247-25',
            email='ana@univasf.edu.br',
        )
        self.outro_cliente = Cliente.objects.create(
            nome='Carlos Lima',
            cpf='111.444.777-35',
            email='carlos@univasf.edu.br',
        )

    def test_cliente_cpf_validator_aceita_valido_e_rejeita_invalido(self):
        self.cliente.full_clean()

        invalido = Cliente(
            nome='Teste Invalido',
            cpf='111.111.111-11',
            email='invalido@univasf.edu.br',
        )
        with self.assertRaises(ValidationError):
            invalido.full_clean()

    def test_canal_cliente_suporta_multiplos_canais_e_unicidade_por_par(self):
        CanalCliente.objects.create(
            cliente=self.cliente,
            canal=CanalCliente.Canal.TELEGRAM,
            identificador='123456',
        )
        CanalCliente.objects.create(
            cliente=self.cliente,
            canal=CanalCliente.Canal.WHATSAPP,
            identificador='123456',
        )
        self.assertEqual(self.cliente.canais.count(), 2)

        with self.assertRaises(IntegrityError):
            CanalCliente.objects.create(
                cliente=self.outro_cliente,
                canal=CanalCliente.Canal.TELEGRAM,
                identificador='123456',
            )

    def test_configuracao_api_e_redis_disponivel(self):
        self.assertTrue(bool(settings.UNIFOOD_API_KEY))
        self.assertTrue(hasattr(settings, 'REDIS_URL'))
        self.assertTrue(bool(settings.REDIS_EVENT_QUEUE))
        self.assertTrue(callable(redis.Redis.from_url))
