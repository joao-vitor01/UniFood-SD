import logging

import redis
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import connection, transaction
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from api.auth import require_api_key
from api.idempotency import (
    adquirir_ou_recuperar,
    extrair_idempotency_key,
    liberar_chave,
    registrar_sucesso,
)
from api.serializers import (
    canal_valido,
    ler_json,
    normalizar_cpf,
    serializar_categoria_cardapio,
    serializar_cliente,
    serializar_pedido,
)
from cantina.models import Categoria
from clientes.models import CanalCliente, Cliente, Pedido
from clientes.services import (
    ErroMercadoPago,
    ErroPedido,
    EstoqueInsuficienteError,
    criar_cobranca_pix,
    criar_pedido,
    listar_produtos_disponiveis,
    mercadopago_configurado,
)

logger = logging.getLogger(__name__)


# --- Catálogo e estoque (consumido pelo bot Telegram e integrações internas) ---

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
        categorias_payload.append(serializar_categoria_cardapio(categoria, disponiveis))

    return JsonResponse({'categorias': categorias_payload})


# --- Identificação, vínculo multicanal e cadastro de clientes ---

@require_api_key
@require_GET
def cliente_por_canal(request):
    canal = (request.GET.get('canal') or '').strip().lower()
    identificador = (request.GET.get('identificador') or '').strip()

    if not canal_valido(canal) or not identificador:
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
        'cliente': serializar_cliente(vinculo.cliente),
        'canal': vinculo.canal,
        'identificador': vinculo.identificador,
    })


@require_api_key
@require_POST
def vincular_canal(request):
    dados = ler_json(request)
    if dados is None:
        return JsonResponse({'erro': 'Corpo JSON inválido.'}, status=400)

    canal = (dados.get('canal') or '').strip().lower()
    identificador = str(dados.get('identificador') or '').strip()
    if not canal_valido(canal) or not identificador:
        return JsonResponse(
            {'erro': 'Informe um canal suportado e um identificador válido.'},
            status=400,
        )

    try:
        digitos, cpf_formatado = normalizar_cpf(dados.get('cpf'))
    except ValidationError:
        return JsonResponse({'erro': 'CPF inválido.', 'codigo': 'cpf_invalido'}, status=400)

    cliente = Cliente.objects.filter(cpf__in=[digitos, cpf_formatado]).first()
    if not cliente:
        return JsonResponse(
            {'erro': 'Cliente não encontrado para o CPF informado.', 'codigo': 'cliente_nao_encontrado'},
            status=404,
        )

    # Garante unicidade 1:1 entre (canal, identificador) e (cliente, canal)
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
        'cliente': serializar_cliente(cliente),
        'canal': canal,
        'identificador': identificador,
    })


@require_api_key
@require_POST
def criar_cliente(request):
    dados = ler_json(request)
    if dados is None:
        return JsonResponse({'erro': 'Corpo JSON inválido.'}, status=400)

    nome = (dados.get('nome') or '').strip()
    email = (dados.get('email') or '').strip().lower()
    canal = (dados.get('canal') or '').strip().lower()
    identificador = str(dados.get('identificador') or '').strip()

    if len(nome) < 2:
        return JsonResponse({'erro': 'Nome inválido.', 'codigo': 'nome_invalido'}, status=400)

    try:
        digitos, cpf_formatado = normalizar_cpf(dados.get('cpf'))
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
    if canal and not canal_valido(canal):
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

    return JsonResponse({'cliente': serializar_cliente(cliente)}, status=201)


# --- Pedidos (criação idempotente + cobrança Pix + consulta por cliente) ---

@require_api_key
@require_POST
def criar_pedido_api(request):
    chave_idempotencia, erro_chave = extrair_idempotency_key(request)
    if erro_chave:
        return JsonResponse(
            {'erro': erro_chave, 'codigo': 'idempotency_key_invalida'},
            status=400,
        )

    # Evita duplicação de pedidos em retentativas de rede ou cliques duplos
    lock_adquirido = False
    if chave_idempotencia:
        situacao, registro = adquirir_ou_recuperar(chave_idempotencia)
        if situacao == 'reproduzir':
            resp_cache = JsonResponse(registro['body'], status=registro.get('status_code', 201))
            resp_cache['Idempotency-Replayed'] = 'true'
            return resp_cache
        if situacao == 'em_andamento':
            return JsonResponse(
                {
                    'erro': 'Requisição com esta Idempotency-Key já está em processamento.',
                    'codigo': 'requisicao_em_andamento',
                },
                status=409,
            )
        lock_adquirido = situacao == 'adquirido'

    try:
        dados = ler_json(request)
        if dados is None:
            if lock_adquirido:
                liberar_chave(chave_idempotencia)
            return JsonResponse({'erro': 'Corpo JSON inválido.'}, status=400)

        cliente_id = dados.get('cliente_id')
        itens = dados.get('itens')
        metodo_pagamento = (dados.get('metodo_pagamento') or 'PIX').strip() or 'PIX'

        cliente = Cliente.objects.filter(pk=cliente_id).first() if cliente_id else None
        if not cliente:
            if lock_adquirido:
                liberar_chave(chave_idempotencia)
            return JsonResponse(
                {'erro': 'Cliente não encontrado.', 'codigo': 'cliente_nao_encontrado'},
                status=404,
            )

        try:
            pedido = criar_pedido(cliente, itens, metodo_pagamento=metodo_pagamento)
        except EstoqueInsuficienteError as exc:
            if lock_adquirido:
                liberar_chave(chave_idempotencia)
            return JsonResponse({'erro': str(exc), 'codigo': 'estoque_insuficiente'}, status=409)
        except ErroPedido as exc:
            if lock_adquirido:
                liberar_chave(chave_idempotencia)
            return JsonResponse({'erro': str(exc), 'codigo': 'pedido_invalido'}, status=400)

        pedido = (
            Pedido.objects.select_related('cliente', 'pagamento')
            .prefetch_related('itens__produto')
            .get(pk=pedido.pk)
        )

        # Gera a cobrança Pix no Mercado Pago mantendo degradação graciosa se o gateway oscilar
        aviso_pagamento = None
        if metodo_pagamento.upper() == 'PIX' and mercadopago_configurado():
            try:
                criar_cobranca_pix(pedido)
                pedido.pagamento.refresh_from_db()
            except ErroMercadoPago as exc:
                logger.warning('Falha ao gerar Pix no Mercado Pago para pedido #%s: %s', pedido.pk, exc)
                aviso_pagamento = (
                    'Não foi possível gerar o QR Code Pix agora. '
                    'Seu pedido foi mantido como pendente para pagamento no balcão.'
                )

        resposta = {'pedido': serializar_pedido(pedido)}
        if aviso_pagamento:
            resposta['aviso_pagamento'] = aviso_pagamento
        if lock_adquirido:
            registrar_sucesso(chave_idempotencia, 201, resposta)
        return JsonResponse(resposta, status=201)
    except Exception:
        if lock_adquirido:
            liberar_chave(chave_idempotencia)
        raise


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
    return JsonResponse({'pedidos': [serializar_pedido(p) for p in pedidos]})


# --- Monitoramento / Healthcheck (público sem expor dados sensíveis) ---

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
