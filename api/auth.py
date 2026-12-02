import hmac
from functools import wraps

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt


def require_api_key(view_func):
    """Protege endpoints da API REST interna exigindo header X-API-Key válido."""

    @csrf_exempt
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        esperada = getattr(settings, 'UNIFOOD_API_KEY', '')
        recebida = request.headers.get('X-API-Key', '')
        if not esperada or not recebida or not hmac.compare_digest(recebida, esperada):
            return JsonResponse(
                {'erro': 'Chave de API inválida ou ausente.'},
                status=401,
            )
        return view_func(request, *args, **kwargs)

    return _wrapped
