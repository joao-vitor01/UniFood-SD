from decimal import Decimal
import re
import unicodedata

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
