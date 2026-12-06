import base64
from decimal import Decimal
import hashlib
import hmac
import json
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from cantina.models import Categoria, EstoqueDiario, Produto
from clientes.models import CanalCliente, Cliente, ItemPedido, Pagamento, Pedido
from clientes.services import (
    ErroMercadoPago,
    confirmar_pagamento,
    criar_cobranca_pix,
    recusar_pagamento,
    validar_assinatura_webhook,
)


class _FakeHttpResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode('utf-8')

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _assinar_webhook(secret, data_id, request_id='req-123', ts='1742505638'):
    manifest = f'id:{str(data_id).lower()};request-id:{request_id};ts:{ts};'
    v1 = hmac.new(secret.encode('utf-8'), manifest.encode('utf-8'), hashlib.sha256).hexdigest()
    return f'ts={ts},v1={v1}'


class MercadoPagoServiceTests(TestCase):
    def setUp(self):
        self.categoria = Categoria.objects.create(nome='Salgados')
        self.produto = Produto.objects.create(
            categoria=self.categoria,
            nome='Coxinha',
            preco=Decimal('7.50'),
        )
        self.cliente = Cliente.objects.create(
            nome='Ana Souza',
            cpf='529.982.247-25',
            email='ana@univasf.edu.br',
        )
        CanalCliente.objects.create(
            cliente=self.cliente,
            canal=CanalCliente.Canal.TELEGRAM,
            identificador='5511999',
        )
        self.pedido = Pedido.objects.create(
            cliente=self.cliente,
            status='recebido',
            codigo_retirada='M101',
        )
        ItemPedido.objects.create(pedido=self.pedido, produto=self.produto, quantidade=2)
        self.pagamento = Pagamento.objects.create(pedido=self.pedido, status='pendente', metodo='PIX')

    @override_settings(
        MERCADOPAGO_ACCESS_TOKEN='APP_USR-test-token',
        MERCADOPAGO_PIX_EXPIRATION_MINUTES=30,
    )
    @patch('clientes.services.mercadopago.urllib.request.urlopen')
    def test_criar_cobranca_pix_envia_idempotency_key_e_salva_dados(self, mock_urlopen):
        png_b64 = base64.b64encode(b'\x89PNG\r\n\x1a\nfake').decode('ascii')
        mock_urlopen.return_value = _FakeHttpResponse({
            'id': 'ORDTST01M96QQ7ACWZN3JSK5HTDK2Q7D',
            'status': 'action_required',
            'transactions': {
                'payments': [
                    {
                        'id': 'PAYTST01',
                        'status': 'action_required',
                        'payment_method': {
                            'id': 'pix',
                            'type': 'bank_transfer',
                            'qr_code': '00020126580014BR.GOV.BCB.PIX-MOCK',
                            'qr_code_base64': png_b64,
                            'ticket_url': 'https://www.mercadopago.com.br/payments/987654321/ticket',
                        },
                    }
                ]
            },
        })

        pag = criar_cobranca_pix(self.pedido)
        self.assertEqual(pag.external_id, 'ORDTST01M96QQ7ACWZN3JSK5HTDK2Q7D')
        self.assertEqual(pag.qr_code, '00020126580014BR.GOV.BCB.PIX-MOCK')
        self.assertEqual(pag.qr_code_base64, png_b64)
        self.assertIn('mercadopago.com.br', pag.ticket_url)
        self.assertIsNotNone(pag.expira_em)

        req_enviada = mock_urlopen.call_args[0][0]
        self.assertEqual(req_enviada.full_url, 'https://api.mercadopago.com/v1/orders')
        self.assertEqual(req_enviada.get_header('Authorization'), 'Bearer APP_USR-test-token')
        self.assertEqual(req_enviada.get_header('X-idempotency-key'), f'unifood-pedido-{self.pedido.id}')
        body = json.loads(req_enviada.data.decode('utf-8'))
        self.assertEqual(body['type'], 'online')
        self.assertEqual(body['total_amount'], '15.00')
        self.assertEqual(body['external_reference'], str(self.pedido.id))
        self.assertEqual(body['payer']['identification']['number'], '52998224725')
        self.assertEqual(body['transactions']['payments'][0]['expiration_time'], 'PT30M')
        self.assertEqual(body['transactions']['payments'][0]['payment_method']['id'], 'pix')

        # Segunda chamada reaproveita dados já salvos sem chamar API novamente
        criar_cobranca_pix(self.pedido)
        self.assertEqual(mock_urlopen.call_count, 1)

    @override_settings(MERCADOPAGO_ACCESS_TOKEN='APP_USR-test-token')
    @patch('clientes.services.mercadopago.time.sleep')
    @patch('clientes.services.mercadopago.consultar_cobranca')
    @patch('clientes.services.mercadopago._requisicao_mercadopago')
    def test_criar_cobranca_pix_aguarda_qr_assincrono_e_retenta_em_409(
        self, mock_req, mock_consultar, _mock_sleep,
    ):
        mock_req.side_effect = [
            ErroMercadoPago(
                'Mercado Pago retornou HTTP 409.',
                status_code=409,
                payload={'errors': [{'code': 'order_inconsistent_state'}]},
            ),
            {
                'id': 'ORD-ASYNC-1',
                'status': 'action_required',
                'transactions': {'payments': [{'status': 'action_required', 'payment_method': {'id': 'pix'}}]},
            },
        ]
        mock_consultar.side_effect = [
            {
                'id': 'ORD-ASYNC-1',
                'status': 'action_required',
                'transactions': {'payments': [{'status': 'action_required', 'payment_method': {'id': 'pix'}}]},
            },
            {
                'id': 'ORD-ASYNC-1',
                'status': 'action_required',
                'transactions': {
                    'payments': [{
                        'status': 'action_required',
                        'payment_method': {
                            'id': 'pix',
                            'qr_code': '000201PIX-ASYNC',
                            'qr_code_base64': 'ZmFrZQ==',
                            'ticket_url': 'https://www.mercadopago.com.br/sandbox/ticket',
                        },
                    }]
                },
            },
        ]

        pag = criar_cobranca_pix(self.pedido, max_tentativas_qr=3, intervalo_qr_segundos=0)
        self.assertEqual(mock_req.call_count, 2)
        self.assertEqual(mock_consultar.call_count, 2)
        self.assertEqual(pag.external_id, 'ORD-ASYNC-1')
        self.assertEqual(pag.qr_code, '000201PIX-ASYNC')
        self.assertEqual(pag.qr_code_base64, 'ZmFrZQ==')

    @override_settings(MERCADOPAGO_WEBHOOK_SECRET='segredo-super-forte')
    def test_validar_assinatura_webhook_hmac(self):
        rf = RequestFactory()
        assinatura_ok = _assinar_webhook('segredo-super-forte', '999888', request_id='req-abc', ts='1700000000')

        req_valida = rf.post(
            '/api/v1/webhooks/mercadopago/?data.id=999888',
            HTTP_X_SIGNATURE=assinatura_ok,
            HTTP_X_REQUEST_ID='req-abc',
        )
        self.assertTrue(validar_assinatura_webhook(req_valida, data_id='999888'))

        req_invalida = rf.post(
            '/api/v1/webhooks/mercadopago/?data.id=999888',
            HTTP_X_SIGNATURE='ts=1700000000,v1=assinatura-falsa',
            HTTP_X_REQUEST_ID='req-abc',
        )
        self.assertFalse(validar_assinatura_webhook(req_invalida, data_id='999888'))

        req_sem_header = rf.post('/api/v1/webhooks/mercadopago/?data.id=999888')
        self.assertFalse(validar_assinatura_webhook(req_sem_header, data_id='999888'))

    @patch('clientes.services.pedidos.publicar_evento_pagamento_confirmado')
    def test_confirmar_pagamento_idempotente_e_recusar_nao_reverte(self, mock_publicar):
        self.assertTrue(confirmar_pagamento(self.pagamento, external_id='555'))
        self.pagamento.refresh_from_db()
        self.assertEqual(self.pagamento.status, 'confirmado')
        self.assertEqual(self.pagamento.external_id, '555')
        self.assertIsNotNone(self.pagamento.confirmado_em)
        self.assertEqual(mock_publicar.call_count, 1)

        # Segunda confirmação não altera nem republica evento
        self.assertFalse(confirmar_pagamento(self.pagamento, external_id='555'))
        self.assertEqual(mock_publicar.call_count, 1)

        # Recusar não reverte pagamento já confirmado
        self.assertFalse(recusar_pagamento(self.pagamento))
        self.pagamento.refresh_from_db()
        self.assertEqual(self.pagamento.status, 'confirmado')


class WebhookMercadoPagoApiTests(TestCase):
    def setUp(self):
        self.categoria = Categoria.objects.create(nome='Bebidas')
        self.produto = Produto.objects.create(
            categoria=self.categoria,
            nome='Suco Natural',
            preco=Decimal('7.00'),
        )
        EstoqueDiario.objects.create(produto=self.produto, quantidade=10)
        self.cliente = Cliente.objects.create(
            nome='Lucas Lima',
            cpf='111.444.777-35',
            email='lucas@univasf.edu.br',
        )
        CanalCliente.objects.create(
            cliente=self.cliente,
            canal=CanalCliente.Canal.TELEGRAM,
            identificador='887766',
        )
        self.pedido = Pedido.objects.create(
            cliente=self.cliente,
            status='recebido',
            codigo_retirada='W202',
        )
        ItemPedido.objects.create(pedido=self.pedido, produto=self.produto, quantidade=1)
        self.pagamento = Pagamento.objects.create(
            pedido=self.pedido,
            status='pendente',
            metodo='PIX',
            external_id='777111',
        )
        self.webhook_url = reverse('api_webhook_mercadopago')

    @override_settings(MERCADOPAGO_WEBHOOK_SECRET='secret-webhook')
    def test_webhook_rejeita_assinatura_invalida_com_401(self):
        resp = self.client.post(
            f'{self.webhook_url}?data.id=777111',
            data=json.dumps({'type': 'payment', 'data': {'id': '777111'}}),
            content_type='application/json',
            HTTP_X_SIGNATURE='ts=1,v1=errada',
            HTTP_X_REQUEST_ID='req-1',
        )
        self.assertEqual(resp.status_code, 401)

    @override_settings(
        MERCADOPAGO_ACCESS_TOKEN='APP_USR-test',
        MERCADOPAGO_WEBHOOK_SECRET='secret-webhook',
    )
    @patch('clientes.services.pedidos.publicar_evento_pagamento_confirmado')
    @patch('clientes.services.mercadopago.consultar_cobranca')
    def test_webhook_aprovado_confirma_idempotente_e_publica_evento_uma_vez(
        self, mock_consultar, mock_publicar,
    ):
        mock_consultar.return_value = {
            'id': 'ORD777111',
            'status': 'processed',
            'external_reference': str(self.pedido.id),
            'transactions': {'payments': [{'status': 'processed'}]},
        }
        sig = _assinar_webhook('secret-webhook', 'ORD777111', request_id='req-1')
        headers = {'HTTP_X_SIGNATURE': sig, 'HTTP_X_REQUEST_ID': 'req-1'}
        payload = json.dumps({'type': 'order', 'action': 'order.processed', 'data': {'id': 'ORD777111'}})

        resp1 = self.client.post(
            f'{self.webhook_url}?data.id=ORD777111',
            data=payload,
            content_type='application/json',
            **headers,
        )
        self.assertEqual(resp1.status_code, 200)
        self.assertTrue(resp1.json()['alterado'])
        self.pagamento.refresh_from_db()
        self.assertEqual(self.pagamento.status, 'confirmado')
        self.assertEqual(mock_publicar.call_count, 1)

        # Reenvio duplicado do mesmo webhook -> 200, idempotente, sem segundo evento
        resp2 = self.client.post(
            f'{self.webhook_url}?data.id=ORD777111',
            data=payload,
            content_type='application/json',
            **headers,
        )
        self.assertEqual(resp2.status_code, 200)
        self.assertFalse(resp2.json()['alterado'])
        self.assertEqual(mock_publicar.call_count, 1)

    @override_settings(MERCADOPAGO_ACCESS_TOKEN='APP_USR-test', MERCADOPAGO_WEBHOOK_SECRET='')
    @patch('clientes.services.mercadopago.consultar_cobranca')
    def test_webhook_preenche_qr_code_assincrono_quando_estava_vazio(self, mock_consultar):
        mock_consultar.return_value = {
            'id': '777111',
            'status': 'action_required',
            'external_reference': str(self.pedido.id),
            'transactions': {
                'payments': [{
                    'status': 'action_required',
                    'payment_method': {
                        'id': 'pix',
                        'qr_code': '000201PIX-VIA-WEBHOOK',
                        'qr_code_base64': 'ZmFrZV93ZWJob29r',
                    },
                }]
            },
        }
        resp = self.client.post(
            f'{self.webhook_url}?data.id=777111&type=order',
            data=json.dumps({'type': 'order', 'data': {'id': '777111'}}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.pagamento.refresh_from_db()
        self.assertEqual(self.pagamento.qr_code, '000201PIX-VIA-WEBHOOK')
        self.assertEqual(self.pagamento.qr_code_base64, 'ZmFrZV93ZWJob29r')

    @override_settings(MERCADOPAGO_WEBHOOK_SECRET='')
    def test_webhook_ignora_topico_nao_payment_com_200(self):
        resp = self.client.post(
            self.webhook_url,
            data=json.dumps({'type': 'merchant_order', 'data': {'id': '123'}}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ignorado'])

    @override_settings(
        MERCADOPAGO_ACCESS_TOKEN='APP_USR-test',
        MERCADOPAGO_WEBHOOK_SECRET='',
    )
    @patch('clientes.services.mercadopago.consultar_cobranca', side_effect=ErroMercadoPago('timeout'))
    def test_webhook_retorna_502_se_consulta_na_origem_falhar(self, _mock_consultar):
        resp = self.client.post(
            self.webhook_url,
            data=json.dumps({'type': 'payment', 'data': {'id': '777111'}}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 502)

    @override_settings(
        UNIFOOD_API_KEY='chave-teste',
        MERCADOPAGO_ACCESS_TOKEN='APP_USR-test',
    )
    @patch('api.views.criar_cobranca_pix')
    def test_criar_pedido_api_gera_pix_e_degrada_graciosamente_se_mp_falhar(self, mock_pix):
        def preencher_pix(pedido):
            pag = pedido.pagamento
            pag.external_id = 'mp-123'
            pag.qr_code = '000201PIX-API'
            pag.qr_code_base64 = 'ZmFrZQ=='
            pag.save()
            return pag

        mock_pix.side_effect = preencher_pix

        resp_ok = self.client.post(
            reverse('api_criar_pedido'),
            data=json.dumps({
                'cliente_id': self.cliente.id,
                'itens': [{'produto_id': self.produto.id, 'quantidade': 1}],
                'metodo_pagamento': 'PIX',
            }),
            content_type='application/json',
            HTTP_X_API_KEY='chave-teste',
        )
        self.assertEqual(resp_ok.status_code, 201)
        dados = resp_ok.json()
        self.assertEqual(dados['pedido']['pagamento']['qr_code'], '000201PIX-API')
        self.assertEqual(dados['pedido']['pagamento']['external_id'], 'mp-123')

        # Se o Mercado Pago falhar, o pedido ainda é criado com aviso
        mock_pix.side_effect = ErroMercadoPago('fora do ar')
        resp_degradado = self.client.post(
            reverse('api_criar_pedido'),
            data=json.dumps({
                'cliente_id': self.cliente.id,
                'itens': [{'produto_id': self.produto.id, 'quantidade': 1}],
                'metodo_pagamento': 'PIX',
            }),
            content_type='application/json',
            HTTP_X_API_KEY='chave-teste',
        )
        self.assertEqual(resp_degradado.status_code, 201)
        self.assertIn('aviso_pagamento', resp_degradado.json())


class FluxoWebPagamentoPixEBalcaoTests(TestCase):
    def setUp(self):
        self.categoria = Categoria.objects.create(nome='Lanches')
        self.produto = Produto.objects.create(
            categoria=self.categoria,
            nome='Misto Quente',
            preco=Decimal('9.00'),
        )
        EstoqueDiario.objects.create(produto=self.produto, quantidade=10)

        self.user_ana = User.objects.create_user('ana_pay', 'ana@univasf.edu.br', 'SenhaSegura#2026')
        self.cliente_ana = Cliente.objects.create(
            nome='Ana Paula', cpf='529.982.247-25', email='ana@univasf.edu.br', user=self.user_ana,
        )
        self.user_outro = User.objects.create_user('bruno_pay', 'bruno@univasf.edu.br', 'SenhaSegura#2026')
        self.cliente_outro = Cliente.objects.create(
            nome='Bruno Silva', cpf='111.444.777-35', email='bruno@univasf.edu.br', user=self.user_outro,
        )
        self.staff = User.objects.create_user('operador_pay', 'op@unifood.local', 'SenhaSegura#2026', is_staff=True)

    @override_settings(MERCADOPAGO_ACCESS_TOKEN='APP_USR-test')
    @patch('clientes.views.criar_cobranca_pix')
    def test_checkout_pix_gera_cobranca_e_exibe_qrcode_na_web(self, mock_pix):
        def preencher_pix(pedido):
            pag = pedido.pagamento
            pag.external_id = '999000'
            pag.qr_code = '000201PIX-WEB-TEST'
            pag.qr_code_base64 = 'ZmFrZXBuZw=='
            pag.save()
            return pag

        mock_pix.side_effect = preencher_pix
        self.client.force_login(self.user_ana)
        self.client.post(reverse('carrinho_adicionar', args=[self.produto.id]))

        resp = self.client.post(
            reverse('carrinho_finalizar'),
            {'metodo_pagamento': 'PIX'},
            follow=True,
        )
        pedido = Pedido.objects.get()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(pedido.pagamento.metodo, 'PIX')
        self.assertContains(resp, pedido.codigo_retirada)
        self.assertContains(resp, '000201PIX-WEB-TEST')
        self.assertContains(resp, 'data:image/png;base64,ZmFrZXBuZw==')

        # Outro aluno não pode ver a tela nem o status desse pedido
        self.client.force_login(self.user_outro)
        self.assertEqual(self.client.get(reverse('pagamento_pedido', args=[pedido.id])).status_code, 404)
        self.assertEqual(self.client.get(reverse('status_pagamento_pedido', args=[pedido.id])).status_code, 404)

    @override_settings(MERCADOPAGO_ACCESS_TOKEN='APP_USR-test')
    @patch('clientes.views.criar_cobranca_pix')
    def test_checkout_balcao_nao_chama_mercadopago(self, mock_pix):
        self.client.force_login(self.user_ana)
        self.client.post(reverse('carrinho_adicionar', args=[self.produto.id]))

        resp = self.client.post(
            reverse('carrinho_finalizar'),
            {'metodo_pagamento': 'Balcão'},
            follow=True,
        )
        pedido = Pedido.objects.get()
        mock_pix.assert_not_called()
        self.assertEqual(pedido.pagamento.metodo, 'Balcão')
        self.assertEqual(pedido.pagamento.status, 'pendente')
        self.assertContains(resp, pedido.codigo_retirada)

    @patch('clientes.services.pedidos.publicar_evento_pagamento_confirmado')
    def test_operador_confirma_pagamento_balcao_e_aluno_e_bloqueado(self, mock_publicar):
        pedido = Pedido.objects.create(cliente=self.cliente_ana, status='recebido', codigo_retirada='B500')
        pag = Pagamento.objects.create(pedido=pedido, status='pendente', metodo='Balcão')
        url = reverse('confirmar_pagamento_balcao', args=[pag.id])

        # Aluno comum não pode confirmar pagamento
        self.client.force_login(self.user_ana)
        resp_aluno = self.client.post(url)
        self.assertRedirects(resp_aluno, reverse('cardapio_cliente'))
        pag.refresh_from_db()
        self.assertEqual(pag.status, 'pendente')

        # Operador (staff) confirma pagamento e dispara evento no Redis
        self.client.force_login(self.staff)
        resp_staff = self.client.post(url, follow=True)
        self.assertEqual(resp_staff.status_code, 200)
        pag.refresh_from_db()
        self.assertEqual(pag.status, 'confirmado')
        self.assertIsNotNone(pag.confirmado_em)
        self.assertEqual(mock_publicar.call_count, 1)

    @override_settings(MERCADOPAGO_ACCESS_TOKEN='APP_USR-test')
    @patch('clientes.views.processar_notificacao_pagamento')
    def test_verificar_pagamento_sob_demanda_atualiza_tela(self, mock_proc):
        pedido = Pedido.objects.create(cliente=self.cliente_ana, status='recebido', codigo_retirada='V300')
        pag = Pagamento.objects.create(pedido=pedido, status='pendente', metodo='PIX', external_id='12345')

        def aprovar(_ext_id):
            pag.status = 'confirmado'
            pag.save(update_fields=['status'])
            return {'encontrado': True, 'pagamento': pag, 'mp_status': 'approved', 'alterado': True}

        mock_proc.side_effect = aprovar
        self.client.force_login(self.user_ana)

        resp = self.client.post(reverse('verificar_pagamento_pedido', args=[pedido.id]), follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Pagamento confirmado!')
