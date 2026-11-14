#!/bin/sh
set -eu


if [ "$#" -gt 0 ]; then
  exec "$@"
fi

python manage.py migrate --noinput

exec uvicorn config.asgi:application --host 0.0.0.0 --port "${PORT:-8000}"
