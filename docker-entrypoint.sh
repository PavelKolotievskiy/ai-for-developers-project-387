#!/bin/sh
# Как `mise run start` / `make start`: сначала миграции, потом сервер.
# Аргументы после entrypoint доходят до uvicorn, например:
#   docker run call-calendar --reload
# PORT по умолчанию 1212 — порт деплоя (то же значение в Dockerfile и render.yaml).
# DATABASE_URL от Render (схема postgresql://) правит app/config.py, не этот скрипт.
#
# Почему здесь повтор и запасная база (см. #22): окружение, где образ запускают, может
# не дать PostgreSQL вовсе или отдать её с задержкой. Проверка Хекслета поднимает образ
# командами вида `docker run … -e PORT=8080 calendar-slot-code:local` — без DATABASE_URL и
# без базы рядом, а её healthcheck опрашивает страницы приложения: контейнер, умерший на
# alembic или отвечающий 500, делает проверку красной даже когда код приложения ни при чём.
#
# MIGRATE_ATTEMPTS / MIGRATE_RETRY_SECONDS — сколько раз пытаться поднять миграции и с
# какой паузой между попытками (по умолчанию 5 попыток по 4 секунды: примерно 20 секунд
# ожидания базы, чтобы healthcheck контейнера не оставался красным слишком долго).
# MIGRATE_STRICT=true — сбой миграций останавливает контейнер: так задано на Render и в
# docker-compose.yml, где PostgreSQL обязана быть. Без него миграции только предупреждают,
# DATABASE_URL переключается на запасной SQLite-файл и сервер всё равно поднимается.
set -e

attempts="${MIGRATE_ATTEMPTS:-5}"
retry_seconds="${MIGRATE_RETRY_SECONDS:-4}"
# Каталог создан в Dockerfile и принадлежит пользователю образа: в /app писать нельзя.
# Запасная база — только для запуска без PostgreSQL: в SQLite нет EXCLUDE-ограничения
# bookings_no_overlap, поэтому там, где база есть, её держат MIGRATE_STRICT=true.
sqlite_fallback_url="${SQLITE_FALLBACK_URL:-sqlite+aiosqlite:////app/data/call_calendar.db}"

migrations_ok=false
attempt=1
while [ "$attempt" -le "$attempts" ]; do
    if alembic upgrade head; then
        migrations_ok=true
        break
    fi
    echo "warning: alembic upgrade head не прошёл (попытка $attempt из $attempts): база недоступна?" >&2
    sleep "$retry_seconds"
    attempt=$((attempt + 1))
done

if [ "$migrations_ok" != true ]; then
    if [ "${MIGRATE_STRICT:-false}" = "true" ]; then
        echo "error: MIGRATE_STRICT=true — контейнер останавливается" >&2
        exit 1
    fi
    DATABASE_URL="$sqlite_fallback_url"
    export DATABASE_URL
    echo "warning: MIGRATE_STRICT не задан → перехожу на запасную базу $DATABASE_URL" >&2
    alembic upgrade head
fi

exec uvicorn app.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-1212}" "$@"
