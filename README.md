# Календарь звонков


[![hexlet-check](https://github.com/PavelKolotievskiy/ai-for-developers-project-387/actions/workflows/hexlet-check.yml/badge.svg)](https://github.com/PavelKolotievskiy/ai-for-developers-project-387/actions)
[![CI](https://github.com/PavelKolotievskiy/ai-for-developers-project-387/actions/workflows/ci.yml/badge.svg)](https://github.com/PavelKolotievskiy/ai-for-developers-project-387/actions/workflows/ci.yml)

Разработайте совместно с ИИ сервис для бронирования календаря

Учебный проект Хекслета: https://ru.hexlet.io/programs/ai-for-developers
Как это должно работать: https://files.hexlet.app/a/2ipc5m

## Предыстория: проект 386

Этот репозиторий продолжает [ai-for-developers-project-386](https://github.com/PavelKolotievskiy/ai-for-developers-project-386):
там остались исходная спецификация и решения первого проекта.

- исходная спецификация: [README проекта 386](https://github.com/PavelKolotievskiy/ai-for-developers-project-386#readme),
  описание «как это должно работать» — https://files.hexlet.app/a/2ipc5m
- задачи и спецификации первого проекта: [GitHub Issues проекта 386](https://github.com/PavelKolotievskiy/ai-for-developers-project-386/issues?q=is%3Aissue)
- решения первого проекта: [код проекта 386](https://github.com/PavelKolotievskiy/ai-for-developers-project-386/tree/main),
  [история коммитов](https://github.com/PavelKolotievskiy/ai-for-developers-project-386/commits/main),
  [CHANGELOG.md](https://github.com/PavelKolotievskiy/ai-for-developers-project-386/blob/main/CHANGELOG.md)
- принятые решения по домену: [GLOSSARY.md](https://github.com/PavelKolotievskiy/ai-for-developers-project-386/blob/main/GLOSSARY.md)
  и [ADR проекта 386](https://github.com/PavelKolotievskiy/ai-for-developers-project-386/tree/main/docs/adr)

Спецификации и задачи этого репозитория — в его собственных GitHub Issues
(`PavelKolotievskiy/ai-for-developers-project-387`), см. `docs/agents/issue-tracker.md`.
Ссылки в `CHANGELOG.md` на коммиты, релизы и тикеты проекта 386 сохранены: это история
первого проекта, она указывает на подлинные коммиты в том репозитории.

## Стек

- Python 3.12+, FastAPI, Jinja2
- SQLAlchemy 2 (async) + asyncpg, Alembic
- PostgreSQL 17
- pytest (async), httpx, ruff
- mise — версии инструментов, задачи, git-хуки и фоновые процессы

## Установка

Проект собран под [mise](https://mise.jdx.dev): он ставит нужную версию Python,
задаёт `.venv`, команды проекта и git-хук.

```bash
git clone https://github.com/PavelKolotievskiy/ai-for-developers-project-387.git
cd ai-for-developers-project-387

mise install                           # Python 3.13 из mise.toml и .venv
mise run setup                         # зависимости проекта и dev-инструменты
mise run hooks                         # включить git-хук hooks/pre-commit

cp .env.example .env                   # при необходимости поправьте DATABASE_URL и TIMEZONE
mise run dev                           # сервер на http://127.0.0.1:8000
```

Если mise не используется, те же шаги через `make` (нужны `make` и Python 3.12+):

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\Activate.ps1
make setup                           # pip install -e ".[dev]"

cp .env.example .env
make db                              # PostgreSQL в docker compose
make migrate                         # alembic upgrade head
```

Windows, если нет `make` — те же команды вручную:

```powershell
python -m pip install -e ".[dev]"
docker compose up -d db
alembic upgrade head
```

## Использование

```bash
mise run dev            # сервер с автоперезагрузкой на http://127.0.0.1:8000
```

Откройте http://127.0.0.1:8000 — страница с описанием и кнопкой «Записаться».

```bash
mise run watch          # фоновый процесс: проверки перезапускаются при изменении кода
mise run start          # миграции + запуск сервера, как это делает деплой
```

## Docker-образ

Образ описан в `Dockerfile` и собирается в два этапа: на первом в `/opt/venv` ставятся
runtime-зависимости из `pyproject.toml` (dev- и e2e-extra в образ не попадают), на втором
в лёгкий `python:3.13-slim` кладутся venv, код `app/` и миграции `alembic/`. Контейнер
работает под пользовательским аккаунтом `app`, а его entrypoint повторяет деплой:
`alembic upgrade head`, затем `uvicorn app.main:app` на `HOST`/`PORT` (по умолчанию
`0.0.0.0:1212` — порт деплоя, см. раздел «Деплой на Render»). Схему и справочники даёт
миграция 0001, поэтому в образе `AUTO_MIGRATE=false`. В образе есть `HEALTHCHECK` на
`/healthz` — он проверяет и HTTP, и подключение к базе.

```bash
mise run docker-build           # docker build -t call-calendar:0.1.0 -t call-calendar:latest .
docker compose up -d --build    # приложение + PostgreSQL: http://127.0.0.1:1212
mise run docker-down            # остановить контейнеры
```

`docker compose` поднимает `postgres:17` и приложение, которое ждёт готовности базы
(`depends_on: db: condition: service_healthy`). Раздел Владельца включится, если
`OWNER_USERNAME` и `OWNER_PASSWORD` заданы в `.env` или в окружении запуска; без них
`/owner` отвечает 404. Аргументы после команды доходят до uvicorn:

```bash
docker run --rm call-calendar:0.1.0 --reload   # сервер с автоперезагрузкой в контейнере
```

CI собирает этот же образ отдельной джобой `docker` и запускает контейнер на
PostgreSQL-сервисе: так проверяются миграции Alembic, главная страница и `/healthz`.

Docker нужен той оболочке, где вы даёте команды. `mise run docker-build` и
`mise run docker-down` работают там, где стоят и `mise`, и `docker` (например в Linux или в
Windows с Docker Desktop). Если Docker поставлен только внутри WSL Ubuntu, а `mise` — только
в Windows, собирайте образ из WSL теми же командами напрямую:

```bash
wsl -d Ubuntu                                   # внутри WSL:
cd /mnt/d/git/ai-for-developers-project-387
docker build -t call-calendar:0.1.0 -t call-calendar:latest .
docker compose up -d --build                    # http://127.0.0.1:1212 из Windows тоже доступен
docker compose down
```

## Деплой на Render

`render.yaml` описывает Blueprint: веб-сервис из этого `Dockerfile` и PostgreSQL Render.
Приложение слушает `0.0.0.0:$PORT`, порт деплоя — **1212**: он задан в Blueprint и совпадает
с `ENV PORT`/`EXPOSE` в образе и публикацией в `docker-compose.yml`. Снаружи сервис доступен
по HTTPS на 443, а 1212 — порт внутри Render, куда платформа направляет трафик по переменной
`PORT` (её собственный дефолт — 10000). Blueprint читается из репозитория, поэтому его правки
действуют только после push в `main`; проверить файл без деплоя можно командой
`render blueprints validate render.yaml`. Пароли Владельца в `render.yaml` не хранятся: они
помечены `sync: false` и задаются при аппруве синка или на странице Environment сервиса.

Доступ к Render для агента — MCP-сервер `render` из `opencode.json` этого проекта; он читает
`RENDER_API_KEY` из окружения фонового сервиса OpenCode (`opencode service set env
RENDER_API_KEY <значение>`), поэтому `opencode mcp list` может показывать подключение при
неавторизованных вызовах инструментов.

Развёрнутый сервис: **https://call-calendar-tkvm.onrender.com** (веб-сервис
`call-calendar-tkvm` и PostgreSQL `call-calendar-db-tkvm` из синки Blueprint
`call-calendar`). Проверка живости — `GET /healthz`.

Адрес для сбора данных задан переменной репозитория `APP_URL` (Settings → Secrets and
variables → Actions → Variables). Ночной workflow `.github/workflows/nightly.yml` (имя —
«Ночные проверки и сбор данных») раз в сутки (06:00 МСК, плюс ручной запуск) собирает с
этого адреса `/healthz` (статус и версию), главную и `/book` и складывает срез —
HTTP-статусы, задержки, размеры — артефактом `app-health`; сводка пишется в шапку
прогона. Стенд меняется сменой переменной, без правки кода.

Результат джобы «Сбор данных о приложении»: артефакт `app-health` (внутри `health.json` —
файл, который джоба сохраняет как `app-data/health.json`) на вкладке Artifacts страницы
прогона и сводка в Summary прогона.
Проверочный прогон, подтвердивший сбор и загрузку артефакта, — [run 49247445935](https://github.com/PavelKolotievskiy/ai-for-developers-project-387/actions/runs/49247445935)
(2026-12-14, коммит `e71b8cf`). Если приложение недоступно или отвечает не полностью, джоба
падает, но артефакт загружается и при сбое сбора. Сохранённые локальные копии разбора этого
прогона лежат в рабочем каталоге, вне git: `.work/reports/app-health-2026-12-14.json` и
`.work/reports/app-health-2026-12-14.md`.

После сбора отчёт разбирает агент OpenCode/DeepSeek: он сверяет доступность проверок и
версию стенда из `/healthz` с версией текущего `main` и возвращает только подтверждённые
находки в строгом JSON (`audit/agent-answer.md`). Агент больше не ищет и не создаёт задачи
сам — это делает детерминированный шаг
`.github/scripts/audit_issue_sync.py`: каждая находка получает отпечаток из `kind` и
`target`, который пишется в тело issue скрытым маркером `<!-- audit-finding: ... -->`.
Перед созданием задачи скрипт ищет такой маркер (и точное совпадение заголовка) среди всех
issue, включая закрытые; на повторе существующая задача находится, и дубль не создаётся.
Новая задача получает метку `needs-triage`; её ссылка, как и ссылка на лог с выводом
агента, попадает в Summary прогона. Для проверки без реальной поломки у ручного запуска
есть необязательное поле `audit_training_example`: его текст добавляется к находкам как
помеченный учебный пример, поэтому первый прогон создаёт задачу, а повторный находит её
по маркеру и не создаёт дубль. Вывод агента и результат сверки сохраняются артефактом
`audit-report`. Пришлось уточнить в работе агента: раньше он сам формулировал и заводил
задачу, а для автоматизации ему оставили только анализ отчёта и жёсткий JSON-формат; поиск
существующих issue и создание новой вынесены в отдельный идемпотентный шаг, чтобы
повторный запуск не зависел от формулировки модели.

Проверка на помеченном учебном примере: [прогон 49758675963](https://github.com/PavelKolotievskiy/ai-for-developers-project-387/actions/runs/49758675963)
создал issue [#33](https://github.com/PavelKolotievskiy/ai-for-developers-project-387/issues/33),
а [повторный прогон 49758944671](https://github.com/PavelKolotievskiy/ai-for-developers-project-387/actions/runs/49758944671)
нашёл её по маркеру и не создал дубль. Вывод агента (`agent-answer.md`) и результат
сверки (`sync-result.json`: `created` → `existing`) лежат в артефакте `audit-report`
обоих прогонов.

Push в `main` сам по себе ничего не деплоит: Render не подписан на события репозитория
(webhook в GitHub только у Хекслета), поэтому деплой запускают вручную — Manual deploy в
Dashboard или MCP-инструмент `trigger_deploy`. Автоматический деплой по push появится
только после того, как репозиторий подключают к Render (Render GitHub App, Enable auto-sync).

Entrypoint контейнера сначала делает `alembic upgrade head`, потом запускает uvicorn.
Попыток несколько (`MIGRATE_ATTEMPTS`, по умолчанию 5, с паузой `MIGRATE_RETRY_SECONDS` =
4 секунды): база, которую даёт окружение, может подняться позже контейнера. С `MIGRATE_STRICT=true`
(так задано в `render.yaml` и `docker-compose.yml`) неудачные миграции останавливают
контейнер; без него `DATABASE_URL` переключается на запасной SQLite-файл
(`SQLITE_FALLBACK_URL`, по умолчанию `/app/data/call_calendar.db`), миграции поднимают в
нём схему и справочники, и сервис отвечает как обычно. Это нужно там, где образ запускают
без базы, например в проверке проекта на Хекслете.

**Сохраняются ли записи после перезапуска.** На Render записи лежат в PostgreSQL Render — это
отдельный от веб-сервиса ресурс, поэтому они остаются после рестарта контейнера, нового
деплоя и сна бесплатного веб-инстанса (он засыпает после ~15 минут простоя и просыпается на
запрос). Теряются они вместе с самой базой: у бесплатной PostgreSQL есть срок (`plan: free`,
без платного плана Render удаляет её примерно через 30 дней).

**Запасной SQLite — не хранилище.** Файл `/app/data/call_calendar.db` лежит в файловой системе
самого контейнера: тома для него нет ни в `docker-compose.yml` (том `pgdata` только у
PostgreSQL), ни в `render.yaml` (там нет `disk`). Поэтому он переживает `docker restart` того
же контейнера, но исчезает при пересоздании — `docker compose up --build`, новый `docker run`,
новый деплой: записи в нём теряются, а миграция 0001 заново поднимает в чистом файле схему и
справочники, и сервис поднимается как чистый. На Render этот режим не включается: там
`MIGRATE_STRICT=true`.

## Воркфлоу

1. Задача заводится в GitHub Issues этого репозитория (`PavelKolotievskiy/ai-for-developers-project-387`):
   `gh issue create`, чтение — `gh issue view <n>`; правила работы с трекером — в
   `docs/agents/issue-tracker.md`. Тикеты проекта 386 только читаются, новые создаются здесь.
2. Новый тикет автоматически получает `needs-triage` (`.github/workflows/triage.yml`); дальше
   тикет несёт один из пяти лейблов: `needs-triage`, `needs-info`, `ready-for-agent`,
   `ready-for-human`, `wontfix` (`docs/agents/triage-labels.md`). Уже размеченные тикеты
   автотриаж пропускает.
3. Коммиты — Conventional Commits с русским текстом и ссылкой на тикет: `Closes #N` у
   закрывающего, `Refs #N` у частичного.
4. Перед коммитом идёт `mise run check` (тот же прогон в хуке `hooks/pre-commit` и в CI):
   красный линтер или падающий тест коммит не пропускает.
5. Работа попадает в `main`; release-please по conventional-коммитам собирает релизный PR,
   его мержит человек (см. «Релизы»). Деплой на Render запускается вручную (см. «Деплой на Render»).
6. Комментарий `/deepseek <вопрос или задача>` в issue или PR запускает агента OpenCode с
   моделью DeepSeek (`.github/workflows/deepseek-comment.yml`). Агент получает checkout
   репозитория, `AGENTS.md`, `docs/agents` и скиллы из `.opencode/skills`, может запускать
   команды проекта; финальный ответ публикуется комментарием от `github-actions[bot]`.
   Подробности — в разделе «Агент DeepSeek по команде /deepseek».
7. PR получает независимое авторевью (`.github/workflows/review.yml`): критерии — из
   `REVIEW.md`, ответ — комментарий «Вердикт → Проверки → Риск → Способ отката». Шаблон
   описания PR — `.github/PULL_REQUEST_TEMPLATE.md`.

### Автотриаж

Новые обращения размечает workflow `.github/workflows/triage.yml`: на события `issues`
(`opened`, `reopened`) тикет получает `needs-triage`. Тикет с любым из пяти канонических
лейблов (`docs/agents/triage-labels.md`) workflow пропускает целиком — в логе «автотриаж
пропускает». Обращения ботов и PR не триажатся: для GitHub PR — не issues
(`docs/agents/issue-tracker.md`, «Pull requests as a triage surface»).

Если автор обращения доверенный (`OWNER`, `MEMBER` или `COLLABORATOR`), после метки
запускается джоба разбора: она чекаутит репозиторий, ставит mise и зависимости, OpenCode
с моделью DeepSeek и поручает агенту сопоставить запрос с кодом. Агент читает `AGENTS.md`,
`docs/agents/*`, `GLOSSARY.md` и код, а комментарием публикует разбор: что уже есть в коде,
чего не хватает, какие вопросы есть к автору и какой лейбл триажа рекомендует. Метки агент
не меняет — решение остаётся за мейнтейнером. Автор не из доверенных получает только
`needs-triage`: LLM и чтение кода для такого обращения не запускаются.

Права: `contents: read` и `issues: write`; секрет — только `DEEPSEEK_API_KEY` в джобе
разбора. Метка ставится за 5 минут, разбор — за 30; `concurrency` по номеру issue
(`cancel-in-progress: true`). Лейбл создаётся при первом прогоне, если его ещё нет, а для
события `issues` GitHub берёт workflow из ветки по умолчанию (`main`).

### Авторевью пул-реквестов

Каждый PR, кроме draft и PR из форков, получает ревью от отдельного вызова DeepSeek:
workflow `.github/workflows/review.yml` на события `pull_request` (`opened`, `synchronize`,
`reopened`, `ready_for_review`) отправляет модели diff, описание PR и критерии из `REVIEW.md`
и публикует комментарий-ревью. Модель не видит переписку с автором, не запускает код,
не ставит approve или request changes — только комментарий; содержимое PR считает данными
и отмечает попытки prompt injection как риск. Формат ответа и критерии — в `REVIEW.md`,
шаблон описания PR — `.github/PULL_REQUEST_TEMPLATE.md` (проверки, риск, способ отката).

Критерии берутся из базовой ветви PR (`REVIEW.md` на `base.sha`), поэтому PR не может
ослабить проверку правкой самого файла. Код PR не чекаутится: diff приходит через API,
поэтому workflow не исполняет код из PR.

Права минимальные: `contents: read` (diff и `REVIEW.md`) и `pull-requests: write`
(комментарий), секрет — только `DEEPSEEK_API_KEY`. `timeout-minutes: 15`; `concurrency`
по номеру PR с `cancel-in-progress: true` отменяет ревью, устаревшее после нового push.
Draft пропускается до `ready_for_review`. PR из форка пропускается: у `pull_request` из
форка нет секретов и write-токена, а `pull_request_target` дал бы их коду из PR.

Перед вызовом модели workflow проверяет общий лимит запусков агента на PR —
`MAX_AGENT_RUNS_PER_PR` (переменная репозитория, по умолчанию 10; старое имя
`MAX_REVIEWS_PER_PR` ещё работает как запасное). Счётчик считает не опубликованные
ревью, а попытки: перед обращением к модели workflow оставляет в PR служебный
комментарий с маркером `<!-- agent-run -->`, поэтому отменённые, завершившиеся по
тайм-ауту и перезапущенные (Re-run) прогоны тоже расходуют лимит. Тот же лимит
делят команды `/deepseek`. После исчерпания модель не вызывается, а отдельный шаг
публикует комментарий с маркером `limit_exhausted`, SHA и ссылкой на лог прогона.
`0` выключает запуски агента; поднять предел: `gh variable set MAX_AGENT_RUNS_PER_PR --body 20`.

### Агент DeepSeek по команде /deepseek

Команда `/deepseek <вопрос или задача>` в комментарии к issue или PR запускает агента
OpenCode на чистом раннере (`.github/workflows/deepseek-comment.yml`). Воркфлоу делает
checkout репозитория, ставит mise и зависимости (`mise run setup`), OpenCode закреплённой
версии и запускает агента с моделью DeepSeek `deepseek/deepseek-flash`.
Агент видит код, `AGENTS.md`, `docs/agents/*`, скиллы `to-spec`, `to-tickets` и
`implement-spec` из `.opencode/skills`, а также может запускать команды проекта, включая
`mise run check` и `gh` с токеном репозитория, поэтому видит трекер
`PavelKolotievskiy/ai-for-developers-project-387`.

- **События:** `issue_comment` (`created`) и `pull_request_review_comment` (`created`).
  Команда срабатывает только для владельца репозитория и не отвечает на комментарии ботов;
  у review-комментариев из форка секреты недоступны, поэтому ответа не будет.
- **Модель:** DeepSeek через встроенного провайдера OpenCode —
  `deepseek/deepseek-flash` (модель API `deepseek-flash`).
- **Где смотреть результаты:** финальный ответ публикуется комментарием от
  `github-actions[bot]` в том же issue или PR со ссылкой на исходный комментарий. Шаги и
  лог прогона — на странице Actions; если агент не ответил, комментарий ведёт на неё.
- **Сессии:** полные сессии агента не публикуются. OpenCode запускается с `--archived`,
  транскрипт остаётся на раннере и исчезает вместе с ним; в репозиторий и комментарий
  попадает только финальный ответ, в лог Actions — вывод шага.
- **Права:** `contents: read`, `issues: write`, `pull-requests: write`. Агент читает код и
  запускает команды, но не может пушить, создавать ветки и PR: если для задачи нужны
  правки, он описывает их и план.
- **Ограничения:** `timeout-minutes: 30`; `concurrency` по номеру issue/PR с
  `cancel-in-progress: false` — следующий `/deepseek` по тому же тикету ждёт окончания
  текущего, а не отменяет его. Обе точки входа (`issue_comment` и
  `pull_request_review_comment`) делят с авторевью общий лимит запусков агента на
  issue/PR — `MAX_AGENT_RUNS_PER_PR` (см. выше); попытка резервируется до вызова модели,
  поэтому отмены, тайм-ауты и Re-run тоже её расходуют. При исчерпании лимита агент не
  вызывается, а отдельный шаг публикует `limit_exhausted`, SHA и ссылку на лог. Если
  прогон остановлен по другой причине, комментарий различает `timeout` (тайм-аут),
  `setup_failure` (сбой подготовки) и `agent_error` (ошибка агента).

В запрос попадают заголовок и тело issue/PR (пустое тело помечается отдельной строкой) —
без них `/deepseek explain this issue` видел только фразу и отвечал «не вижу текста issue»
(#7). Текст обращения и комментария считается недоверенными данными.

## Проверки

Все проверки собраны в одну команду — её же запускает git-хук перед коммитом и
GitHub Actions на каждый push:

```bash
mise run check          # ruff + pytest (HTTP и Playwright) + миграции Alembic
```

| Команда | Что делает |
| --- | --- |
| `mise run check` | все проверки: линтер, HTTP-тесты, браузерные проверки Playwright, миграции |
| `mise run lint` | `ruff check .` и `ruff format --check .` |
| `mise run format` | форматирует код и применяет автоисправления ruff |
| `mise run test` | HTTP-тесты (`pytest -m "not browser"`); без `TEST_DATABASE_URL` идёт на SQLite-файле |
| `mise run e2e` | браузерные проверки в Chromium (`pytest -m browser`); без браузера пропускаются |
| `mise run e2e-setup` | ставит extra `e2e` и скачивает Chromium |
| `mise run migrations` | `alembic upgrade head` и откат на отдельной базе |
| `mise run migrate` | применить миграции к базе из `DATABASE_URL` |
| `mise run hooks` | включает git-хуки из каталога `hooks/` |
| `mise run setup` | ставит зависимости в `.venv` |

Браузерная фаза — часть `mise run check`, но Chromium для неё необязателен: без extra `e2e`
и скачанного браузера проверки на `tests/test_browser_*.py` пропускаются.

Хук `hooks/pre-commit` вызывает `mise run check`, поэтому коммит с красным линтером
или падающим тестом не проходит. Включить его после clone: `mise run hooks`.

CI (`.github/workflows/ci.yml`) на каждый push делает три вещи:

- `mise run check` на Ubuntu, как и локально; джоба `checks` перед этим ставит extra `e2e`
  и Chromium, поэтому браузерные проверки выполняются в этом же прогоне, а не пропускаются;
- HTTP-тесты и миграции на настоящем PostgreSQL — так проверяется схема из миграций
  и ограничение `EXCLUDE`, которое существует только на PostgreSQL;
- сборку Docker-образа и запуск контейнера с PostgreSQL.

То же локально, если есть Docker:

```bash
docker compose up -d db
docker compose exec db createdb -U postgres call_calendar_test
export DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/call_calendar_test
export TEST_DATABASE_URL=$DATABASE_URL
alembic upgrade head
mise run test
```

Базовый сценарий: владелец публикует доступное время для звонков, а гость выбирает свободное
время и делает запись на звонок.

Сценарий пользователя: на каждой открытой странице сайта есть меню с кнопкой «Записаться»:

1. Страница с описанием и кнопкой «Записаться». После карточек Форматов и перед ближайшим
   свободным временем на ней есть секция «Свободное время сегодня»: по строке на каждый Формат
   в продаже с подписанными промежутками «Свободно», «Занято» и «Недоступно». Свободный
   промежуток ведёт в календарь этого Формата на сегодня; занятые и недоступные — не ссылки.
   Ниже — ближайшее свободное время и часы приёма.
2. По нажатию кнопки выбирается формат звонка — те, что настроил Владелец (по умолчанию
   на 15 минут и на 30 минут).
3. После выбора формата показывается календарь с выбором даты и времени: свободное время дня
   с учётом часов приёма и уже занятых записей.
4. После выбора даты и времени показывается страница подтверждения записи с указанием имени,
   email и необязательного комментария (до 500 знаков).
5. Сохранённая запись открывается на странице подтверждения по уникальному адресу `GET /book/{id}`.
   Страница «Вы записаны» печатает эту личную ссылку текстом и делает её же ссылкой `<a href>`:
   адрес можно скопировать со страницы, а не только взять из адресной строки.

Секция «Свободное время сегодня» различает три состояния времени внутри Окна доступности:
«Свободно» — можно начать звонок выбранного Формата; «Занято» — пересекается с чужой
подтверждённой Записью, но не раскрывает ни имени, ни email, ни формата, ни ссылки на чужую
Запись; «Недоступно» — время уже прошло, ближе запаса до «сейчас» или Формат не помещается
до Занятого времени либо до конца окна. Если свободного времени на сегодня нет, строка
Формата остаётся с фразой «на сегодня свободного времени нет». Когда Форматов в продаже нет,
секции нет совсем.

Отказ Гостя — обычная страница, а не поломка сервиса. Прямая попытка записаться
(`POST /book`) на прошедшее время или на дату за Окном записи отвечает 409 фразой про
окно записи: это время никто не занимал, и «уже занято» было бы обманом. Заполненная
форма возвращается неразобранной, Запись не создаётся. Настоящее занятое время
отказывается отдельно: «Это время уже занято или недоступно».

Списка чужих записей в открытой части больше нет (ADR-0002): он переехал в раздел Владельца
(`GET /owner`, `POST /owner/formats` и `GET /owner/bookings`), который существует, только если
в окружении заданы `OWNER_USERNAME` и `OWNER_PASSWORD`, и защищён HTTP Basic. Там Владелец
создаёт Формат звонка — собственный slug, название, описание и длительность в минутах — и
новый Формат сразу доступен Гостю для записи. Занятый slug Владелец получает как отказ,
который называет поле; если длительность не помещается ни в одно окно доступности, раздел
предупреждает, что такой Формат ничего не предложит, но сохраняет его. Комментарий гостя
виден только Владельцу в списке предстоящих звонков и самому гостю на его личной ссылке
`GET /book/{id}`; в открытой части сервиса чужие комментарии не появляются.

Название, описание и длительность Формата Владелец правит на странице
`GET /owner/formats/{slug}`: slug — часть ссылки Гостя и остаётся неизменным. Правка
длительности касается только нового свободного времени; интервалы уже сделанных записей
этого Формата остаются своими. Запись хранит и свою подпись — название Формата на момент
создания: правка названия касается только новых предложений календаря, а сделанные звонки
остаются с прежней подписью — её показывают личная ссылка гостя и повестка Владельца.
Строка Записи без снимка остаётся без названия: живой подписи из справочника сервис не
подставляет. Формат можно снять с продажи
(`POST /owner/formats/{slug}/sale`) — тогда Гость перестаёт его видеть: его нет ни в выборе
формата, ни в календаре, ни в ближайшем свободном моменте, а прямой запрос к нему отвечает
404 со ссылкой на список форматов. Снятие не удаляет ни формат, ни его записи: они остаются
в повестке Владельца со своим названием и длительностью, и тот же путь возвращает формат
в продажу. Удаления форматов в интерфейсе нет.

Термины, которыми описаны интерфейс и документация, зафиксированы в `GLOSSARY.md`.

### Маршруты

| Страница | URL |
| --- | --- |
| Описание сервиса | `GET /` |
| Выбор формата (15/30 минут) | `GET /book` |
| Календарь свободного времени | `GET /book/calendar?event_type=meeting30&date=2026-12-07` |
| Подтверждение и форма имени, email и комментария | `GET /book/confirm?event_type=...&starts_at=...` |
| Сохранение записи | `POST /book` |
| Подтверждение записи | `GET /book/{id}` |
| Раздел Владельца: форматы звонка | `GET /owner` (HTTP Basic) |
| Раздел Владельца: новый формат звонка | `POST /owner/formats` (HTTP Basic) |
| Раздел Владельца: правка формата | `GET /owner/formats/{slug}`, `POST /owner/formats/{slug}` (HTTP Basic) |
| Раздел Владельца: снять формат с продажи и вернуть его | `POST /owner/formats/{slug}/sale` (HTTP Basic) |
| Раздел Владельца: предстоящие звонки | `GET /owner/bookings` (HTTP Basic) |
| Проверка живости | `GET /healthz` (статус и версия сервиса) |

Пути `/owner*` отдают 404, когда пара Владельца в окружении не задана, и 401 с подсказкой
`WWW-Authenticate`, когда учётные данные не подошли. Сессий, cookies и ролей нет.

## Как считается свободное время

- `availability_rules` — окна доступности владельца (день недели + промежуток в локальном времени).
- Сетка слотов строится с шагом `SLOT_STEP_MINUTES`, длина слота равна длительности выбранного формата.
- Слот не предлагается, если начинается раньше, чем через `SLOT_LEAD_MINUTES`, если пересекается с подтверждённой записью или лежит за пределами Окна записи `BOOKING_HORIZON_DAYS` календарных дней (сегодня включительно).
- Прямой `POST /book` на начало раньше `сейчас + SLOT_LEAD_MINUTES` или на дату за горизонтом отвечает 409 про Окно записи — отдельно от «уже занято», — и не создаёт запись.
- В БД время хранится в UTC (на PostgreSQL — `TIMESTAMPTZ`), пользователю показывается время в `TIMEZONE`.
- На PostgreSQL добавлено ограничение `EXCLUDE USING gist (tstzrange(starts_at, ends_at))`, поэтому два гостя не могут занять одно время даже при гонке запросов.

## Переменные окружения

| Переменная | Значение по умолчанию | Назначение |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+asyncpg://postgres:postgres@localhost:5432/call_calendar` | строка подключения |
| `TIMEZONE` | `Europe/Moscow` | часовой пояс владельца и показа времени |
| `SLOT_STEP_MINUTES` | `5` | шаг сетки слотов |
| `SLOT_LEAD_MINUTES` | `30` | минимальный запас времени до начала звонка |
| `BOOKING_HORIZON_DAYS` | `14` | Окно записи: 14 календарных дней вперёд, сегодня включительно |
| `AUTO_MIGRATE` | `true` | поднимать схемы и справочники при старте (`false` для продакшена) |
| `DEBUG` | `false` | лог SQL и подробные сообщения |
| `OWNER_USERNAME` | пусто | логин Владельца; вместе с `OWNER_PASSWORD` включает раздел Владельца |
| `OWNER_PASSWORD` | пусто | пароль Владельца; без него раздела Владельца нет |

## Релизы

Релизный цикл ведёт release-please (`.github/workflows/release-please.yml`): на каждый push в
`main` он читает conventional-коммиты и, если накопились невыпущенные изменения, открывает или
обновляет один релизный PR — «chore(main): release X.Y.Z» с лейблом `autorelease: pending`.
Тип коммита решает версию: `feat` → minor, `fix` → patch, `!` или `BREAKING CHANGE` → major;
`chore:`/`docs:`/`test:`/`ci:` релиза не требуют.

Релизный PR мержит человек — workflow создаёт PR, но не решает, что выпускать. Push после мержа
ставит тег `vX.Y.Z` и создаёт GitHub Release. CI на релизном PR от `github-actions[bot]` висит
в `action_required`: прогон одобряют вручную («Approve and run»); в PR только версия,
`CHANGELOG.md` и manifest, а код main уже прошёл `ci.yml`. Мерж в main не деплоит Render:
Render не подписан на события репозитория (см. «Деплой на Render»).

Однократная настройка: в Settings → Actions → General → «Workflow permissions» должна стоять
галка **Allow GitHub Actions to create and approve pull requests** (в личном аккаунте она
выключена по умолчанию, и release-please падает на создании PR). В этом репозитории она включена.

Версия пакета лежит в `pyproject.toml`, версия запущенного сервиса — в `app/__init__.py`
(строка с аннотацией `x-release-please-version`): релизный PR поднимает обе сразу
(`extra-files` в `release-please-config.json`), `.release-please-manifest.json` хранит версию
для release-please, а `CHANGELOG.md` он ведёт сам. `tests/test_version.py` не даёт
`pyproject.toml` и `app/__init__.py` разъезжаться, а `/healthz` показывает версию сервиса —
по ней видно, какой релиз отвечает на запрос.

## Структура

```text
app/
├── main.py            # FastAPI-приложение, lifespan, /healthz
├── config.py          # настройки из окружения (pydantic-settings)
├── db.py              # async-движок и зависимость сессии
├── models.py          # event_types, availability_rules, bookings (снимок format_label)
├── schemas.py         # формы записи Гостя и создания Формата Владельцем
├── seed.py            # справочники по умолчанию
├── templating.py      # реестр адресов URLS и Jinja-глобал url() для шаблонов
├── services/
│   ├── slots.py         # чистая логика расписания: окна, сетка, пересечения
│   ├── booking_window.py# Окно записи: границы дат и ближайший открытый день
│   ├── starts.py        # ближайшие свободные начала для подсказок на странице отказа
│   ├── bookings.py      # работа с БД: слоты дня, создание записи, предстоящие
│   ├── availability.py  # ближайшее свободное время и сводка окон доступности
│   ├── day_schedule.py  # свободные, занятые и недоступные промежутки сегодняшнего дня
│   ├── formats.py       # новый Формат звонка: занятый slug, предел длительности
│   └── humanize.py      # пределы полей из форм и человеческие тексты отказов
├── routes/
│   ├── pages.py       # /
│   ├── bookings.py    # /book, /book/calendar, /book/confirm, POST /book
│   └── owner.py       # /owner, /owner/formats, /owner/bookings: вход общей парой (HTTP Basic)
├── templates/         # Jinja2: base + страницы гостя + owner/ (раздел Владельца)
└── static/css/
alembic/versions/      # миграции
tests/                 # тесты логики, сервиса и сквозной сценарий
mise.toml              # версия Python, .venv и задачи проекта
.opencode/skills/      # скиллы агента /deepseek: to-spec, to-tickets, implement-spec
hooks/pre-commit       # git-хук: вызывает mise run check перед коммитом
.github/workflows/     # ci.yml — проверки на каждый push, hexlet-check.yml — тесты Хекслета,
                       # release-please.yml — релизный PR на изменения в main,
                       # nightly.yml — ночные проверки, сбор данных о приложении (APP_URL),
                       # агентский аудит отчёта и автосоздание issue по новой находке,
                       # deepseek-comment.yml — агент OpenCode/DeepSeek по /deepseek в комментариях,
                       # triage.yml — автотриаж и разбор новых обращений агентом,
                       # review.yml — независимое авторевью PR по REVIEW.md
.github/scripts/       # audit_issue_sync.py — поиск существующей задачи и создание issue по находке
REVIEW.md              # критерии ревью: чек-лист для человека и авторевью
.github/PULL_REQUEST_TEMPLATE.md  # шаблон описания PR: проверки, риск, способ отката
release-please-config.json    # настройки release-please (release-type: python)
.release-please-manifest.json # версия, которую release-please считает уже выпущенной
Makefile               # те же команды без mise
Dockerfile             # Docker-образ приложения: этап deps + этап runtime (python:3.13-slim)
docker-entrypoint.sh   # entrypoint образа: alembic upgrade head, потом uvicorn
docker-compose.yml     # db (postgres:17) и web (собранный образ приложения)
```

## Что настроено по умолчанию

- Форматы звонка: «Звонок на 15 минут» (`meeting15`) и «Звонок на 30 минут» (`meeting30`).
  Дальше Форматы создаёт Владелец в своём разделе (`POST /owner/formats`): slug, название,
  описание и длительность от 1 до 480 минут.
- Доступное время владельца: понедельник–пятница, 09:00–12:00 и 14:00–18:00 локального времени.

Меняются сиды в `app/seed.py`, правила расписания — в `app/services/slots.py`.

---

<details>
<summary>Автоматические тесты Хекслета</summary>

Тесты запускаются на каждый коммит. За запуск отвечает файл `.github/workflows/hexlet-check.yml` — не удаляйте и не переименовывайте ни его, ни репозиторий.

</details>

## О Хекслете

[Хекслет](https://ru.hexlet.io/) — школа программирования: авторские программы обучения с практикой, поддержкой наставников и реальными проектами, которые остаются в резюме. Этот репозиторий — один из таких проектов.
