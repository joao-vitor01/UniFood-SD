from datetime import datetime, timedelta
import hashlib
import hmac
import json
import logging
import re
import socket
import time
import urllib.error
import urllib.request
import uuid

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


def _extrair_dados_pix_order(dados):
    """Extrai dados de Pix da resposta da Orders API (/v1/orders)."""
    transactions = dados.get('transactions') or {}
    payments = transactions.get('payments') or []
    primeiro_pag = payments[0] if payments else {}
    pm = primeiro_pag.get('payment_method') or {}
    poi = (primeiro_pag.get('point_of_interaction') or {}).get('transaction_data') or {}

    return {
        'qr_code': pm.get('qr_code') or poi.get('qr_code') or '',
        'qr_code_base64': pm.get('qr_code_base64') or poi.get('qr_code_base64') or '',
        'ticket_url': pm.get('ticket_url') or poi.get('ticket_url') or '',
        'date_of_expiration': primeiro_pag.get('date_of_expiration') or dados.get('date_of_expiration'),
        'payment_status': (primeiro_pag.get('status') or '').lower(),
    }


def _eh_erro_idempotencia_inconsistente(exc):
    if exc.status_code != 409 or not isinstance(exc.payload, dict):
        return False
    erros = exc.payload.get('errors') or []
    return any(isinstance(e, dict) and e.get('code') == 'order_inconsistent_state' for e in erros)


def criar_cobranca_pix(pedido, max_tentativas_qr=5, intervalo_qr_segundos=1.0):
    """Cria (ou reaproveita) uma ordem Pix na Orders API (/v1/orders) do Mercado Pago."""
    pagamento = pedido.pagamento
    if pagamento.external_id and pagamento.qr_code:
        return pagamento

    minutos = max(1, int(getattr(settings, 'MERCADOPAGO_PIX_EXPIRATION_MINUTES', 30)))
    expira_em = timezone.now() + timedelta(minutes=minutos)
    valor_str = f'{round(pedido.total, 2):.2f}'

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
        'type': 'online',
        'processing_mode': 'automatic',
        'total_amount': valor_str,
        'description': f'UniFood - Pedido {pedido.codigo_retirada}',
        'external_reference': str(pedido.id),
        'payer': payer,
        'transactions': {
            'payments': [
                {
                    'amount': valor_str,
                    'expiration_time': f'PT{minutos}M',
                    'payment_method': {
                        'id': 'pix',
                        'type': 'bank_transfer',
                    },
                }
            ]
        },
    }

    # Envia X-Idempotency-Key fixa por pedido para evitar cobrança duplicada em retentativas de rede.
    # Se uma chave antiga ficou presa em estado inconsistente (HTTP 409), retenta 1 vez com nova chave.
    chave_idempotencia = f'unifood-pedido-{pedido.id}'
    try:
        dados = _requisicao_mercadopago(
            'POST',
            '/v1/orders',
            payload=payload,
            extra_headers={'X-Idempotency-Key': chave_idempotencia},
        )
    except ErroMercadoPago as exc:
        if not _eh_erro_idempotencia_inconsistente(exc):
            raise
        nova_chave = f'unifood-pedido-{pedido.id}-{uuid.uuid4().hex[:8]}'
        logger.info('Retentando criação de ordem Pix para pedido #%s com nova chave de idempotência.', pedido.id)
        dados = _requisicao_mercadopago(
            'POST',
            '/v1/orders',
            payload=payload,
            extra_headers={'X-Idempotency-Key': nova_chave},
        )

    external_id = str(dados.get('id') or '')
    pix_info = _extrair_dados_pix_order(dados)

    # A Orders API pode operar em automatic_async e levar ~2-4s para preencher o QR Code Pix
    if external_id and not pix_info['qr_code']:
        for _ in range(max_tentativas_qr):
            time.sleep(intervalo_qr_segundos)
            try:
                dados = consultar_cobranca(external_id)
            except ErroMercadoPago:
                break
            pix_info = _extrair_dados_pix_order(dados)
            if pix_info['qr_code']:
                break

    pagamento.external_id = external_id
    pagamento.qr_code = pix_info['qr_code']
    pagamento.qr_code_base64 = pix_info['qr_code_base64']
    pagamento.ticket_url = pix_info['ticket_url']
    pagamento.expira_em = _parse_data_mp(pix_info['date_of_expiration']) or expira_em
    pagamento.save(
        update_fields=['external_id', 'qr_code', 'qr_code_base64', 'ticket_url', 'expira_em']
    )

    order_status = (dados.get('status') or '').lower()
    if order_status in ('processed', 'paid', 'approved') or pix_info['payment_status'] in ('processed', 'approved'):
        confirmar_pagamento(pagamento)
        pagamento.refresh_from_db()

    return pagamento


def consultar_cobranca(external_id):
    """Consulta o status real de uma ordem diretamente na Orders API (/v1/orders/{id})."""
    identificador = str(external_id or '').strip()
    if not identificador:
        raise ErroMercadoPago('Identificador de cobrança inválido.')
    return _requisicao_mercadopago('GET', f'/v1/orders/{identificador}')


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
    pix_info = _extrair_dados_pix_order(dados)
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

    # Preenche QR Code / Copia-e-Cola caso tenham chegado de forma assíncrona via webhook
    campos_pix = []
    if mp_id and not pagamento.external_id:
        pagamento.external_id = mp_id
        campos_pix.append('external_id')
    if pix_info['qr_code'] and not pagamento.qr_code:
        pagamento.qr_code = pix_info['qr_code']
        campos_pix.append('qr_code')
    if pix_info['qr_code_base64'] and not pagamento.qr_code_base64:
        pagamento.qr_code_base64 = pix_info['qr_code_base64']
        campos_pix.append('qr_code_base64')
    if pix_info['ticket_url'] and not pagamento.ticket_url:
        pagamento.ticket_url = pix_info['ticket_url']
        campos_pix.append('ticket_url')
    expira_mp = _parse_data_mp(pix_info['date_of_expiration'])
    if expira_mp and not pagamento.expira_em:
        pagamento.expira_em = expira_mp
        campos_pix.append('expira_em')
    if campos_pix:
        pagamento.save(update_fields=campos_pix)

    alterado = False
    if mp_status in ('processed', 'paid', 'approved') or pix_info['payment_status'] in ('processed', 'approved'):
        alterado = confirmar_pagamento(pagamento, external_id=mp_id)
    elif mp_status in ('failed', 'canceled', 'cancelled', 'expired', 'rejected', 'refunded', 'charged_back'):
        alterado = recusar_pagamento(pagamento)

    pagamento.refresh_from_db()
    return {
        'encontrado': True,
        'pagamento': pagamento,
        'mp_status': mp_status,
        'alterado': alterado,
    }
