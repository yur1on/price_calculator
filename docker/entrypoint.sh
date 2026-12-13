#!/usr/bin/env bash
set -euo pipefail

echo "Waiting for PostgreSQL at ${DB_HOST:-db}:${DB_PORT:-5432} ..."
# База у тебя уже имеет healthcheck, зависимость выставлена, но подождём ещё чуть-чуть.
db_ready=0
for i in {1..30}; do
  python - <<'PY' >/dev/null 2>&1 && { db_ready=1; break; } || sleep 1
import os, psycopg
try:
    psycopg.connect(
        host=os.environ.get("DB_HOST","db"),
        port=os.environ.get("DB_PORT","5432"),
        user=os.environ.get("DB_USER"),
        password=os.environ.get("DB_PASSWORD"),
        dbname=os.environ.get("DB_NAME"),
        connect_timeout=3,
    ).close()
except Exception:
    raise SystemExit(1)
PY
done
if [ "$db_ready" != "1" ]; then
  echo "PostgreSQL connection failed" >&2
  exit 1
fi

if [ "${SEED_DATA:-0}" != "0" ]; then
  echo "SEED_DATA is forbidden in the production container" >&2
  exit 1
fi

# Migrations and collectstatic are explicit deployment steps.
# Starting/restarting web must never mutate PostgreSQL.

echo "Starting Gunicorn..."
exec gunicorn core.wsgi:application --bind 0.0.0.0:8000 --workers 3 --timeout 60
