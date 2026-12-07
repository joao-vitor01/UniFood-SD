import base64
import binascii
from decimal import Decimal
import html
import re
import unicodedata
import uuid

from api_client import UnifoodApiError
from sessions import InMemorySessionStore

EMAIL_REGEX = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


def formatar_moeda(valor):
    quantia = Decimal(str(valor)).quantize(Decimal('0.01'))
    return f'R$ {quantia:.2f}'.replace('.', ',')


def cpf_valido(valor):
    digitos = re.sub(r'[^0-9]', '', str(valor or ''))
    if len(digitos) != 11 or len(set(digitos)) == 1:
        return False
    for i in range(9, 11):
        soma = sum(int(digitos[num]) * ((i + 1) - num) for num in range(0, i))
        digito = ((soma * 10) % 11) % 10
        if digito != int(digitos[i]):
            return False
    return True


def emoji_categoria(nome):
    normalizado = ''.join(
        ch for ch in unicodedata.normalize('NFD', (nome or '').lower())
        if unicodedata.category(ch) != 'Mn'
    )
    mapa = (
        ('salgad', '🥟'),
        ('bebid', '🥤'),
        ('suco', '🧃'),
        ('cafe', '☕'),
        ('doce', '🧁'),
        ('sobremes', '🍰'),
        ('bolo', '🍰'),
        ('refeic', '🍛'),
        ('marmit', '🍛'),
        ('prato', '🍛'),
        ('lanch', '🥪'),
        ('sanduich', '🥪'),
        ('hamburg', '🍔'),
        ('pizza', '🍕'),
        ('salad', '🥗'),
        ('frut', '🍓'),
        ('pao', '🥖'),
        ('paes', '🥖'),
        ('combo', '🎁'),
    )
    for chave, emoji in mapa:
        if chave in normalizado:
            return emoji
    return '🍽️'


def formatar_mensagem_status(dados):
    pedido_id = dados.get('pedido_id') or dados.get('id')
    codigo = dados.get('codigo_retirada', '')
    status = dados.get('status', '')
    status_label = dados.get('status_label', status)
    total = dados.get('total', '0.00')

    if status == 'recebido':
        return (
            f'📥 Pedido #{pedido_id} recebido na cantina!\n\n'
            f'🎟️ Código de retirada: {codigo}\n'
            f'💰 Total: {formatar_moeda(total)}\n\n'
            f'Fique tranquilo: avisaremos por aqui a cada atualização.'
        )
    if status == 'preparo':
        return (
            f'🧑‍🍳 Seu pedido #{pedido_id} ({codigo}) já está sendo preparado!\n'
            f'Logo mais avisamos quando ficar pronto.'
        )
    if status == 'pronto':
        return (
            f'🛍️ Seu pedido #{pedido_id} está PRONTO!\n\n'
            f'Passe no balcão da cantina e informe o código: {codigo}'
        )
    if status == 'entregue':
        return f'✅ Pedido #{pedido_id} ({codigo}) retirado. Bom apetite! 🍔'
    return f'ℹ️ Pedido #{pedido_id} ({codigo}) atualizado para: {status_label}'


def formatar_mensagem_pagamento_confirmado(dados):
    pedido_id = dados.get('pedido_id') or dados.get('id')
    codigo = dados.get('codigo_retirada', '')
    metodo = dados.get('metodo', 'PIX')
    total = dados.get('total', '0.00')
    return (
        f'✅ Pagamento confirmado ({metodo})!\n\n'
        f'🧾 Pedido #{pedido_id} • Código de retirada: {codigo}\n'
        f'💰 Total: {formatar_moeda(total)}\n\n'
        f'Seu pedido já está confirmado na fila da cantina!'
    )


class BotHandlers:
    """Fluxo conversacional do Telegram operando exclusivamente via API REST."""

    def __init__(self, api_client, telegram_client, session_store=None):
        self.api = api_client
        self.tg = telegram_client
        # Persistência desacoplada: em produção usa Redis com TTL; em testes usa memória
        self.session_store = session_store or InMemorySessionStore()
        # Cache temporário válido apenas durante o processamento de um único update
        self._sessoes_ativas = {}

    def limpar_sessoes(self):
        self._sessoes_ativas.clear()
        self.session_store.limpar_todas()

    def _sessao(self, chat_id):
        chave = str(chat_id)
        if chave not in self._sessoes_ativas:
            self._sessoes_ativas[chave] = self.session_store.carregar(chave)
        return self._sessoes_ativas[chave]

    def _buscar_cliente(self, chat_id):
        return self.api.buscar_cliente_por_canal(chat_id, canal='telegram')

    @staticmethod
    def _teclado_menu(sessao):
        total_itens = sum(sessao['carrinho'].values())
        botoes = [
            [{'text': '🍴 Ver cardápio', 'callback_data': 'cardapio'}],
        ]
        if total_itens > 0:
            botoes.append([{'text': f'🛒 Ver carrinho ({total_itens})', 'callback_data': 'carrinho'}])
        botoes.append([{'text': '📦 Meus pedidos', 'callback_data': 'pedidos'}])
        return {'inline_keyboard': botoes}

    def _enviar_menu(self, chat_id, cliente=None, prefixo=None):
        sessao = self._sessao(chat_id)
        if prefixo:
            saudacao = prefixo
        elif cliente:
            primeiro_nome = cliente['nome'].split()[0]
            saudacao = f'Oi, {primeiro_nome}! 🍔\nO que vai ser hoje na cantina?'
        else:
            saudacao = (
                'Olá! Bem-vindo ao UniFood 🍔\n\n'
                'Por aqui você vê o cardápio do dia, monta seu pedido '
                'e acompanha tudo até a retirada no balcão.\n\n'
                'Por onde quer começar?'
            )
        self.tg.send_message(chat_id, saudacao, reply_markup=self._teclado_menu(sessao))

    def _solicitar_identificacao(self, chat_id, acao_pendente):
        sessao = self._sessao(chat_id)
        sessao['etapa'] = None
        sessao['cadastro'] = {}
        sessao['acao_pendente'] = acao_pendente

        if acao_pendente == 'confirmar':
            intro = (
                'Quase lá! Para finalizar seu pedido e avisar quando ficar pronto, '
                'precisamos identificar quem está pedindo.\n\n'
                'Você já tem cadastro no UniFood?'
            )
        else:
            intro = (
                'Para mostrar seus pedidos, precisamos saber quem é você.\n\n'
                'Você já tem cadastro no UniFood?'
            )

        self.tg.send_message(
            chat_id,
            intro,
            reply_markup={'inline_keyboard': [
                [{'text': '🔗 Já tenho cadastro', 'callback_data': 'auth:vincular'}],
                [{'text': '✨ Criar minha conta', 'callback_data': 'auth:novo'}],
                [{'text': '⬅️ Voltar ao início', 'callback_data': 'menu'}],
            ]},
        )

    def _pos_identificacao(self, chat_id, cliente, prefixo):
        sessao = self._sessao(chat_id)
        acao = sessao.get('acao_pendente')
        sessao['acao_pendente'] = None

        if acao == 'confirmar' and sessao['carrinho']:
            self._enviar_carrinho(
                chat_id,
                prefixo=f'{prefixo}\n\nConfira os itens abaixo e toque em confirmar para enviar à cantina:\n\n',
            )
            return

        if acao == 'pedidos':
            self._enviar_meus_pedidos(chat_id, cliente, prefixo=f'{prefixo}\n\n')
            return

        self._enviar_menu(chat_id, cliente, prefixo=f'{prefixo}\n\nO que você gostaria de fazer agora?')

    def _enviar_cardapio(self, chat_id):
        sessao = self._sessao(chat_id)
        categorias = self.api.obter_cardapio()

        botoes = []
        for cat in categorias:
            produtos = cat.get('produtos') or []
            if produtos:
                emoji = emoji_categoria(cat['nome'])
                botoes.append([{
                    'text': f"{emoji} {cat['nome']} ({len(produtos)})",
                    'callback_data': f"cat:{cat['id']}",
                }])

        if not botoes:
            self.tg.send_message(
                chat_id,
                'Poxa, estamos sem itens disponíveis no estoque agora. Tente novamente mais tarde!',
                reply_markup=self._teclado_menu(sessao),
            )
            return

        total_itens = sum(sessao['carrinho'].values())
        if total_itens > 0:
            botoes.append([{'text': f'🛒 Ver carrinho ({total_itens})', 'callback_data': 'carrinho'}])
        botoes.append([{'text': '⬅️ Voltar ao início', 'callback_data': 'menu'}])

        self.tg.send_message(
            chat_id,
            '🍴 Cardápio de hoje\nEscolha uma categoria para ver o que tem fresquinho:',
            reply_markup={'inline_keyboard': botoes},
        )

    def _enviar_produtos_categoria(self, chat_id, categoria_id):
        sessao = self._sessao(chat_id)
        categorias = self.api.obter_cardapio(categoria_id=categoria_id)
        if not categorias:
            self.tg.send_message(
                chat_id,
                'Os itens dessa categoria acabaram por enquanto. Que tal olhar outra categoria?',
                reply_markup={'inline_keyboard': [[{'text': '⬅️ Ver outras categorias', 'callback_data': 'cardapio'}]]},
            )
            return

        categoria = categorias[0]
        botoes = []
        for prod in categoria.get('produtos', []):
            rotulo = f"{prod['nome']} • {formatar_moeda(prod['preco'])} ({prod['estoque']} disp.)"
            botoes.append([{'text': rotulo, 'callback_data': f"add:{prod['id']}"}])

        total_itens = sum(sessao['carrinho'].values())
        rodape = [{'text': '⬅️ Categorias', 'callback_data': 'cardapio'}]
        if total_itens > 0:
            rodape.append({'text': f'🛒 Carrinho ({total_itens})', 'callback_data': 'carrinho'})
        botoes.append(rodape)

        emoji = emoji_categoria(categoria['nome'])
        self.tg.send_message(
            chat_id,
            f"{emoji} {categoria['nome']}\nToque no item que você quer adicionar ao carrinho:",
            reply_markup={'inline_keyboard': botoes},
        )

    def _buscar_produto_no_cardapio(self, produto_id):
        for cat in self.api.obter_cardapio():
            for prod in cat.get('produtos', []):
                if prod['id'] == produto_id:
                    return prod
        return None

    def _adicionar_item(self, chat_id, produto_id):
        sessao = self._sessao(chat_id)
        produto = self._buscar_produto_no_cardapio(produto_id)
        if not produto:
            self.tg.send_message(
                chat_id,
                'Esse item não está disponível em estoque agora. Que tal escolher outro?',
                reply_markup={'inline_keyboard': [[{'text': '🍴 Ver cardápio', 'callback_data': 'cardapio'}]]},
            )
            return

        atual = sessao['carrinho'].get(produto_id, 0)
        disponivel = produto['estoque']
        if disponivel <= atual:
            self.tg.send_message(
                chat_id,
                f"⚠️ Você já adicionou todo o estoque disponível de {produto['nome']} ({disponivel} un.).",
                reply_markup={'inline_keyboard': [
                    [{'text': '🛒 Ver carrinho', 'callback_data': 'carrinho'}],
                    [{'text': '🍴 Ver outros itens', 'callback_data': 'cardapio'}],
                ]},
            )
            return

        sessao['carrinho'][produto_id] = atual + 1
        # Carrinho alterado gera nova chave de idempotência na próxima confirmação
        sessao['checkout_key'] = None
        qtd_item = sessao['carrinho'][produto_id]
        total_itens = sum(sessao['carrinho'].values())

        self.tg.send_message(
            chat_id,
            f"✅ {produto['nome']} foi pro carrinho! ({qtd_item}x no total)\nO que prefere fazer agora?",
            reply_markup={'inline_keyboard': [
                [{'text': f"➕ Adicionar mais 1 ({produto['nome']})", 'callback_data': f'add:{produto_id}'}],
                [{'text': f'🛒 Revisar e pedir ({total_itens})', 'callback_data': 'carrinho'}],
                [{'text': '🍴 Continuar olhando o cardápio', 'callback_data': 'cardapio'}],
            ]},
        )

    def _enviar_carrinho(self, chat_id, prefixo=''):
        sessao = self._sessao(chat_id)
        carrinho = sessao['carrinho']
        if not carrinho:
            self.tg.send_message(
                chat_id,
                f'{prefixo}🛒 Seu carrinho ainda está vazio.\nQue tal escolher algo no cardápio?',
                reply_markup={'inline_keyboard': [
                    [{'text': '🍴 Ver cardápio', 'callback_data': 'cardapio'}],
                    [{'text': '⬅️ Voltar ao início', 'callback_data': 'menu'}],
                ]},
            )
            return

        produtos_por_id = {}
        for cat in self.api.obter_cardapio():
            for prod in cat.get('produtos', []):
                produtos_por_id[prod['id']] = prod

        linhas = [f'{prefixo}🛒 Resumo do seu pedido:\n']
        total = Decimal('0.00')
        for produto_id, qtd in carrinho.items():
            prod = produtos_por_id.get(produto_id)
            if not prod:
                linhas.append(f'• {qtd}x Item #{produto_id} (sem estoque)')
                continue
            subtotal = Decimal(str(prod['preco'])) * qtd
            total += subtotal
            linhas.append(f"• {qtd}x {prod['nome']} — {formatar_moeda(subtotal)}")

        linhas.append(f'\n💰 Total: {formatar_moeda(total)}')
        linhas.append('\nEscolha como deseja pagar:')
        self.tg.send_message(
            chat_id,
            '\n'.join(linhas),
            reply_markup={'inline_keyboard': [
                [{'text': '⚡ Pagar com Pix', 'callback_data': 'confirmar:pix'}],
                [{'text': '🏪 Pagar no Balcão', 'callback_data': 'confirmar:balcao'}],
                [{'text': '🍴 Adicionar mais itens', 'callback_data': 'cardapio'}],
                [{'text': '🗑️ Esvaziar carrinho', 'callback_data': 'limpar'}],
            ]},
        )

    def _confirmar_pedido(self, chat_id, cliente, metodo_pagamento='PIX'):
        sessao = self._sessao(chat_id)
        carrinho = dict(sessao['carrinho'])
        if not carrinho:
            self._enviar_carrinho(chat_id)
            return

        # Chave de idempotência estável por tentativa de checkout (evita pedido duplo em retentativas)
        if not sessao.get('checkout_key'):
            sessao['checkout_key'] = f'tg-{chat_id}-{uuid.uuid4().hex[:16]}'

        try:
            pedido = self.api.criar_pedido(
                cliente['id'],
                carrinho,
                metodo_pagamento=metodo_pagamento,
                idempotency_key=sessao['checkout_key'],
            )
        except UnifoodApiError as exc:
            if exc.codigo == 'estoque_insuficiente':
                self.tg.send_message(
                    chat_id,
                    f'⚠️ Ops! Um item acabou antes de fecharmos seu pedido:\n{exc.mensagem}\n\n'
                    'Você pode esvaziar o carrinho e montar outro rapidinho.',
                    reply_markup={'inline_keyboard': [
                        [{'text': '🗑️ Esvaziar carrinho', 'callback_data': 'limpar'}],
                        [{'text': '🍴 Ver cardápio', 'callback_data': 'cardapio'}],
                    ]},
                )
            else:
                self.tg.send_message(
                    chat_id,
                    f'⚠️ Não conseguimos concluir o pedido agora: {exc.mensagem}',
                    reply_markup=self._teclado_menu(sessao),
                )
            return

        sessao['carrinho'].clear()
        sessao['checkout_key'] = None
        pagamento = pedido.get('pagamento') or {}
        qr_code = (pagamento.get('qr_code') or '').strip()
        qr_code_base64 = (pagamento.get('qr_code_base64') or '').strip()

        if qr_code:
            self.tg.send_message(chat_id, formatar_mensagem_status(pedido))
            if qr_code_base64:
                try:
                    foto = base64.b64decode(qr_code_base64)
                    self.tg.send_photo(
                        chat_id,
                        foto,
                        caption=(
                            f"📲 QR Code Pix • Pedido {pedido.get('codigo_retirada', '')} "
                            f"({formatar_moeda(pedido.get('total', '0.00'))})"
                        ),
                    )
                except (binascii.Error, ValueError):
                    pass

            codigo_escapado = html.escape(qr_code)
            self.tg.send_message(
                chat_id,
                '⚡ <b>Pix Copia e Cola</b> (toque no código abaixo para copiar):\n\n'
                f'<code>{codigo_escapado}</code>\n\n'
                'Assim que o pagamento compensar, avisaremos automaticamente por aqui!',
                parse_mode='HTML',
                reply_markup=self._teclado_menu(sessao),
            )
            return

        mensagem_confirmacao = formatar_mensagem_status(pedido)
        if metodo_pagamento == 'Balcão':
            mensagem_confirmacao += '\n\n🏪 Forma de pagamento: no balcão ao retirar o pedido.'

        self.tg.send_message(
            chat_id,
            mensagem_confirmacao,
            reply_markup=self._teclado_menu(sessao),
        )

    def _enviar_meus_pedidos(self, chat_id, cliente, prefixo=''):
        sessao = self._sessao(chat_id)
        pedidos = self.api.listar_pedidos_cliente(cliente['id'], limite=5)

        if not pedidos:
            self.tg.send_message(
                chat_id,
                f'{prefixo}📦 Você ainda não fez nenhum pedido por aqui.\nBateu a fome? Dá uma olhada no cardápio!',
                reply_markup=self._teclado_menu(sessao),
            )
            return

        linhas = [f'{prefixo}📦 Seus últimos pedidos:\n']
        for p in pedidos:
            linhas.append(
                f"• #{p['id']} ({p['codigo_retirada']}) • "
                f"{p['status_label']} • {formatar_moeda(p['total'])}"
            )

        self.tg.send_message(
            chat_id,
            '\n'.join(linhas),
            reply_markup=self._teclado_menu(sessao),
        )

    def _processar_identificacao(self, chat_id, texto):
        sessao = self._sessao(chat_id)
        etapa = sessao['etapa']

        if etapa == 'vincular_cpf':
            if not cpf_valido(texto):
                self.tg.send_message(
                    chat_id,
                    'Ops, esse CPF não parece válido. Digite os 11 números (ex.: 123.456.789-00):',
                )
                return

            try:
                cliente = self.api.vincular_canal(texto, chat_id, canal='telegram')
            except UnifoodApiError as exc:
                if exc.codigo == 'cliente_nao_encontrado':
                    self.tg.send_message(
                        chat_id,
                        'Não encontramos nenhuma conta com esse CPF.\n'
                        'Confira os números e tente novamente, ou crie sua conta agora em 30 segundos:',
                        reply_markup={'inline_keyboard': [
                            [{'text': '✨ Criar minha conta', 'callback_data': 'auth:novo'}],
                            [{'text': '⬅️ Voltar ao início', 'callback_data': 'menu'}],
                        ]},
                    )
                elif exc.codigo in ('cpf_ja_vinculado', 'canal_em_uso'):
                    self.tg.send_message(
                        chat_id,
                        '⚠️ Esse CPF já está conectado a outro Telegram.\n'
                        'Se achar que é um engano, fale com a equipe da cantina.',
                    )
                else:
                    self.tg.send_message(chat_id, f'⚠️ {exc.mensagem}')
                return

            sessao['etapa'] = None
            sessao['cadastro'] = {}
            primeiro_nome = cliente['nome'].split()[0]
            self._pos_identificacao(
                chat_id,
                cliente,
                prefixo=f'✅ Tudo certo, {primeiro_nome}! Sua conta foi vinculada.',
            )
            return

        if etapa == 'cadastro_nome':
            nome = texto.strip()
            if len(nome) < 2:
                self.tg.send_message(chat_id, 'Esse nome ficou curtinho demais. Como podemos te chamar?')
                return
            sessao['cadastro']['nome'] = nome
            sessao['etapa'] = 'cadastro_cpf'
            self.tg.send_message(
                chat_id,
                f'Prazer, {nome.split()[0]}! 👋\n\n'
                'Passo 2 de 3 — Qual é o seu CPF? (pode digitar só os 11 números)',
            )
            return

        if etapa == 'cadastro_cpf':
            if not cpf_valido(texto):
                self.tg.send_message(
                    chat_id,
                    'Ops, esse CPF não parece válido. Digite os 11 números (ex.: 123.456.789-00):',
                )
                return
            sessao['cadastro']['cpf'] = re.sub(r'[^0-9]', '', texto)
            sessao['etapa'] = 'cadastro_email'
            self.tg.send_message(
                chat_id,
                'Passo 3 de 3 — Por último, qual é o seu melhor e-mail?',
            )
            return

        if etapa == 'cadastro_email':
            email = texto.strip().lower()
            if not EMAIL_REGEX.match(email):
                self.tg.send_message(
                    chat_id,
                    'Esse e-mail não parece válido. Tente novamente (ex.: nome@email.com):',
                )
                return

            try:
                cliente = self.api.criar_cliente(
                    nome=sessao['cadastro']['nome'],
                    cpf=sessao['cadastro']['cpf'],
                    email=email,
                    identificador=chat_id,
                    canal='telegram',
                )
            except UnifoodApiError as exc:
                if exc.codigo == 'cpf_duplicado':
                    sessao['etapa'] = 'cadastro_cpf'
                    self.tg.send_message(
                        chat_id,
                        'Parece que você já tem conta com esse CPF! 😊\n'
                        'Toque em "Já tenho cadastro" para vincular rapidinho, ou digite outro CPF:',
                        reply_markup={'inline_keyboard': [
                            [{'text': '🔗 Já tenho cadastro', 'callback_data': 'auth:vincular'}],
                            [{'text': '⬅️ Voltar ao início', 'callback_data': 'menu'}],
                        ]},
                    )
                elif exc.codigo == 'email_duplicado':
                    self.tg.send_message(
                        chat_id,
                        'Esse e-mail já está em uso em outra conta. Informe outro e-mail:',
                    )
                else:
                    self.tg.send_message(chat_id, f'⚠️ {exc.mensagem}')
                return

            sessao['etapa'] = None
            sessao['cadastro'] = {}
            primeiro_nome = cliente['nome'].split()[0]
            self._pos_identificacao(
                chat_id,
                cliente,
                prefixo=f'🎉 Conta criada! Seja bem-vindo(a), {primeiro_nome}!',
            )

    def _processar_mensagem(self, mensagem):
        chat_id = (mensagem.get('chat') or {}).get('id')
        texto = (mensagem.get('text') or '').strip()
        if not chat_id or not texto:
            return

        sessao = self._sessao(chat_id)
        comando = texto.split()[0].lower()

        if comando in ('/start', '/menu'):
            sessao['etapa'] = None
            sessao['cadastro'] = {}
            sessao['acao_pendente'] = None
            cliente = self._buscar_cliente(chat_id)
            self._enviar_menu(chat_id, cliente)
            return

        if comando == '/cancelar':
            sessao['etapa'] = None
            sessao['cadastro'] = {}
            sessao['acao_pendente'] = None
            sessao['checkout_key'] = None
            sessao['carrinho'].clear()
            cliente = self._buscar_cliente(chat_id)
            self._enviar_menu(
                chat_id,
                cliente,
                prefixo='Tudo bem, limpamos tudo por aqui. Quando quiser, é só escolher uma opção abaixo:',
            )
            return

        if comando == '/cardapio':
            sessao['etapa'] = None
            self._enviar_cardapio(chat_id)
            return

        if comando == '/carrinho':
            sessao['etapa'] = None
            self._enviar_carrinho(chat_id)
            return

        if comando == '/pedidos':
            sessao['etapa'] = None
            cliente = self._buscar_cliente(chat_id)
            if cliente:
                self._enviar_meus_pedidos(chat_id, cliente)
            else:
                self._solicitar_identificacao(chat_id, 'pedidos')
            return

        if sessao['etapa']:
            self._processar_identificacao(chat_id, texto)
            return

        cliente = self._buscar_cliente(chat_id)
        self._enviar_menu(chat_id, cliente)

    def _processar_callback(self, callback_query):
        callback_id = callback_query.get('id')
        dados = (callback_query.get('data') or '').strip()
        mensagem = callback_query.get('message') or {}
        chat_id = (mensagem.get('chat') or {}).get('id')

        self.tg.answer_callback_query(callback_id)
        if not chat_id or not dados:
            return

        sessao = self._sessao(chat_id)

        if dados == 'menu':
            sessao['etapa'] = None
            sessao['cadastro'] = {}
            sessao['acao_pendente'] = None
            self._enviar_menu(chat_id, self._buscar_cliente(chat_id))
            return

        if dados == 'auth:vincular':
            cliente = self._buscar_cliente(chat_id)
            if cliente:
                self._pos_identificacao(chat_id, cliente, prefixo='✅ Sua conta já está vinculada por aqui!')
                return
            sessao['etapa'] = 'vincular_cpf'
            sessao['cadastro'] = {}
            self.tg.send_message(
                chat_id,
                'Ótimo! Digite o seu CPF (pode ser só os 11 números) para encontrarmos sua conta:',
            )
            return

        if dados == 'auth:novo':
            cliente = self._buscar_cliente(chat_id)
            if cliente:
                self._pos_identificacao(chat_id, cliente, prefixo='✅ Sua conta já está pronta para uso!')
                return
            sessao['etapa'] = 'cadastro_nome'
            sessao['cadastro'] = {}
            self.tg.send_message(
                chat_id,
                'Leva menos de 1 minuto! ✨\n\n'
                'Passo 1 de 3 — Qual é o seu nome completo?',
            )
            return

        if dados == 'cardapio':
            self._enviar_cardapio(chat_id)
            return

        if dados.startswith('cat:'):
            try:
                categoria_id = int(dados.split(':', 1)[1])
            except ValueError:
                self._enviar_cardapio(chat_id)
                return
            self._enviar_produtos_categoria(chat_id, categoria_id)
            return

        if dados.startswith('add:'):
            try:
                produto_id = int(dados.split(':', 1)[1])
            except ValueError:
                return
            self._adicionar_item(chat_id, produto_id)
            return

        if dados == 'carrinho':
            self._enviar_carrinho(chat_id)
            return

        if dados == 'limpar':
            sessao['carrinho'].clear()
            sessao['checkout_key'] = None
            self._enviar_menu(
                chat_id,
                self._buscar_cliente(chat_id),
                prefixo='🗑️ Carrinho esvaziado! Quer começar um novo pedido?',
            )
            return

        if dados in ('confirmar', 'confirmar:pix', 'confirmar:balcao'):
            if not sessao['carrinho']:
                self._enviar_carrinho(chat_id)
                return
            cliente = self._buscar_cliente(chat_id)
            if not cliente:
                self._solicitar_identificacao(chat_id, 'confirmar')
                return
            metodo = 'Balcão' if dados == 'confirmar:balcao' else 'PIX'
            self._confirmar_pedido(chat_id, cliente, metodo_pagamento=metodo)
            return

        if dados == 'pedidos':
            cliente = self._buscar_cliente(chat_id)
            if not cliente:
                self._solicitar_identificacao(chat_id, 'pedidos')
                return
            self._enviar_meus_pedidos(chat_id, cliente)

    def processar_update(self, update):
        if not isinstance(update, dict):
            return

        chat_id = None
        if 'callback_query' in update:
            chat_id = ((update['callback_query'].get('message') or {}).get('chat') or {}).get('id')
        elif 'message' in update:
            chat_id = (update['message'].get('chat') or {}).get('id')

        try:
            if 'callback_query' in update:
                self._processar_callback(update['callback_query'])
            elif 'message' in update:
                self._processar_mensagem(update['message'])
        except UnifoodApiError as exc:
            if chat_id:
                self.tg.send_message(chat_id, f'⚠️ {exc.mensagem}')
        finally:
            # Persiste todas as sessões tocadas no update (renovando o TTL) e libera a RAM
            for chave, sessao in list(self._sessoes_ativas.items()):
                self.session_store.salvar(chave, sessao)
            self._sessoes_ativas.clear()
