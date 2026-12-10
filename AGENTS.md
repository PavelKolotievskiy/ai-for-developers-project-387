# AGENTS.md — Календарь звонков

FastAPI + SQLAlchemy 2 (async) + Alembic + PostgreSQL; интерфейс — Jinja2-страницы
(`app/routes/pages.py`), JSON/HTML-бронирование — `app/routes/bookings.py`, логика слотов — `app/services/`.

## Главное

- **Не редактировать, не переименовывать и не удалять `.github/workflows/hexlet-check.yml`** —
  служебный файл Хекслета. Свои workflow можно добавлять (`ci.yml`).
- Все проверки собраны в одну команду: **`mise run check`** = lint → HTTP-тесты
  (`pytest -m "not browser"`) → браузерные проверки Playwright (`pytest -m browser`) → миграции
  (порядок задан `wait_for` в `mise.toml`). Её же вызывают git-хук `hooks/pre-commit` и джоба
  `checks` в GitHub Actions на каждый push. Включить хук после clone: `mise run hooks`
  (`core.hooksPath = hooks`). Chromium для команды не обязателен: без браузера фаза Playwright
  пропускается; если браузер стоит локально, хук гоняет её вместе с остальным и коммит идёт дольше.
- Деплой (Хекслет) запускает `Makefile`: `start` = `alembic upgrade head` + uvicorn на `PORT`
  (`PORT ?= 8000`). Не ломать `PORT`/`HOST` и цель `start`.
- **Docker-образ**: `Dockerfile` (этап deps → этап runtime на `python:3.13-slim`) +
  `docker-entrypoint.sh` (`alembic upgrade head`, потом uvicorn на `HOST`/`PORT`) +
  `docker-compose.yml` (`db` и `web` из этого же образа). В образе и в compose
  `AUTO_MIGRATE=false`: схема и справочники приходят из миграций, а не из lifespan.
  Docker для `mise run check` не нужен и на машине разработчика обычно не стоит; сборку
  делает `mise run docker-build`, а в CI образ собирается и запускается джобой `docker`.
  Если Docker поставлен только внутри WSL Ubuntu (где нет mise), команды сборки дают из WSL:
  `docker build -t call-calendar:0.1.0 .` и `docker compose up -d --build`.
  `docker-entrypoint.sh` должен оставаться с LF (`.gitattributes`), иначе он не исполняется
  внутри контейнера.
- **`MIGRATE_STRICT`** (`true` в `render.yaml` и `docker-compose.yml`, не задан в образе):
  с `true` неудачный `alembic upgrade head` останавливает контейнер. Без него entrypoint
  несколько раз повторяет миграции (`MIGRATE_ATTEMPTS`/`MIGRATE_RETRY_SECONDS`), затем
  переключает `DATABASE_URL` на запасной SQLite-файл (`SQLITE_FALLBACK_URL`) и всё равно
  запускает uvicorn — так проверенный образом переживает запуск без базы. Проверка Хекслета
  поднимает образ **без PostgreSQL и без `DATABASE_URL`** (в её логах видно
  `docker run … -e PORT=8080 calendar-slot-code:local`), и без этой опции контейнер умирал
  на alembic, а hexlet-check падал на «dependency app failed to start». Джоба `docker` в CI
  проверяет оба поведения (#22). **Запасная база — только для такого запуска: в SQLite нет
  `EXCLUDE`-ограничения `bookings_no_overlap`, поэтому в продакшене (`MIGRATE_STRICT=true`)
  PostgreSQL обязательна.**

## Деплой на Render

- `render.yaml` в корне — Blueprint: веб-сервис из `Dockerfile` + PostgreSQL Render.
  Render читает файл **из репозитория**, поэтому правки действуют только после push в `main`.
- **Порт деплоя — 1212**: `PORT` в `render.yaml`, `ENV PORT`/`EXPOSE` в `Dockerfile` и
  публикация в `docker-compose.yml` должны совпадать. Render направляет внешний трафик на порт
  из переменной `PORT` (его дефолт — 10000), а снаружи сервис всё равно на HTTPS/443.
  Локальный `mise run dev` и деплой Хекслета при этом остаются на `PORT` из окружения (8000).
- `DATABASE_URL` Render отдаёт со схемой `postgresql://` — до `postgresql+asyncpg://` её
  поднимает валидатор в `app/config.py` (проверка `tests/test_config_database_url.py`).
- `OWNER_USERNAME`/`OWNER_PASSWORD` в Blueprint помечены `sync: false`: значение задают при
  аппруве синка или на странице Environment сервиса, в репозитории пароля нет.
- Render для агента — MCP-сервер `render` в **`opencode.json` этого проекта**
  (`{env:RENDER_API_KEY}`, OAuth отключён: для OpenCode Render использует API-ключ).
- Фоновый сервис OpenCode **не наследует окружение оболочки**, поэтому `RENDER_API_KEY` из
  `[Environment]::SetEnvironmentVariable(..., 'User')` до `opencode service restart` не помогает:
  `opencode mcp list` покажет `✓ render connected`, а каждый вызов вернёт `unauthorized`
  (подключение ≠ авторизация). Ключ отдают самому сервису:
  `opencode service set env RENDER_API_KEY <значение>` (команда рестартует сервис и прерывает
  текущую сессию — это нормально) и затем `opencode service start`. Значение хранится в
  `~/.config/opencode/service.json`, не в репозитории.
- Проверка Blueprint без деплоя: `render blueprints validate render.yaml` (Render CLI). Деплой —
  план синка и аппрув через MCP (`create_blueprint` → проверка плана → `approve_blueprint`);
  аппрув только по явному разрешению пользователя. План с `sync: false` переменными возвращает
  `requiredManualEnvVars`, но значений не даёт — их вводит человек в Dashboard.
- Созданные ресурсы (Blueprint `call-calendar` = `exs-dcbacdom7kps73bercr0`, web
  `call-calendar-tkvm` = `srv-dcbae62vcj2c73ckq0u0`, PostgreSQL `call-calendar-db-tkvm` =
  `dpg-dcbadp2vcj2c73ckoq20-a`, суффикс `-tkvm` добавляет Blueprint):
  **https://call-calendar-tkvm.onrender.com**, проверка — `GET /healthz`. Планы `free`:
  web-инстанс засыпает после ~15 минут простоя, у бесплатного PostgreSQL срок `expiresAt`
  через 30 дней (без платного плана база удаляется).
- **push в `main` сам ничего не деплоит**, хотя в Blueprint `autoSync: true`, а у сервиса
  `autoDeploy: yes` / `autoDeployTrigger: commit`: Render не подписан на события репозитория
  (единственный webhook в GitHub — Hexlet, `https://hexlet.io/api/github_hooks`; проверка
  `gh api repos/<owner>/<repo>/hooks`). Push `e263e00` не дал ни синки Blueprint
  (`lastSync` остался 12:32), ни нового деплоя. Деплой вызывают вручную: Manual deploy
  в Dashboard или MCP `trigger_deploy` (`update_environment_variables` тоже деплойрует).
  Чтобы push перевыкатывал сервис, человек подключает репозиторий к Render
  (Render GitHub App / Enable auto-sync в Dashboard).

## Релизы (release-please)

- `.github/workflows/release-please.yml` на каждый push в main (и по `workflow_dispatch`)
  запускает `googleapis/release-please-action@v4`: по conventional-коммитам он решает, какой
  выпуск (`feat` → minor, `fix` → patch, `!` или `BREAKING CHANGE` → major), и открывает либо
  обновляет один релизный PR «chore(main): release 0.1.1» с лейблом `autorelease: pending`.
  Типы `chore:`/`docs:`/`test:`/`ci:` релиза не требуют — релизный PR от них не появляется.
- Релизный PR мержит человек. Следующий push в main (это сам merge-commit) — релиз: тег `v0.1.1`
  и GitHub Release. Сам workflow PR только создаёт.
- Настройки — `release-please-config.json` (`release-type: python`) и
  `.release-please-manifest.json` (текущая версия `0.1.0`). В diff релизного PR попадают
  `pyproject.toml`, `app/__init__.py` (`extra-files`), `CHANGELOG.md` и сам manifest.
  `bootstrap-sha` в конфиге = коммит, с которого release-please ведёт историю: всё до него
  вышло как 0.1.0 без тегов, поэтому старые `feat:`/`fix:` в `CHANGELOG.md` не попадают.
- **Настройка репозитория, без которой workflow падает**: Settings → Actions → General →
  «Workflow permissions» → **Allow GitHub Actions to create and approve pull requests**. В личном
  аккаунте она выключена по умолчанию; release-please тогда доходит до ветки
  `release-please--branches--main` (коммит с версией и `CHANGELOG.md` уже создан) и падает на
  «GitHub Actions is not permitted to create or approve pull requests». Настройка не читается и не
  меняется через API — её включает человек в Dashboard. После неё достаточно перезапуска
  `gh workflow run release-please.yml --ref main`: PR берётся из уже готовой ветки.
- Проверки на релизном PR не нужны и не блокируют merge: GitHub не запускает workflows на
  событиях от `GITHUB_TOKEN`, а прогоны `CI`, которые всё же появляются на `pull_request` от
  `github-actions[bot]`, висят в `action_required` (ждут ручного одобрения в Actions). В PR только
  версия, `CHANGELOG.md` и manifest, а код main уже прошёл `ci.yml`; main без branch protection.
- Мерж релизного PR в main **не деплоит Render** — Render не подписан на события репозитория
  (см. «Деплой на Render»).

## mise: что можно забыть на Windows

- В `mise.toml` каждая задача — **одна строка** (можно через `&&`): mise 2026.12 на Windows
  выполняет многострочный `run` через cmd.exe, и строки 2+ падают. `shell = "bash"` в задаче тоже не работает.
- `mise run a ::: b` запускает задачи **параллельно** и дедуплицирует имена — не использовать
  для последовательностей (шаги миграций в CI сделаны отдельными шагами `run`).
- В YAML Actions `run:` со `::: и пробелом` без кавычек ломает парсер (`mapping values are not allowed here`).
- Нет `make`/`docker` на машине разработчика — эквиваленты: `mise run setup`,
  `mise exec -- python -m pytest ...`, либо `.venv\Scripts\python.exe -m pytest`.

## Тесты

- PostgreSQL для тестов **не нужен**: по умолчанию поднимается SQLite-файл `pytest.db`
  (см. `tests/conftest.py`). `TEST_DATABASE_URL` переключает тесты на настоящий PostgreSQL
  (так делает CI-джоба `postgres`); тесты никогда не пишут в `DATABASE_URL` (база разработки).
- `tests/test_postgres_guard.py` проверяет `EXCLUDE`-ограничение `bookings_no_overlap` —
  оно существует **только в миграции** `alembic/versions/0001_initial_schema.py`
  (в моделях его нет), поэтому требует PostgreSQL + схемы из `alembic upgrade head`,
  иначе пропускается.
- Схема поднимается один раз на сессию фикстурой `schema`; перед каждым тестом очищаются
  только строки. Session-scoped async-фикстура с pytest-asyncio даёт ScopeMismatch —
  `schema` сделана синхронной обёрткой над `asyncio.run`.
- Браузерные проверки — `tests/test_browser_*.py`, маркер `browser` (Playwright + Chromium,
  только Chromium). Это отдельная фаза `mise run check`: `mise run test` даёт HTTP-тесты
  (`pytest -m "not browser"`), `mise run e2e` — браузерные (`pytest -m browser`); два прогона
  pytest не делят один event loop. Без extra `e2e` и скачанного браузера фаза Playwright
  **пропускается**, поэтому `mise run check` работает и без браузера. В CI Chromium ставит
  джоба `checks`, и там `mise run check` гоняет браузерные проверки в этом же прогоне
  (отдельной браузерной джобы больше нет). Поставить браузер локально: `mise run e2e-setup`.
- Браузерный сервер поднят **в этом же процессе** pytest (uvicorn `Server` в фоновой нити
  поверх того же `app`) — иначе `frozen_now` и тестовая база до запросов браузера не дойдут.
  Фикстуру `browser` не делать session-scoped: синхронный Playwright держит свой event loop
  в главной нити, и следующим проверкам pytest-asyncio не поднять собственный цикл
  (`asyncio.run() cannot be called from a running event loop`). Справочники перед каждой
  браузерной проверкой садит `live_data`: `_clear_data` вычищает и справочники, а лифспан
  сервера сидит их один раз при старте.

## Код, который выглядит странно, но он такой нужен

- Шаблоны не используют `url_for`: в FastAPI 0.165 обратная генерация URL не работает для
  маршрутов из `include_router` (`NoMatchFound`). Адреса лежат в `app/templating.py::URLS` —
  новый маршрут надо добавить туда.
- `AUTO_MIGRATE=true` по умолчанию: lifespan поднимает `create_all` + сеет справочники
  (`app/seed.py`). Для продакшена/деплоя — `AUTO_MIGRATE=false` и Alembic (`mise run start`).
- В `app/models.py` кастомные типы `GUID` и `UTCDateTime` — чтобы одна схема работала
  и на PostgreSQL, и на SQLite (тесты).
- Ruff игнорирует `RUF001/RUF002/RUF003` специально: комментарии и строки на русском,
  тире «–». `B008` — идиома FastAPI `Depends()` в дефолтах. Не «чинить» эти игноры.
- Версия приложения живёт в **двух** местах: `pyproject.toml` (версия пакета) и
  `app/__init__.py` (`__version__`, строка с `# x-release-please-version`). Прочитать версию из
  `pyproject.toml` в рантайме нельзя: Docker-образ ставит только зависимости и запускает код из
  `/app` по `PYTHONPATH`, метаданных установленного пакета в контейнере нет. Релизный PR
  поднимает обе строки (`extra-files` в `release-please-config.json`), а
  `tests/test_version.py` не даёт им разъезжаться.
- Сообщения коммитов — **Conventional Commits** с русским текстом: `feat:`, `fix:`
  (можно со скопом: `fix(ci):`), `chore:`, `docs:`, `test:` — как в истории репозитория.
- **Коммит ссылается на тикет**: каждый коммит указывает номер GitHub-issues —
  закрывающий коммит ставит `Closes #N`, частичный или не закрывающий — `Refs #N`
  (см. `docs/agents/issue-tracker.md`).
- `.gitattributes` нормализует всё в LF; в Windows-консоли кириллица в аргументах
  крокозябрами — коммитить через `git commit -F <файл>`.

## Частые команды

```bash
mise run dev            # сервер с автоперезагрузкой, http://127.0.0.1:8000
mise run watch          # перезапускать проверки при правке app/ и tests/
mise run check          # линтер + HTTP-тесты + Playwright + миграции (то же, что хук и CI)
mise run format         # ruff format + ruff check --fix
mise run test           # только HTTP-тесты (pytest -m "not browser")
mise run e2e-setup      # extra e2e + Chromium: без них фаза Playwright в check пропускается
mise run e2e            # только браузерные проверки (без браузера пропустятся)
mise run docker-build   # собрать Docker-образ приложения (нужен Docker)
mise run docker-up      # приложение + PostgreSQL из docker-compose.yml: http://127.0.0.1:1212
mise exec -- python -m pytest tests/test_slots.py            # один файл
mise exec -- python -m pytest tests/test_slots.py::test_name # один тест
```

Локальная разработка без Docker: `DATABASE_URL=sqlite+aiosqlite:///dev.db` (файл `dev.db`
в `.gitignore`, может содержать тестовые записи).

## Agent skills

### Issue tracker

Задачи и спецификации живут в GitHub Issues этого репозитория (`PavelKolotievskiy/ai-for-developers-project-387`),
все операции — через `gh` CLI. Исходная спецификация и решения первого проекта — в
`PavelKolotievskiy/ai-for-developers-project-386` (только для чтения). See `docs/agents/issue-tracker.md`.

### Triage labels

Пять канонических ролей, имя лейбла = имя роли: `needs-triage`, `needs-info`, `ready-for-agent`,
`ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Один контекст: `GLOSSARY.md` и `docs/adr/` в корне (создаются лениво скиллом domain-modeling).
See `docs/agents/domain.md`.
