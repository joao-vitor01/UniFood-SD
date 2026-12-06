import json
import unittest
from unittest.mock import MagicMock

from event_consumer import EventConsumer


class EventConsumerTests(unittest.TestCase):
    def setUp(self):
        self.tg = MagicMock()
        self.tg.send_message.return_value = True
        self.consumer = EventConsumer(
            telegram_client=self.tg,
            redis_url='redis://redis:6379/0',
            queue_name='unifood:eventos:pedidos',
        )

    def test_consome_evento_status_pronto_apenas_para_canal_telegram(self):
        evento = {
            'evento': 'pedido.status_alterado',
            'pedido_id': 42,
            'codigo_retirada': 'A104',
            'status': 'pronto',
            'status_label': 'Pronto',
            'total': '13.00',
            'canais': [
                {'canal': 'telegram', 'identificador': '123456'},
                {'canal': 'whatsapp', 'identificador': '5587999990000'},
            ],
        }

        enviados = self.consumer.processar_evento_bruto(json.dumps(evento).encode('utf-8'))
        self.assertEqual(enviados, 1)
        self.tg.send_message.assert_called_once()
        chat_id, texto = self.tg.send_message.call_args[0]
        self.assertEqual(chat_id, '123456')
        self.assertIn('PRONTO', texto)
        self.assertIn('A104', texto)

    def test_consome_evento_pagamento_confirmado(self):
        evento = {
            'evento': 'pagamento.confirmado',
            'pedido_id': 42,
            'codigo_retirada': 'A104',
            'metodo': 'PIX',
            'total': '13.00',
            'canais': [
                {'canal': 'telegram', 'identificador': '123456'},
            ],
        }

        enviados = self.consumer.processar_evento_bruto(json.dumps(evento))
        self.assertEqual(enviados, 1)
        chat_id, texto = self.tg.send_message.call_args[0]
        self.assertEqual(chat_id, '123456')
        self.assertIn('Pagamento confirmado (PIX)', texto)
        self.assertIn('A104', texto)

    def test_descarta_json_malformado_e_evento_desconhecido(self):
        self.assertEqual(self.consumer.processar_evento_bruto('nao-eh-json'), 0)
        self.assertEqual(
            self.consumer.processar_evento_bruto(json.dumps({'evento': 'outro'})),
            0,
        )
        self.tg.send_message.assert_not_called()


if __name__ == '__main__':
    unittest.main()
