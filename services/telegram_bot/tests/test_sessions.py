import json
import unittest
from unittest.mock import MagicMock

import redis

from handlers import BotHandlers
from sessions import RedisSessionStore


class FakeRedisClient:
    """Stub leve de Redis para testar persistência JSON e TTL sem rede externa."""

    def __init__(self):
        self.dados = {}
        self.ttls = {}

    def get(self, key):
        return self.dados.get(key)

    def setex(self, key, ttl, value):
        self.dados[key] = value
        self.ttls[key] = ttl
        return True

    def delete(self, *keys):
        removidos = 0
        for key in keys:
            if key in self.dados:
                del self.dados[key]
                self.ttls.pop(key, None)
                removidos += 1
        return removidos

    def scan_iter(self, pattern):
        prefixo = pattern.rstrip('*')
        return [k for k in list(self.dados.keys()) if k.startswith(prefixo)]


class RedisSessionStoreTests(unittest.TestCase):
    def test_sessao_persiste_no_redis_com_ttl_e_sobrevive_a_reinicio_do_bot(self):
        fake_redis = FakeRedisClient()
        store = RedisSessionStore(
            redis_url='redis://fake:6379/0',
            ttl_seconds=3600,
            key_prefix='unifood:bot:sessao',
            redis_client=fake_redis,
        )

        api = MagicMock()
        tg = MagicMock()
        tg.send_message.return_value = True
        api.obter_cardapio.return_value = [
            {
                'id': 1,
                'nome': 'Salgados',
                'produtos': [{'id': 10, 'nome': 'Coxinha', 'preco': '6.50', 'estoque': 5}],
            }
        ]
        api.buscar_cliente_por_canal.return_value = {
            'id': 7,
            'nome': 'Lucas',
            'cpf': '529.982.247-25',
            'email': 'lucas@univasf.edu.br',
        }
        api.criar_pedido.return_value = {
            'id': 88,
            'codigo_retirada': 'R880',
            'status': 'recebido',
            'status_label': 'Recebido',
            'total': '13.00',
            'pagamento': {'metodo': 'Balcão', 'status': 'pendente'},
        }

        # Primeira instância do bot adiciona 2 coxinhas ao carrinho
        handlers_instancia_1 = BotHandlers(api, tg, session_store=store)
        cb_add = {
            'callback_query': {
                'id': 'cb-1',
                'data': 'add:10',
                'message': {'chat': {'id': 9001}},
            }
        }
        handlers_instancia_1.processar_update(cb_add)
        handlers_instancia_1.processar_update(cb_add)

        # Verifica que o estado foi salvo no Redis com TTL e a RAM ficou vazia
        chave = 'unifood:bot:sessao:9001'
        self.assertIn(chave, fake_redis.dados)
        self.assertEqual(fake_redis.ttls[chave], 3600)
        self.assertEqual(json.loads(fake_redis.dados[chave])['carrinho'], {'10': 2})
        self.assertEqual(handlers_instancia_1._sessoes_ativas, {})

        # Simula reinício/deploy do container criando nova instância de BotHandlers
        handlers_instancia_2 = BotHandlers(api, tg, session_store=store)
        cb_confirmar = {
            'callback_query': {
                'id': 'cb-2',
                'data': 'confirmar:balcao',
                'message': {'chat': {'id': 9001}},
            }
        }
        handlers_instancia_2.processar_update(cb_confirmar)

        # A nova instância recuperou o carrinho com chave inteira {10: 2} e criou o pedido
        api.criar_pedido.assert_called_once()
        args, kwargs = api.criar_pedido.call_args
        self.assertEqual(args, (7, {10: 2}))
        self.assertEqual(kwargs['metodo_pagamento'], 'Balcão')
        self.assertTrue(kwargs['idempotency_key'].startswith('tg-9001-'))
        # Após finalizar e esvaziar o carrinho, a chave é removida do Redis
        self.assertNotIn(chave, fake_redis.dados)

    def test_trata_json_corrompido_no_redis_sem_quebrar(self):
        fake_redis = FakeRedisClient()
        fake_redis.dados['unifood:bot:sessao:9002'] = '{json-invalido'
        store = RedisSessionStore(redis_url='redis://fake:6379/0', redis_client=fake_redis)

        sessao = store.carregar(9002)
        self.assertEqual(sessao['carrinho'], {})
        self.assertIsNone(sessao['etapa'])
        self.assertNotIn('unifood:bot:sessao:9002', fake_redis.dados)

    def test_fallback_em_memoria_quando_redis_falha(self):
        redis_quebrado = MagicMock()
        redis_quebrado.setex.side_effect = redis.RedisError('redis fora do ar')
        redis_quebrado.get.side_effect = redis.RedisError('redis fora do ar')

        store = RedisSessionStore(redis_url='redis://fake:6379/0', redis_client=redis_quebrado)
        store.salvar(9003, {'etapa': 'cadastro_nome', 'cadastro': {}, 'carrinho': {10: 1}, 'acao_pendente': None})

        recuperada = store.carregar(9003)
        self.assertEqual(recuperada['etapa'], 'cadastro_nome')
        self.assertEqual(recuperada['carrinho'], {10: 1})


if __name__ == '__main__':
    unittest.main()
