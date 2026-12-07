import base64
import unittest
from unittest.mock import MagicMock

from api_client import UnifoodApiError
from handlers import BotHandlers


class BotHandlersTests(unittest.TestCase):
    def setUp(self):
        self.api = MagicMock()
        self.tg = MagicMock()
        self.tg.send_message.return_value = True
        self.handlers = BotHandlers(self.api, self.tg)

        self.cardapio_mock = [
            {
                'id': 1,
                'nome': 'Salgados',
                'produtos': [
                    {'id': 10, 'nome': 'Coxinha', 'preco': '6.50', 'estoque': 2},
                ],
            },
            {
                'id': 2,
                'nome': 'Bebidas',
                'produtos': [
                    {'id': 20, 'nome': 'Suco Natural', 'preco': '7.00', 'estoque': 5},
                ],
            },
        ]
        self.api.obter_cardapio.side_effect = lambda categoria_id=None: (
            [c for c in self.cardapio_mock if c['id'] == categoria_id]
            if categoria_id is not None
            else self.cardapio_mock
        )

    @staticmethod
    def _msg(chat_id, text):
        return {'message': {'chat': {'id': chat_id}, 'text': text}}

    @staticmethod
    def _cb(chat_id, data, cb_id='cb-1'):
        return {
            'callback_query': {
                'id': cb_id,
                'data': data,
                'message': {'chat': {'id': chat_id}},
            }
        }

    def test_start_mostra_menu_direto_e_vincula_ao_confirmar_carrinho(self):
        cliente_vinculado = {'id': 7, 'nome': 'João Silva', 'cpf': '529.982.247-25', 'email': 'joao@univasf.edu.br'}
        self.api.buscar_cliente_por_canal.return_value = None
        self.api.vincular_canal.return_value = cliente_vinculado
        self.api.criar_pedido.return_value = {
            'id': 42,
            'codigo_retirada': 'A104',
            'status': 'recebido',
            'status_label': 'Recebido',
            'total': '6.50',
        }

        # /start mostra boas-vindas e menu sem pedir CPF
        self.handlers.processar_update(self._msg(7001, '/start'))
        teclado_inicial = self.tg.send_message.call_args[1]['reply_markup']['inline_keyboard']
        callbacks_iniciais = [btn['callback_data'] for row in teclado_inicial for btn in row]
        self.assertIn('cardapio', callbacks_iniciais)
        self.assertIn('pedidos', callbacks_iniciais)

        # Cardápio traz emojis corretos por categoria
        self.handlers.processar_update(self._cb(7001, 'cardapio'))
        teclado_cats = self.tg.send_message.call_args[1]['reply_markup']['inline_keyboard']
        textos_cats = [row[0]['text'] for row in teclado_cats]
        self.assertTrue(any('🥟 Salgados' in t for t in textos_cats))
        self.assertTrue(any('🥤 Bebidas' in t for t in textos_cats))

        # Adiciona item e tenta confirmar sem cadastro -> pede identificação
        self.handlers.processar_update(self._cb(7001, 'add:10'))
        self.handlers.processar_update(self._cb(7001, 'confirmar'))
        teclado_auth = self.tg.send_message.call_args[1]['reply_markup']['inline_keyboard']
        callbacks_auth = [btn['callback_data'] for row in teclado_auth for btn in row]
        self.assertIn('auth:vincular', callbacks_auth)
        self.assertIn('auth:novo', callbacks_auth)

        # Vincula por CPF e exibe resumo do carrinho para confirmar explicitamente
        self.handlers.processar_update(self._cb(7001, 'auth:vincular'))
        self.handlers.processar_update(self._msg(7001, '52998224725'))
        self.api.vincular_canal.assert_called_once_with('52998224725', 7001, canal='telegram')
        self.api.criar_pedido.assert_not_called()
        resumo = self.tg.send_message.call_args[0][1]
        self.assertIn('1x Coxinha', resumo)
        self.assertIn('R$ 6,50', resumo)

        # Agora cliente está vinculado e confirma o pedido (com Idempotency-Key)
        self.api.buscar_cliente_por_canal.return_value = cliente_vinculado
        self.handlers.processar_update(self._cb(7001, 'confirmar'))
        self.api.criar_pedido.assert_called_once()
        args, kwargs = self.api.criar_pedido.call_args
        self.assertEqual(args, (7, {10: 1}))
        self.assertEqual(kwargs['metodo_pagamento'], 'PIX')
        self.assertTrue(kwargs['idempotency_key'].startswith('tg-7001-'))
        self.assertIn('A104', self.tg.send_message.call_args[0][1])

    def test_cadastro_guiado_3_passos_e_consulta_meus_pedidos(self):
        self.api.buscar_cliente_por_canal.return_value = None
        self.api.criar_cliente.return_value = {
            'id': 9,
            'nome': 'Mariana Costa',
            'cpf': '111.444.777-35',
            'email': 'mariana@univasf.edu.br',
        }
        self.api.listar_pedidos_cliente.return_value = []

        self.handlers.processar_update(self._cb(7002, 'pedidos'))
        self.handlers.processar_update(self._cb(7002, 'auth:novo'))
        self.assertIn('Passo 1 de 3', self.tg.send_message.call_args[0][1])

        self.handlers.processar_update(self._msg(7002, 'Mariana Costa'))
        self.assertIn('Passo 2 de 3', self.tg.send_message.call_args[0][1])

        self.handlers.processar_update(self._msg(7002, '11111111111'))
        self.assertIn('CPF não parece válido', self.tg.send_message.call_args[0][1])

        self.handlers.processar_update(self._msg(7002, '11144477735'))
        self.assertIn('Passo 3 de 3', self.tg.send_message.call_args[0][1])

        self.handlers.processar_update(self._msg(7002, 'email-invalido'))
        self.assertIn('e-mail não parece válido', self.tg.send_message.call_args[0][1])

        self.handlers.processar_update(self._msg(7002, 'mariana@univasf.edu.br'))
        self.api.criar_cliente.assert_called_once()
        texto_final = self.tg.send_message.call_args[0][1]
        self.assertIn('Conta criada', texto_final)
        self.assertIn('ainda não fez nenhum pedido', texto_final)

    def test_trata_estoque_insuficiente_e_core_indisponivel(self):
        self.api.buscar_cliente_por_canal.return_value = {
            'id': 7,
            'nome': 'Pedro',
            'cpf': '529.982.247-25',
            'email': 'pedro@univasf.edu.br',
        }
        self.handlers.processar_update(self._cb(7003, 'add:10'))
        self.api.criar_pedido.side_effect = UnifoodApiError(
            'Estoque insuficiente para "Coxinha"',
            status_code=409,
            codigo='estoque_insuficiente',
        )
        self.handlers.processar_update(self._cb(7003, 'confirmar'))
        self.assertIn('acabou antes de fecharmos', self.tg.send_message.call_args[0][1])

        # Core offline
        self.api.obter_cardapio.side_effect = UnifoodApiError(
            'O sistema da cantina está temporariamente indisponível.',
            status_code=503,
            codigo='api_indisponivel',
        )
        self.handlers.processar_update(self._cb(7003, 'cardapio'))
        self.assertIn('temporariamente indisponível', self.tg.send_message.call_args[0][1])

    def test_confirmar_pix_envia_qrcode_e_copia_e_cola_e_balcao_envia_metodo_balcao(self):
        cliente = {'id': 7, 'nome': 'Ana', 'cpf': '529.982.247-25', 'email': 'ana@univasf.edu.br'}
        self.api.buscar_cliente_por_canal.return_value = cliente
        png_bytes = b'\x89PNG\r\n\x1a\nfake-qr'
        self.api.criar_pedido.return_value = {
            'id': 50,
            'codigo_retirada': 'P501',
            'status': 'recebido',
            'status_label': 'Recebido',
            'total': '6.50',
            'pagamento': {
                'metodo': 'PIX',
                'status': 'pendente',
                'qr_code': '000201PIX-TELEGRAM',
                'qr_code_base64': base64.b64encode(png_bytes).decode('ascii'),
            },
        }

        self.handlers.processar_update(self._cb(7010, 'add:10'))
        self.handlers.processar_update(self._cb(7010, 'confirmar:pix'))

        args_pix, kwargs_pix = self.api.criar_pedido.call_args
        self.assertEqual(args_pix, (7, {10: 1}))
        self.assertEqual(kwargs_pix['metodo_pagamento'], 'PIX')
        self.assertTrue(kwargs_pix['idempotency_key'].startswith('tg-7010-'))
        self.tg.send_photo.assert_called_once()
        self.assertEqual(self.tg.send_photo.call_args[0][0], 7010)
        self.assertEqual(self.tg.send_photo.call_args[0][1], png_bytes)
        ultima_msg = self.tg.send_message.call_args[0][1]
        self.assertIn('<code>000201PIX-TELEGRAM</code>', ultima_msg)
        self.assertEqual(self.tg.send_message.call_args[1].get('parse_mode'), 'HTML')

        # Fluxo Balcão não envia foto de QR Code
        self.tg.send_photo.reset_mock()
        self.api.criar_pedido.return_value = {
            'id': 51,
            'codigo_retirada': 'B502',
            'status': 'recebido',
            'status_label': 'Recebido',
            'total': '6.50',
            'pagamento': {'metodo': 'Balcão', 'status': 'pendente', 'qr_code': '', 'qr_code_base64': ''},
        }
        self.handlers.processar_update(self._cb(7011, 'add:10'))
        self.handlers.processar_update(self._cb(7011, 'confirmar:balcao'))

        args_balcao, kwargs_balcao = self.api.criar_pedido.call_args
        self.assertEqual(args_balcao, (7, {10: 1}))
        self.assertEqual(kwargs_balcao['metodo_pagamento'], 'Balcão')
        self.assertTrue(kwargs_balcao['idempotency_key'].startswith('tg-7011-'))
        self.tg.send_photo.assert_not_called()
        self.assertIn('no balcão', self.tg.send_message.call_args[0][1])

    def test_retentativa_checkout_reusa_mesma_idempotency_key(self):
        self.api.buscar_cliente_por_canal.return_value = {
            'id': 7,
            'nome': 'Carlos',
            'cpf': '529.982.247-25',
            'email': 'carlos@univasf.edu.br',
        }
        self.handlers.processar_update(self._cb(7020, 'add:10'))

        # Primeira tentativa falha por indisponibilidade temporária
        self.api.criar_pedido.side_effect = UnifoodApiError(
            'Timeout',
            status_code=503,
            codigo='api_indisponivel',
        )
        self.handlers.processar_update(self._cb(7020, 'confirmar:pix'))
        primeira_chave = self.api.criar_pedido.call_args[1]['idempotency_key']

        # Retentativa imediata do mesmo carrinho envia a mesma Idempotency-Key
        self.api.criar_pedido.side_effect = None
        self.api.criar_pedido.return_value = {
            'id': 60,
            'codigo_retirada': 'I600',
            'status': 'recebido',
            'status_label': 'Recebido',
            'total': '6.50',
            'pagamento': {'metodo': 'PIX', 'status': 'pendente'},
        }
        self.handlers.processar_update(self._cb(7020, 'confirmar:pix'))
        segunda_chave = self.api.criar_pedido.call_args[1]['idempotency_key']
        self.assertEqual(primeira_chave, segunda_chave)


if __name__ == '__main__':
    unittest.main()
