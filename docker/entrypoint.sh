#!/bin/sh
set -eu

if [ "$#" -eq 0 ]; then
    set -- uvicorn droutey.main:create_app --factory --host 0.0.0.0 --port 8000 --workers 1 --no-proxy-headers
fi

if [ "$1" = "uvicorn" ]; then
    alembic upgrade head
fi

exec "$@"
