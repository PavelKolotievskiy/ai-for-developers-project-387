PORT ?= 8000
HOST ?= 0.0.0.0

.PHONY: help setup hooks db docker-build docker-up docker-down migrate dev start test e2e-setup e2e lint format check migrations release

help:
	@echo "setup   - установить зависимости вместе с dev-инструментами"
	@echo "hooks   - включить git-хуки из каталога hooks/"
	@echo "db      - поднять PostgreSQL в docker compose"
	@echo "docker-build - собрать Docker-образ приложения (call-calendar:0.1.0)"
	@echo "docker-up - запустить приложение и PostgreSQL из docker-compose.yml"
	@echo "docker-down - остановить контейнеры"
	@echo "migrate - применить миграции (alembic upgrade head)"
	@echo "dev     - запустить сервер с автоперезагрузкой"
	@echo "start   - миграции + запуск сервера (используется для деплоя)"
	@echo "test    - HTTP-тесты (pytest без браузера)"
	@echo "e2e-setup - поставить extra e2e и Chromium: без них e2e пропускается"
	@echo "e2e     - браузерные проверки в Chromium (Playwright)"
	@echo "lint    - проверка кода"
	@echo "format  - форматирование кода"
	@echo "migrations - поднять и откатить миграции на отдельной базе"
	@echo "check   - все проверки: lint, test, e2e, migrations (то же делает CI и хук)"
	@echo "release - выпустить релиз одной командой (без PR в main)"

setup:
	python -m pip install -e ".[dev]"

e2e-setup:
	python -m pip install -e ".[dev,e2e]"
	python -m playwright install chromium

e2e:
	pytest -m browser

hooks:
	git config core.hooksPath hooks

db:
	docker compose up -d db

docker-build:
	docker build -t call-calendar:0.1.0 -t call-calendar:latest .

docker-up:
	docker compose up -d --build

docker-down:
	docker compose down

migrate:
	alembic upgrade head

dev:
	uvicorn app.main:app --reload --host $(HOST) --port $(PORT)

start:
	alembic upgrade head
	uvicorn app.main:app --host $(HOST) --port $(PORT)

test:
	pytest -m "not browser"

lint:
	ruff check .
	ruff format --check .

format:
	ruff format .
	ruff check --fix .

migrations:
	DATABASE_URL=sqlite+aiosqlite:///migrate-check.db AUTO_MIGRATE=false alembic upgrade head
	DATABASE_URL=sqlite+aiosqlite:///migrate-check.db AUTO_MIGRATE=false alembic downgrade base
	rm -f migrate-check.db

check: lint test e2e migrations

release:
	python scripts/release.py
