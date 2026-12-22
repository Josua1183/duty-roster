#!/bin/sh
set -e

python manage.py migrate --noinput

exec gunicorn config.wsgi:application \
    --bind 0.0.0.0:8002 \
    --workers 1 \
    --threads 4 \
    --timeout 120
