import json
import re

from clientes.models import CanalCliente, validar_cpf


# --- Leitura e validação de payloads da API ---

def ler_json(request):
    """Decodifica o corpo JSON da requisição e garante que a raiz seja um objeto (dict)."""
    try:
        dados = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return dados if isinstance(dados, dict) else None


def normalizar_cpf(valor):
    """Extrai dígitos, valida os dígitos verificadores e devolve (somente_digitos, formatado)."""
    digitos = re.sub(r'[^0-9]', '', str(valor or ''))
    validar_cpf(digitos)
    formatado = f'{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}'
    return digitos, formatado


def canal_valido(canal):
    """Confirma se o canal informado (ex.: telegram, web) pertence aos canais suportados."""
    return canal in CanalCliente.Canal.values


# --- Serialização de modelos de domínio para contratos JSON da API v1 ---

def serializar_cliente(cliente):
    """Representação JSON padrão de um Cliente na API v1."""
    return {
        'id': cliente.id,
        'nome': cliente.nome,
        'cpf': cliente.cpf,
        'email': cliente.email,
    }


def serializar_categoria_cardapio(categoria, produtos_disponiveis):
    """Serializa uma categoria e apenas seus produtos com saldo positivo no estoque diário."""
    return {
        'id': categoria.id,
        'nome': categoria.nome,
        'produtos': [
            {
                'id': produto.id,
                'nome': produto.nome,
                'preco': f'{produto.preco:.2f}',
                'estoque': qtd,
            }
            for produto, qtd in produtos_disponiveis
        ],
    }


def serializar_pedido(pedido):
    """Serializa um Pedido completo (itens, total e dados Pix/Balcão do Pagamento)."""
    pagamento = getattr(pedido, 'pagamento', None)
    return {
        'id': pedido.id,
        'codigo_retirada': pedido.codigo_retirada,
        'status': pedido.status,
        'status_label': pedido.get_status_display(),
        'total': f'{pedido.total:.2f}',
        'criado_em': pedido.criado_em.isoformat(),
        'pagamento_status': pagamento.status if pagamento else None,
        'pagamento': {
            'status': pagamento.status,
            'status_label': pagamento.get_status_display(),
            'metodo': pagamento.metodo,
            'external_id': pagamento.external_id,
            'qr_code': pagamento.qr_code,
            'qr_code_base64': pagamento.qr_code_base64,
            'ticket_url': pagamento.ticket_url,
            'expira_em': pagamento.expira_em.isoformat() if pagamento.expira_em else None,
            'confirmado_em': pagamento.confirmado_em.isoformat() if pagamento.confirmado_em else None,
        } if pagamento else None,
        'itens': [
            {
                'produto_id': item.produto_id,
                'nome': item.produto.nome,
                'quantidade': item.quantidade,
                'preco_unitario': f'{item.produto.preco:.2f}',
                'subtotal': f'{item.subtotal:.2f}',
            }
            for item in pedido.itens.all()
        ],
    }
