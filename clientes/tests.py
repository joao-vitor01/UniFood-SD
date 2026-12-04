from decimal import Decimal
import json
import re
from unittest.mock import MagicMock, patch
import redis

from django.conf import settings
from django.contrib.auth.models import User
from django.core import mail
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.urls import reverse

from cantina.models import Categoria, EstoqueDiario, Produto
from clientes.models import CanalCliente, Cliente, ItemPedido, Pagamento, Pedido
from clientes.services import (
    ErroPedido,
    EstoqueInsuficienteError,
    TransicaoStatusInvalidaError,
    avancar_status_pedido,
    criar_pedido,
    listar_produtos_disponiveis,
    montar_evento_status_pedido,
    publicar_evento,
    publicar_evento_status_pedido,
)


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


class PedidosServiceTests(TestCase):
    def setUp(self):
        self.categoria = Categoria.objects.create(nome='Lanches')
        self.coxinha = Produto.objects.create(
            categoria=self.categoria,
            nome='Coxinha',
            preco=Decimal('6.00'),
        )
        self.suco = Produto.objects.create(
            categoria=self.categoria,
            nome='Suco',
            preco=Decimal('4.50'),
        )
        self.esgotado = Produto.objects.create(
            categoria=self.categoria,
            nome='Pastel Esgotado',
            preco=Decimal('5.00'),
        )
        self.estoque_coxinha = EstoqueDiario.objects.create(produto=self.coxinha, quantidade=5)
        self.estoque_suco = EstoqueDiario.objects.create(produto=self.suco, quantidade=2)
        EstoqueDiario.objects.create(produto=self.esgotado, quantidade=0)
        self.cliente = Cliente.objects.create(
            nome='Beatriz Lima',
            cpf='390.533.447-05',
            email='beatriz@univasf.edu.br',
        )

    def test_listar_produtos_disponiveis_filtra_estoque_positivo(self):
        disponiveis = listar_produtos_disponiveis(categoria_id=self.categoria.id)
        nomes = [produto.nome for produto, _qtd in disponiveis]
        self.assertEqual(nomes, ['Coxinha', 'Suco'])

    def test_criar_pedido_desconta_estoque_e_cria_pagamento(self):
        pedido = criar_pedido(
            self.cliente,
            [(self.coxinha.id, 2), (self.suco.id, 1), (self.coxinha.id, 1)],
        )

        self.assertEqual(pedido.status, 'recebido')
        self.assertTrue(pedido.codigo_retirada)
        self.assertEqual(pedido.total, Decimal('22.50'))
        self.assertEqual(pedido.itens.count(), 2)
        self.assertEqual(pedido.pagamento.status, 'pendente')
        self.assertEqual(pedido.pagamento.metodo, 'PIX')

        self.estoque_coxinha.refresh_from_db()
        self.estoque_suco.refresh_from_db()
        self.assertEqual(self.estoque_coxinha.quantidade, 2)
        self.assertEqual(self.estoque_suco.quantidade, 1)

    def test_criar_pedido_estoque_insuficiente_faz_rollback(self):
        with self.assertRaises(EstoqueInsuficienteError):
            criar_pedido(self.cliente, [(self.coxinha.id, 2), (self.suco.id, 3)])

        self.assertEqual(Pedido.objects.count(), 0)
        self.assertEqual(Pagamento.objects.count(), 0)
        self.estoque_coxinha.refresh_from_db()
        self.estoque_suco.refresh_from_db()
        self.assertEqual(self.estoque_coxinha.quantidade, 5)
        self.assertEqual(self.estoque_suco.quantidade, 2)

    def test_criar_pedido_invalido_lanca_erro(self):
        with self.assertRaises(ErroPedido):
            criar_pedido(self.cliente, [])
        with self.assertRaises(ErroPedido):
            criar_pedido(self.cliente, [(self.coxinha.id, 0)])

    def test_avancar_status_pedido_fluxo_completo_e_transicao_invalida(self):
        pedido = criar_pedido(self.cliente, [(self.coxinha.id, 1)])

        avancar_status_pedido(pedido)
        self.assertEqual(pedido.status, 'preparo')
        avancar_status_pedido(pedido)
        self.assertEqual(pedido.status, 'pronto')
        avancar_status_pedido(pedido)
        self.assertEqual(pedido.status, 'entregue')
        avancar_status_pedido(pedido)
        self.assertEqual(pedido.status, 'entregue')

        with self.assertRaises(TransicaoStatusInvalidaError):
            avancar_status_pedido(pedido, 'pronto')


class EventosServiceTests(TestCase):
    def setUp(self):
        self.categoria = Categoria.objects.create(nome='Salgados')
        self.produto = Produto.objects.create(
            categoria=self.categoria,
            nome='Empada',
            preco=Decimal('7.50'),
        )
        self.cliente = Cliente.objects.create(
            nome='Lucas Oliveira',
            cpf='529.982.247-25',
            email='lucas@univasf.edu.br',
        )
        self.pedido = Pedido.objects.create(
            cliente=self.cliente,
            status='pronto',
            codigo_retirada='B202',
        )
        ItemPedido.objects.create(pedido=self.pedido, produto=self.produto, quantidade=2)

    def test_montar_evento_inclui_multiplos_canais_e_total(self):
        CanalCliente.objects.create(
            cliente=self.cliente,
            canal=CanalCliente.Canal.TELEGRAM,
            identificador='987654',
        )
        CanalCliente.objects.create(
            cliente=self.cliente,
            canal=CanalCliente.Canal.WHATSAPP,
            identificador='5587999990000',
        )

        evento = montar_evento_status_pedido(self.pedido)
        self.assertEqual(evento['evento'], 'pedido.status_alterado')
        self.assertEqual(evento['codigo_retirada'], 'B202')
        self.assertEqual(evento['status'], 'pronto')
        self.assertEqual(evento['total'], '15.00')
        self.assertEqual(len(evento['canais']), 2)

    @override_settings(REDIS_URL='')
    @patch('clientes.services.eventos.redis.Redis.from_url')
    def test_publicar_evento_sem_redis_url_ignora_silenciosamente(self, mock_from_url):
        self.assertFalse(publicar_evento({'evento': 'teste'}))
        mock_from_url.assert_not_called()

    @override_settings(REDIS_URL='redis://redis:6379/0', REDIS_EVENT_QUEUE='unifood:eventos:pedidos')
    @patch('clientes.services.eventos.redis.Redis.from_url')
    def test_publicar_evento_status_pedido_envia_json_para_fila_redis(self, mock_from_url):
        mock_redis = MagicMock()
        mock_from_url.return_value = mock_redis

        # Sem canais vinculados -> não publica
        self.assertFalse(publicar_evento_status_pedido(self.pedido))
        mock_redis.rpush.assert_not_called()

        # Com canal vinculado -> publica na fila
        CanalCliente.objects.create(
            cliente=self.cliente,
            canal=CanalCliente.Canal.TELEGRAM,
            identificador='987654',
        )
        self.assertTrue(publicar_evento_status_pedido(self.pedido))
        mock_redis.rpush.assert_called_once()
        fila, payload_str = mock_redis.rpush.call_args[0]
        self.assertEqual(fila, 'unifood:eventos:pedidos')
        payload = json.loads(payload_str)
        self.assertEqual(payload['codigo_retirada'], 'B202')
        self.assertEqual(payload['canais'][0]['canal'], 'telegram')

    @override_settings(REDIS_URL='redis://redis:6379/0')
    @patch(
        'clientes.services.eventos.redis.Redis.from_url',
        side_effect=redis.ConnectionError('redis offline'),
    )
    def test_publicar_evento_trata_redis_offline_sem_quebrar(self, _mock_from_url):
        self.assertFalse(publicar_evento({'evento': 'pedido.status_alterado'}))


class EmailERecuperacaoSenhaTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='estudante_reset',
            email='estudante@univasf.edu.br',
            password='SenhaAntiga#2026',
        )

    def test_login_exibe_link_esqueci_minha_senha(self):
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse('password_reset'))
        self.assertContains(response, 'Esqueci minha senha')

    def test_fluxo_completo_recuperacao_de_senha(self):
        resp_post = self.client.post(
            reverse('password_reset'),
            {'email': self.user.email},
        )
        self.assertRedirects(resp_post, reverse('password_reset_done'))
        self.assertEqual(len(mail.outbox), 1)

        email_enviado = mail.outbox[0]
        self.assertEqual(email_enviado.subject, '[UniFood] Recuperação de senha')
        self.assertEqual(email_enviado.to, [self.user.email])
        self.assertEqual(len(email_enviado.alternatives), 1)
        self.assertEqual(email_enviado.alternatives[0][1], 'text/html')

        match = re.search(r'/recuperar-senha/[^\s]+', email_enviado.body)
        self.assertIsNotNone(match, 'Link de redefinição não encontrado no corpo do e-mail.')
        reset_path = match.group(0)

        resp_confirm = self.client.get(reset_path, follow=True)
        self.assertEqual(resp_confirm.status_code, 200)
        self.assertTrue(resp_confirm.context['validlink'])
        self.assertContains(resp_confirm, 'Definir nova senha')

        post_url = resp_confirm.request['PATH_INFO']
        resp_nova_senha = self.client.post(
            post_url,
            {
                'new_password1': 'NovaSenhaForte#2026',
                'new_password2': 'NovaSenhaForte#2026',
            },
        )
        self.assertRedirects(resp_nova_senha, reverse('password_reset_complete'))

        resp_complete = self.client.get(reverse('password_reset_complete'))
        self.assertEqual(resp_complete.status_code, 200)
        self.assertContains(resp_complete, 'Senha atualizada!')

        self.assertFalse(self.client.login(username='estudante_reset', password='SenhaAntiga#2026'))
        self.assertTrue(self.client.login(username='estudante_reset', password='NovaSenhaForte#2026'))

        # Token já utilizado não pode ser reaproveitado
        resp_reuso = self.client.get(reset_path, follow=True)
        self.assertEqual(resp_reuso.status_code, 200)
        self.assertFalse(resp_reuso.context['validlink'])
        self.assertContains(resp_reuso, 'inválido ou já expirou')

    def test_recuperacao_email_inexistente_nao_envia_email(self):
        response = self.client.post(
            reverse('password_reset'),
            {'email': 'nao-existe@univasf.edu.br'},
        )
        self.assertRedirects(response, reverse('password_reset_done'))
        self.assertEqual(len(mail.outbox), 0)

    def test_token_invalido_exibe_aviso_sem_erro(self):
        url = reverse('password_reset_confirm', args=['MQ', 'token-invalido'])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['validlink'])
        self.assertContains(response, 'inválido ou já expirou')

    def test_cadastro_envia_email_boas_vindas(self):
        response = self.client.post(
            reverse('cadastrar_cliente'),
            {
                'nome': 'Fernanda Costa',
                'cpf': '529.982.247-25',
                'email': 'fernanda@univasf.edu.br',
                'username': 'fernanda_costa',
                'senha': 'SenhaSegura#2026',
                'confirmar_senha': 'SenhaSegura#2026',
            },
        )
        self.assertRedirects(response, reverse('login'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, '[UniFood] Bem-vindo(a) à Cantina Universitária!')
        self.assertEqual(mail.outbox[0].to, ['fernanda@univasf.edu.br'])
        self.assertIn('fernanda_costa', mail.outbox[0].body)

    @patch('clientes.views.send_mail', side_effect=OSError('smtp indisponivel'))
    def test_cadastro_continua_funcionando_se_smtp_falhar(self, _mock_send_mail):
        response = self.client.post(
            reverse('cadastrar_cliente'),
            {
                'nome': 'Gabriel Alves',
                'cpf': '111.444.777-35',
                'email': 'gabriel@univasf.edu.br',
                'username': 'gabriel_alves',
                'senha': 'SenhaSegura#2026',
                'confirmar_senha': 'SenhaSegura#2026',
            },
        )
        self.assertRedirects(response, reverse('login'))
        self.assertTrue(User.objects.filter(username='gabriel_alves').exists())
        self.assertTrue(Cliente.objects.filter(email='gabriel@univasf.edu.br').exists())


