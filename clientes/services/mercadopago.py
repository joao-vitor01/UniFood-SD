from datetime import datetime, timedelta
import hashlib
import hmac
import json
import logging
import re
import socket
import urllib.error
import urllib.request

from django.conf import settings
from django.utils import timezone

from clientes.models import Pagamento
from clientes.services.pedidos import confirmar_pagamento, recusar_pagamento

logger = logging.getLogger(__name__)

MERCADOPAGO_API_BASE = 'https://api.mercadopago.com'
HTTP_TIMEOUT_SECONDS = 10


class ErroMercadoPago(Exception):
    """Erro na comunicação ou resposta da API do Mercado Pago."""

    def __init__(self, mensagem, status_code=None, payload=None):
        super().__init__(mensagem)
        self.status_code = status_code
        self.payload = payload


def mercadopago_configurado():
    return bool(getattr(settings, 'MERCADOPAGO_ACCESS_TOKEN', '').strip())


def _formatar_data_mp(dt):
    """Formata datetime no padrão ISO-8601 com milissegundos exigido pelo Mercado Pago."""
    local_dt = timezone.localtime(dt)
    tz_str = local_dt.strftime('%z')
    tz_fmt = f'{tz_str[:3]}:{tz_str[3:]}' if len(tz_str) == 5 else '-03:00'
    return local_dt.strftime('%Y-%m-%dT%H:%M:%S.000') + tz_fmt


def _parse_data_mp(valor):
    if not valor or not isinstance(valor, str):
        return None
    normalizado = valor.strip()
    if normalizado.endswith('Z'):
        normalizado = normalizado[:-1] + '+00:00'
    try:
        dt = datetime.fromisoformat(normalizado)
    except ValueError:
        return None
    if timezone.is_naive(dt):
        return timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def _requisicao_mercadopago(method, path, payload=None, extra_headers=None):
    token = getattr(settings, 'MERCADOPAGO_ACCESS_TOKEN', '').strip()
    if not token:
        raise ErroMercadoPago('MERCADOPAGO_ACCESS_TOKEN não está configurado.')

    url = f'{MERCADOPAGO_API_BASE}{path}'
    headers = {
        'Authorization': f'Bearer {token}',
        'Accept': 'application/json',
    }
    data = None
    if payload is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(payload).encode('utf-8')
    if extra_headers:
        headers.update(extra_headers)

    req = urllib.request.Request(url, data=data, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:
            corpo = resp.read().decode('utf-8') or '{}'
            return json.loads(corpo)
    except urllib.error.HTTPError as exc:
        corpo_erro = exc.read().decode('utf-8', errors='replace')
        payload_erro = None
        try:
            payload_erro = json.loads(corpo_erro) if corpo_erro else None
        except json.JSONDecodeError:
            payload_erro = None
        logger.warning('Mercado Pago HTTP %s em %s %s: %s', exc.code, method, path, corpo_erro[:300])
        raise ErroMercadoPago(
            f'Mercado Pago retornou HTTP {exc.code}.',
            status_code=exc.code,
            payload=payload_erro,
        ) from exc
    except (urllib.error.URLError, socket.timeout, OSError) as exc:
        logger.warning('Falha de rede ao chamar Mercado Pago (%s %s): %s', method, path, exc)
        raise ErroMercadoPago('Não foi possível conectar à API do Mercado Pago.') from exc
    except json.JSONDecodeError as exc:
        raise ErroMercadoPago('Resposta inválida da API do Mercado Pago.') from exc


def criar_cobranca_pix(pedido):
    """Cria (ou reaproveita) uma cobrança Pix no Mercado Pago para o pedido."""
    pagamento = pedido.pagamento
    if pagamento.external_id and pagamento.qr_code:
        return pagamento

    minutos = getattr(settings, 'MERCADOPAGO_PIX_EXPIRATION_MINUTES', 30)
    expira_em = timezone.now() + timedelta(minutes=minutos)

    cliente = pedido.cliente
    partes_nome = (cliente.nome or 'Cliente UniFood').strip().split()
    first_name = partes_nome[0]
    last_name = ' '.join(partes_nome[1:]) or first_name
    cpf_digitos = re.sub(r'[^0-9]', '', cliente.cpf or '')

    payer = {
        'email': cliente.email,
        'first_name': first_name,
        'last_name': last_name,
    }
    if len(cpf_digitos) == 11:
        payer['identification'] = {
            'type': 'CPF',
            'number': cpf_digitos,
        }

    payload = {
        'transaction_amount': float(round(pedido.total, 2)),
        'description': f'UniFood - Pedido {pedido.codigo_retirada}',
        'payment_method_id': 'pix',
        'external_reference': str(pedido.id),
        'date_of_expiration': _formatar_data_mp(expira_em),
        'payer': payer,
    }

    notification_url = getattr(settings, 'MERCADOPAGO_NOTIFICATION_URL', '').strip()
    if notification_url:
        payload['notification_url'] = notification_url

    # Envia X-Idempotency-Key fixa por pedido para evitar cobrança duplicada em retentativas de rede
    dados = _requisicao_mercadopago(
        'POST',
        '/v1/payments',
        payload=payload,
        extra_headers={'X-Idempotency-Key': f'unifood-pedido-{pedido.id}'},
    )

    tx_data = (dados.get('point_of_interaction') or {}).get('transaction_data') or {}
    pagamento.external_id = str(dados.get('id') or '')
    pagamento.qr_code = tx_data.get('qr_code') or ''
    pagamento.qr_code_base64 = tx_data.get('qr_code_base64') or ''
    pagamento.ticket_url = tx_data.get('ticket_url') or ''
    pagamento.expira_em = _parse_data_mp(dados.get('date_of_expiration')) or expira_em
    pagamento.save(
        update_fields=['external_id', 'qr_code', 'qr_code_base64', 'ticket_url', 'expira_em']
    )

    if (dados.get('status') or '').lower() == 'approved':
        confirmar_pagamento(pagamento)
        pagamento.refresh_from_db()

    return pagamento


def consultar_cobranca(external_id):
    """Consulta o status real de um pagamento diretamente na API do Mercado Pago."""
    identificador = str(external_id or '').strip()
    if not identificador:
        raise ErroMercadoPago('Identificador de cobrança inválido.')
    return _requisicao_mercadopago('GET', f'/v1/payments/{identificador}')


def validar_assinatura_webhook(request, data_id=''):
    """Valida o header x-signature (HMAC-SHA256) enviado pelo Mercado Pago."""
    secret = getattr(settings, 'MERCADOPAGO_WEBHOOK_SECRET', '').strip()
    if not secret:
        return True

    assinatura_header = request.META.get('HTTP_X_SIGNATURE', '').strip()
    request_id = request.META.get('HTTP_X_REQUEST_ID', '').strip()
    if not assinatura_header:
        return False

    partes = {}
    for trecho in assinatura_header.split(','):
        if '=' not in trecho:
            continue
        chave, valor = trecho.split('=', 1)
        partes[chave.strip()] = valor.strip()

    ts = partes.get('ts')
    v1 = partes.get('v1')
    if not ts or not v1:
        return False

    id_normalizado = str(data_id or request.GET.get('data.id') or '').strip()
    if id_normalizado and id_normalizado.isalnum():
        id_normalizado = id_normalizado.lower()

    # Monta o manifesto exatamente na ordem oficial do Mercado Pago (id -> request-id -> ts)
    segmentos = []
    if id_normalizado:
        segmentos.append(f'id:{id_normalizado};')
    if request_id:
        segmentos.append(f'request-id:{request_id};')
    segmentos.append(f'ts:{ts};')
    manifest = ''.join(segmentos)

    esperado = hmac.new(
        secret.encode('utf-8'),
        manifest.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(esperado, v1)


def processar_notificacao_pagamento(external_id):
    """Valida a cobrança na origem (Mercado Pago) e sincroniza o status local de forma idempotente."""
    # Nunca confiamos só no JSON do webhook: consultamos o status real direto na API do Mercado Pago
    dados = consultar_cobranca(external_id)
    mp_id = str(dados.get('id') or external_id)
    mp_status = (dados.get('status') or '').lower()
    external_reference = str(dados.get('external_reference') or '').strip()

    pagamento = Pagamento.objects.select_related('pedido').filter(external_id=mp_id).first()
    if pagamento is None and external_reference.isdigit():
        pagamento = (
            Pagamento.objects.select_related('pedido')
            .filter(pedido_id=int(external_reference))
            .first()
        )

    if pagamento is None:
        return {
            'encontrado': False,
            'pagamento': None,
            'mp_status': mp_status,
            'alterado': False,
        }

    alterado = False
    if mp_status == 'approved':
        alterado = confirmar_pagamento(pagamento, external_id=mp_id)
    elif mp_status in ('rejected', 'cancelled', 'refunded', 'charged_back'):
        alterado = recusar_pagamento(pagamento)

    pagamento.refresh_from_db()
    return {
        'encontrado': True,
        'pagamento': pagamento,
        'mp_status': mp_status,
        'alterado': alterado,
    }
