#!/usr/bin/env bash
set -euo pipefail

# Aguarda o banco de dados aceitar conexões (ex.: PostgreSQL em inicialização)
python - <<'PY'
import os
import sys
import time
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "unifood.settings")
django.setup()

from django.db import connections
from django.db.utils import OperationalError

for attempt in range(1, 31):
    try:
        connections["default"].ensure_connection()
        print("Banco de dados pronto.")
        sys.exit(0)
    except OperationalError as exc:
        print(f"Aguardando banco de dados ({attempt}/30): {exc}", flush=True)
        time.sleep(1)

print("Erro: banco de dados indisponível após 30 tentativas.", file=sys.stderr)
sys.exit(1)
PY

# Reúne estáticos para o WhiteNoise servir em DEBUG=False e aplica migrações pendentes
python manage.py collectstatic --no-input
python manage.py migrate --no-input

if [ -n "${DJANGO_SUPERUSER_USERNAME:-}" ] && [ -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]; then
    python manage.py createsuperuser --noinput || true
fi

case "${DJANGO_SEED_CARDAPIO:-true}" in
    1|true|TRUE|yes|YES|on|ON)
        python manage.py seed_cardapio
        ;;
esac

# `exec` faz o Gunicorn assumir o PID 1 do container para tratar SIGTERM corretamente no encerramento
exec gunicorn unifood.wsgi:application \
    --bind 0.0.0.0:8000 \
    --workers "${GUNICORN_WORKERS:-3}" \
    --timeout "${GUNICORN_TIMEOUT:-60}" \
    --access-logfile - \
    --error-logfile -
