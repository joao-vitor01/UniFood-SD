import json
import re

import redis
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import connection, transaction
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from api.auth import require_api_key
from cantina.models import Categoria
from clientes.models import CanalCliente, Cliente, Pedido, validar_cpf
from clientes.services import (
    ErroPedido,
    EstoqueInsuficienteError,
    criar_pedido,
    listar_produtos_disponiveis,
)


def _ler_json(request):
    try:
        dados = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return dados if isinstance(dados, dict) else None


def _normalizar_cpf(valor):
    digitos = re.sub(r'[^0-9]', '', str(valor or ''))
    validar_cpf(digitos)
    formatado = f'{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}'
    return digitos, formatado


def _canal_valido(canal):
    return canal in CanalCliente.Canal.values


def _serializar_cliente(cliente):
    return {
        'id': cliente.id,
        'nome': cliente.nome,
        'cpf': cliente.cpf,
        'email': cliente.email,
    }


def _serializar_pedido(pedido):
    pagamento = getattr(pedido, 'pagamento', None)
    return {
        'id': pedido.id,
        'codigo_retirada': pedido.codigo_retirada,
        'status': pedido.status,
        'status_label': pedido.get_status_display(),
        'total': f'{pedido.total:.2f}',
        'criado_em': pedido.criado_em.isoformat(),
        'pagamento_status': pagamento.status if pagamento else None,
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


@require_api_key
@require_GET
def cardapio(request):
    categoria_id_param = request.GET.get('categoria_id')
    categorias_qs = Categoria.objects.order_by('nome')
    if categoria_id_param is not None:
        try:
            categorias_qs = categorias_qs.filter(pk=int(categoria_id_param))
        except ValueError:
            return JsonResponse({'erro': 'categoria_id inválido.'}, status=400)

    categorias_payload = []
    for categoria in categorias_qs:
        disponiveis = listar_produtos_disponiveis(categoria_id=categoria.id)
        if not disponiveis:
            continue
        categorias_payload.append({
            'id': categoria.id,
            'nome': categoria.nome,
            'produtos': [
                {
                    'id': produto.id,
                    'nome': produto.nome,
                    'preco': f'{produto.preco:.2f}',
                    'estoque': qtd,
                }
                for produto, qtd in disponiveis
            ],
        })

    return JsonResponse({'categorias': categorias_payload})


@require_api_key
@require_GET
def cliente_por_canal(request):
    canal = (request.GET.get('canal') or '').strip().lower()
    identificador = (request.GET.get('identificador') or '').strip()

    if not _canal_valido(canal) or not identificador:
        return JsonResponse(
            {'erro': 'Parâmetros "canal" e "identificador" válidos são obrigatórios.'},
            status=400,
        )

    vinculo = (
        CanalCliente.objects.select_related('cliente')
        .filter(canal=canal, identificador=identificador)
        .first()
    )
    if not vinculo:
        return JsonResponse({'erro': 'Canal não vinculado.'}, status=404)

    return JsonResponse({
        'cliente': _serializar_cliente(vinculo.cliente),
        'canal': vinculo.canal,
        'identificador': vinculo.identificador,
    })


@require_api_key
@require_POST
def vincular_canal(request):
    dados = _ler_json(request)
    if dados is None:
        return JsonResponse({'erro': 'Corpo JSON inválido.'}, status=400)

    canal = (dados.get('canal') or '').strip().lower()
    identificador = str(dados.get('identificador') or '').strip()
    if not _canal_valido(canal) or not identificador:
        return JsonResponse(
            {'erro': 'Informe um canal suportado e um identificador válido.'},
            status=400,
        )

    try:
        digitos, cpf_formatado = _normalizar_cpf(dados.get('cpf'))
    except ValidationError:
        return JsonResponse({'erro': 'CPF inválido.', 'codigo': 'cpf_invalido'}, status=400)

    cliente = Cliente.objects.filter(cpf__in=[digitos, cpf_formatado]).first()
    if not cliente:
        return JsonResponse(
            {'erro': 'Cliente não encontrado para o CPF informado.', 'codigo': 'cliente_nao_encontrado'},
            status=404,
        )

    if CanalCliente.objects.filter(canal=canal, identificador=identificador).exclude(cliente=cliente).exists():
        return JsonResponse(
            {'erro': 'Este canal já está vinculado a outro cliente.', 'codigo': 'canal_em_uso'},
            status=409,
        )

    if CanalCliente.objects.filter(cliente=cliente, canal=canal).exclude(identificador=identificador).exists():
        return JsonResponse(
            {'erro': 'Este CPF já está vinculado a outra conta neste canal.', 'codigo': 'cpf_ja_vinculado'},
            status=409,
        )

    CanalCliente.objects.get_or_create(
        cliente=cliente,
        canal=canal,
        identificador=identificador,
    )
    return JsonResponse({
        'cliente': _serializar_cliente(cliente),
        'canal': canal,
        'identificador': identificador,
    })


@require_api_key
@require_POST
def criar_cliente(request):
    dados = _ler_json(request)
    if dados is None:
        return JsonResponse({'erro': 'Corpo JSON inválido.'}, status=400)

    nome = (dados.get('nome') or '').strip()
    email = (dados.get('email') or '').strip().lower()
    canal = (dados.get('canal') or '').strip().lower()
    identificador = str(dados.get('identificador') or '').strip()

    if len(nome) < 2:
        return JsonResponse({'erro': 'Nome inválido.', 'codigo': 'nome_invalido'}, status=400)

    try:
        digitos, cpf_formatado = _normalizar_cpf(dados.get('cpf'))
    except ValidationError:
        return JsonResponse({'erro': 'CPF inválido.', 'codigo': 'cpf_invalido'}, status=400)

    try:
        validate_email(email)
    except ValidationError:
        return JsonResponse({'erro': 'E-mail inválido.', 'codigo': 'email_invalido'}, status=400)

    if (canal and not identificador) or (identificador and not canal):
        return JsonResponse(
            {'erro': 'Informe "canal" e "identificador" juntos para vincular.', 'codigo': 'canal_incompleto'},
            status=400,
        )
    if canal and not _canal_valido(canal):
        return JsonResponse({'erro': 'Canal não suportado.', 'codigo': 'canal_invalido'}, status=400)

    if Cliente.objects.filter(cpf__in=[digitos, cpf_formatado]).exists():
        return JsonResponse(
            {'erro': 'Já existe um cadastro com esse CPF.', 'codigo': 'cpf_duplicado'},
            status=409,
        )
    if Cliente.objects.filter(email__iexact=email).exists():
        return JsonResponse(
            {'erro': 'Já existe um cadastro com esse e-mail.', 'codigo': 'email_duplicado'},
            status=409,
        )
    if canal and CanalCliente.objects.filter(canal=canal, identificador=identificador).exists():
        return JsonResponse(
            {'erro': 'Este canal já está vinculado a outro cliente.', 'codigo': 'canal_em_uso'},
            status=409,
        )

    with transaction.atomic():
        cliente = Cliente.objects.create(
            nome=nome,
            cpf=cpf_formatado,
            email=email,
        )
        if canal and identificador:
            CanalCliente.objects.create(
                cliente=cliente,
                canal=canal,
                identificador=identificador,
            )

    return JsonResponse({'cliente': _serializar_cliente(cliente)}, status=201)


@require_api_key
@require_POST
def criar_pedido_api(request):
    dados = _ler_json(request)
    if dados is None:
        return JsonResponse({'erro': 'Corpo JSON inválido.'}, status=400)

    cliente_id = dados.get('cliente_id')
    itens = dados.get('itens')
    metodo_pagamento = (dados.get('metodo_pagamento') or 'PIX').strip() or 'PIX'

    cliente = Cliente.objects.filter(pk=cliente_id).first() if cliente_id else None
    if not cliente:
        return JsonResponse(
            {'erro': 'Cliente não encontrado.', 'codigo': 'cliente_nao_encontrado'},
            status=404,
        )

    try:
        pedido = criar_pedido(cliente, itens, metodo_pagamento=metodo_pagamento)
    except EstoqueInsuficienteError as exc:
        return JsonResponse({'erro': str(exc), 'codigo': 'estoque_insuficiente'}, status=409)
    except ErroPedido as exc:
        return JsonResponse({'erro': str(exc), 'codigo': 'pedido_invalido'}, status=400)

    pedido = (
        Pedido.objects.select_related('pagamento')
        .prefetch_related('itens__produto')
        .get(pk=pedido.pk)
    )
    return JsonResponse({'pedido': _serializar_pedido(pedido)}, status=201)


@require_api_key
@require_GET
def listar_pedidos_cliente(request, cliente_id):
    cliente = Cliente.objects.filter(pk=cliente_id).first()
    if not cliente:
        return JsonResponse({'erro': 'Cliente não encontrado.'}, status=404)

    try:
        limite = int(request.GET.get('limite', 5))
    except ValueError:
        limite = 5
    limite = max(1, min(limite, 20))

    pedidos = (
        Pedido.objects.filter(cliente=cliente)
        .select_related('pagamento')
        .prefetch_related('itens__produto')
        .order_by('-criado_em')[:limite]
    )
    return JsonResponse({'pedidos': [_serializar_pedido(p) for p in pedidos]})


# Endpoint público intencionalmente: usado por healthchecks (Docker/CI) sem expor dados sensíveis
@require_GET
def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            cursor.fetchone()
        db_status = 'ok'
    except Exception:
        db_status = 'error'

    redis_url = getattr(settings, 'REDIS_URL', '')
    if not redis_url:
        redis_status = 'unconfigured'
    else:
        try:
            client = redis.Redis.from_url(
                redis_url,
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            client.ping()
            redis_status = 'ok'
        except Exception:
            redis_status = 'error'

    saudavel = db_status == 'ok' and redis_status in ('ok', 'unconfigured')
    return JsonResponse(
        {
            'status': 'ok' if saudavel else 'degraded',
            'checks': {
                'database': db_status,
                'redis': redis_status,
            },
        },
        status=200 if saudavel else 503,
    )
