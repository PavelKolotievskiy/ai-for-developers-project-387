# Docker-образ «Календарь звонков»: два этапа.
#   deps    — ставит runtime-зависимости из pyproject.toml в /opt/venv;
#   runtime — лёгкий слой с venv, кодом приложения и миграциями Alembic.
#
# Сборка: docker build -t call-calendar .   (или mise run docker-build)
# Запуск вместе с базой: docker compose up -d --build

# ---------- этап deps ----------
FROM python:3.13-slim AS deps

ENV PIP_DISABLE_PIP_VERSION_CHECK=1

# Зависимости читаются прямо из pyproject.toml: образ получает ровно тот же
# набор, что ставит `mise run setup`, и те же версии Python, что mise.toml и CI.
# dev- и e2e-extra (pytest, ruff, playwright) в образ не попадают.
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

WORKDIR /build
COPY pyproject.toml ./
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']))" > requirements.txt \
    && pip install --no-cache-dir -r requirements.txt

# ---------- этап runtime ----------
FROM python:3.13-slim AS runtime

# PYTHONPATH=/app: приложение запускается из /app (как в Makefile), а не из установленной
# библиотеки — так в образе лежит тот же код, что в репозитории, вместе с шаблонами Jinja
# и статикой, которые app/paths.py ищет рядом с собой. Ни alembic, ни uvicorn сами не
# добавляют текущий каталог в sys.path, поэтому PYTHONPATH обязателен.
# TZ: внутри контейнера UTC, а время пользователю приложение переводит в TIMEZONE.
# AUTO_MIGRATE=false: схему поднимает Alembic в entrypoint, а не lifespan (продакшен).
# PORT=1212: порт деплоя. Render направляет внешний трафик на порт из переменной PORT
# (по умолчанию он ждёт 10000), поэтому render.yaml задаёт то же значение.
# MIGRATE_STRICT в образе не задан: со значением true entrypoint роняет контейнер при
# сбое миграций (так задано в render.yaml и docker-compose.yml), без него миграции только
# предупреждают, DATABASE_URL переключается на запасной SQLite-файл, и сервер поднимается
# всё равно — образу нужно переживать запуск там, где базы нет (проверка Хекслета, #22).
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH=/app \
    TZ=Etc/UTC \
    HOST=0.0.0.0 \
    PORT=1212 \
    AUTO_MIGRATE=false

# Обычный пользователь: контейнеру не нужен root
RUN useradd --create-home --user-group --uid 1000 --shell /bin/sh app

WORKDIR /app

COPY --from=deps --chown=app:app /opt/venv /opt/venv

# Миграции лежат в alembic/versions, а alembic/env.py берёт DATABASE_URL из app.config:
# образу нужны и ini-файл, и сами миграции.
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app alembic/ alembic/
COPY --chown=app:app app/ app/
COPY --chown=app:app docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN chmod +x /usr/local/bin/docker-entrypoint.sh

# Каталог для запасной SQLite-базы entrypoint: сам /app создан сборкой от root, поэтому
# писать в него пользователь app не может — каталог создаёт и отдаёт сборка.
RUN mkdir -p /app/data && chown app:app /app/data

USER app

EXPOSE 1212

# /healthz проверяет и HTTP, и подключение к базе (SELECT 1 в app/main.py).
# Shell-форма CMD: ${PORT:-1212} должен подставить shell, а не Python.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${PORT:-1212}/healthz', timeout=3)"

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
