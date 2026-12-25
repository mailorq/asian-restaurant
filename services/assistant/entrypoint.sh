#!/usr/bin/env sh
set -e

# only the deployment step migrates; it also hands each role the tables it may touch, which only their owner can do
if [ "$RUN_MIGRATIONS" = "1" ]; then
    echo "[assistant-entrypoint] migrate"
    python manage.py migrate --noinput
    python manage.py grant_tables
fi

exec "$@"
