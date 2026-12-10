from __future__ import annotations

import asyncio
import importlib.util
import os
import re
import socket
import sys
import threading
import time
from base64 import b64encode
from collections.abc import AsyncIterator, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import pytest
import uvicorn
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

if TYPE_CHECKING:  # playwright ставится extra `e2e`; в рантайме импорт делают сами фикстуры
    from playwright.sync_api import Browser, BrowserContext, Page

# Тестам не нужен запущенный PostgreSQL: по умолчанию это SQLite-файл pytest.db.
# TEST_DATABASE_URL переключает тесты на настоящий PostgreSQL (так работает CI).
# База разработки (DATABASE_URL из окружения или .env) тестами не используется.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
TEST_DB = Path(__file__).resolve().parents[1] / "pytest.db"

os.environ["DATABASE_URL"] = TEST_DATABASE_URL or f"sqlite+aiosqlite:///{TEST_DB.as_posix()}"
os.environ["TIMEZONE"] = "UTC"
os.environ["SLOT_STEP_MINUTES"] = "5"
os.environ["SLOT_LEAD_MINUTES"] = "30"
os.environ["BOOKING_HORIZON_DAYS"] = "14"
os.environ["AUTO_MIGRATE"] = "true"

# Раздел Владельца закрыт общей парой из окружения (ADR-0002). По умолчанию пары нет
# (пустые значения = «раздела нет»), чтобы тесты гостевой части не зависели от .env
# разработчика. Помощники owner_credentials/owner_client включают раздел явно.
OWNER_USERNAME = "owner-test"
OWNER_PASSWORD = "shared-secret-pair"
os.environ["OWNER_USERNAME"] = ""
os.environ["OWNER_PASSWORD"] = ""

from app import time_utils  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import create_engine  # noqa: E402
from app.main import app, lifespan  # noqa: E402
from app.models import Base  # noqa: E402
from app.seed import EVENT_TYPE_ROWS, seed_defaults  # noqa: E402
from app.time_utils import date_local, to_utc  # noqa: E402

get_settings.cache_clear()

# --- Шов текущего момента ---------------------------------------------------
# Приложение смотрит в системные часы только через `app.time_utils.now_utc`
# (это сторожит тест tests/test_clock_independence.py). Тесты подменяют её
# фиксированным моментом, поэтому ни одна проверка не зависит от того, во сколько
# и в какой день недели её запустили: «сегодня» всегда будний день в середине
# Окна доступности, и у него гарантированно есть старты.
#
# `TEST_FROZEN_NOW` переключает момент — так один и тот же прогон проверяют на
# враждебные часы (выходной 23:50 UTC, будний 17:45 UTC).
SYSTEM_NOW = time_utils.now_utc
DEFAULT_FROZEN_NOW = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)  # четверг
FROZEN_NOW = (
    to_utc(datetime.fromisoformat(os.environ["TEST_FROZEN_NOW"]))
    if os.environ.get("TEST_FROZEN_NOW")
    else DEFAULT_FROZEN_NOW
)
_FAKE_NOWS: set[Callable[[], datetime]] = set()  # все подмены часов, созданные фикстурами


def _freeze_clock(monkeypatch: pytest.MonkeyPatch, moment: datetime) -> datetime:
    """Ставит фиксированный момент вместо часов во все модули, которые их импортировали.

    `from app.time_utils import now_utc` привязывает имя в самом модуле, поэтому одной
    подмены `app.time_utils.now_utc` мало: проходим по sys.modules и меняем имя там, где
    оно указывает на настоящие часы или на уже созданную нами подмену (так `clock_at`
    работает поверх autouse-фикстуры `frozen_now`). Возвращает фиксированный момент.
    """
    frozen = to_utc(moment)

    def now_frozen() -> datetime:
        return frozen

    _FAKE_NOWS.add(now_frozen)
    for module in list(sys.modules.values()):
        current = getattr(module, "now_utc", None)
        if current is SYSTEM_NOW or current in _FAKE_NOWS:
            monkeypatch.setattr(module, "now_utc", now_frozen)
    return frozen


@pytest.fixture(autouse=True)
def frozen_now(monkeypatch: pytest.MonkeyPatch) -> datetime:
    """Фиксированный «сейчас» каждой проверки: часы приложения стоят на `FROZEN_NOW`."""
    return _freeze_clock(monkeypatch, FROZEN_NOW)


@pytest.fixture
def today(frozen_now: datetime) -> date:
    """«Сегодня» в часовом поясе Владельца — по фиксированному моменту тестов."""
    return date_local(frozen_now, get_settings().timezone)


@pytest.fixture
def clock_at(monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], Iterator[datetime]]:
    """Контекст-менеджер: на время блока ставит часы приложения на заданный момент.

    Нужен проверкам, которые специально играют враждебными часами: выходной 23:50 UTC,
    будний вечер 17:45 UTC.
    """

    @contextmanager
    def move(moment: datetime) -> Iterator[datetime]:
        yield _freeze_clock(monkeypatch, moment)

    return move


@pytest.fixture
def system_clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[], datetime]:
    """На время теста возвращает приложению настоящие часы.

    Так видно, что без переданного момента сервисы по-прежнему берут «сейчас», а не
    значение, зашитое тестами.
    """
    for module in list(sys.modules.values()):
        current = getattr(module, "now_utc", None)
        if current is SYSTEM_NOW or current in _FAKE_NOWS:
            monkeypatch.setattr(module, "now_utc", SYSTEM_NOW)
    return SYSTEM_NOW


@pytest.fixture(scope="session")
def schema() -> None:
    """Поднять схему один раз на сессию: DDL на SQLite стоит около двух секунд."""
    if not TEST_DATABASE_URL and TEST_DB.exists():
        TEST_DB.unlink()

    async def prepare() -> None:
        test_engine = create_engine(os.environ["DATABASE_URL"])
        # На PostgreSQL это проверка «схема уже есть», на SQLite — создаёт её заново.
        async with test_engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        await test_engine.dispose()

    asyncio.run(prepare())


async def _clear_data() -> None:
    """Очистить строки, оставив схему: перед каждым тестом база пустая.

    На PostgreSQL — TRUNCATE, потому что схему подняли миграции и портить её нельзя.
    """
    test_engine = create_engine(os.environ["DATABASE_URL"])
    try:
        if TEST_DATABASE_URL:
            tables = ", ".join(reversed(list(Base.metadata.tables)))
            async with test_engine.begin() as connection:
                await connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        else:
            for table in reversed(Base.metadata.tables.values()):
                async with test_engine.begin() as connection:
                    await connection.execute(table.delete())
    finally:
        await test_engine.dispose()


@pytest.fixture
def require_postgres() -> None:
    """Пропустить тест, если он запущен не на PostgreSQL."""
    if not TEST_DATABASE_URL:
        pytest.skip("тест требует PostgreSQL: задайте TEST_DATABASE_URL")


@pytest.fixture
async def client(schema: None, frozen_now: datetime) -> AsyncIterator[httpx.AsyncClient]:
    """HTTP-клиент поверх приложения с полным циклом lifespan (справочники сеются в lifespan).

    Момент «сейчас» зафиксирован фикстурой `frozen_now`: страницы календаря видят одно и то
    же сегодня при любом времени запуска теста.
    """
    await _clear_data()
    async with lifespan(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", follow_redirects=True
        ) as http_client:
            yield http_client


@contextmanager
def _owner_pair(username: str | None, password: str | None) -> Iterator[None]:
    """Ставит пару Владельца в окружение и сбрасывает кэш настроек; после блока — как было.

    `get_settings()` кэширован `lru_cache`, поэтому без `cache_clear()` приложение
    продолжило бы видеть настройки предыдущего теста.
    """
    keys = ("OWNER_USERNAME", "OWNER_PASSWORD")
    saved = {key: os.environ.get(key) for key in keys}
    for key, value in zip(keys, (username, password), strict=True):
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    get_settings.cache_clear()
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        get_settings.cache_clear()


@pytest.fixture
def owner_credentials() -> Iterator[tuple[str, str]]:
    """Пара Владельца задана в окружении; после теста окружение и кэш — как были."""
    with _owner_pair(OWNER_USERNAME, OWNER_PASSWORD):
        yield OWNER_USERNAME, OWNER_PASSWORD


@pytest.fixture
def owner_pair_absent() -> Iterator[None]:
    """Пары Владельца в окружении нет: раздел должен отсутствовать (404)."""
    with _owner_pair(None, None):
        yield


@pytest.fixture
async def owner_client(
    client: httpx.AsyncClient, owner_credentials: tuple[str, str]
) -> AsyncIterator[httpx.AsyncClient]:
    """Помощник раздела Владельца: второй клиент того же приложения с HTTP Basic.

    `client` остаётся гостевым (без учётных данных), поэтому один тест может сравнивать
    открытую часть сервиса с разделом Владельца.
    """
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        follow_redirects=True,
        auth=httpx.BasicAuth(*owner_credentials),
    ) as owner_http:
        yield owner_http


@pytest.fixture
async def client_without_owner_pair(
    client: httpx.AsyncClient, owner_pair_absent: None
) -> httpx.AsyncClient:
    """Гостевой клиент, когда пара Владельца НЕ задана: раздела Владельца нет."""
    return client


@pytest.fixture
async def session(schema: None, frozen_now: datetime) -> AsyncIterator[object]:
    """Сессия БД для тестов сервисного слоя, с фиксированным моментом «сейчас»."""
    await _clear_data()
    test_engine = create_engine(os.environ["DATABASE_URL"])
    session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with session_factory() as db_session:
        await seed_defaults(db_session)
        yield db_session
    await test_engine.dispose()


# --- Сторож гостевого словаря -------------------------------------------------
# Служебные слова, которых не должно быть в тексте для Гостя (словарь интерфейса,
# GLOSSARY.md). Список был дублирован в пяти файлах тестов — теперь он один.
# Сравнение по основе и без регистра: «владел» ловит «Владелец» и «Владельца»,
# «слот» ловит любую форму слова.
GUEST_STEMS = ("слот", "владел", "встреч", "тип события", "предстоящие события")


def _assert_guest_vocabulary(page: str) -> None:
    """Падает с именем основы, если служебное слово просочилось в гостевой текст."""
    lowered = page.lower()
    for stem in GUEST_STEMS:
        assert stem not in lowered, f"{stem!r} появилось в гостевом тексте"


@pytest.fixture
def guest_vocabulary() -> Callable[[str], None]:
    """Общая проверка слов гостевых страниц: один список основ на все тесты."""
    return _assert_guest_vocabulary


# --- Браузерные проверки -------------------------------------------------------
# Проверки в настоящем Chromium (Playwright): Гость и Владелец кликают по тем же
# страницам, что человек, — ссылки шагов, кнопки, формы, ответы на отказ.
#
# Сервер поднят в этом же процессе (uvicorn в фоновой нити) и работает с тем же
# объектом `app`: фиксированные часы (`frozen_now`) и тестовая база действуют и для
# браузера, поэтому проверка не зависит ни от времени запуска, ни от PostgreSQL.
#
# Без extra `e2e` и скачанного браузера эти проверки пропускаются — так `mise run check`
# работает и без Chromium. Ставить браузер: `mise run e2e-setup`.


def _chromium_path() -> str | None:
    """Путь к Chromium или None: extra не поставлен либо браузер не скачан."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    try:
        with sync_playwright() as playwright:
            path = Path(playwright.chromium.executable_path)
        # Скачанный браузер — иначе проверка падает на запуске вместо пропуска.
        return str(path) if path.is_file() else None
    except Exception:  # любой отказ драйвера значит «браузера нет»
        return None


@pytest.fixture(scope="session")
def chromium() -> str:
    """Chromium для браузерных проверок; без него они пропускаются всей группой."""
    path = _chromium_path()
    if path is None:
        pytest.skip("нужен Chromium: mise run e2e-setup (extra e2e + playwright install)")
    return path


@pytest.fixture
def browser(chromium: str) -> Iterator[Browser]:
    """Chromium на каждую браузерную проверку, а не на сессию.

    Синхронный Playwright держит свой event loop в главной нити всё время, открыт ли он:
    переживёт тест — и следующим проверкам pytest-asyncio не поднять собственный цикл.
    """
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        launched = playwright.chromium.launch()
        try:
            yield launched
        finally:
            launched.close()


def _free_port() -> int:
    """Порт, который никто не держит: два прогона тестов не мешают друг другу."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture(scope="session")
def live_server(schema: None) -> Iterator[str]:
    """HTTP-адрес приложения, поднятого в фоновой нити этого процесса.

    Тот же `app` и те же модули, что у остальных тестов: подменённые часы и тестовая база
    остаются в силе, поэтому браузер ходит по сервису как человек, но «сегодня» у проверки
    всегда одно и то же. Лифспан запускается вместе с сервером и сеет справочники.
    """
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, name="live-app", daemon=True)
    thread.start()

    deadline = time.monotonic() + 30
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("приложение для браузерных проверок не поднялось")
        time.sleep(0.05)

    yield f"http://127.0.0.1:{port}"

    server.should_exit = True
    thread.join(timeout=15)


@pytest.fixture
def live_data(live_server: str) -> None:
    """Пустые таблицы и справочники заново перед каждой браузерной проверкой.

    `_clear_data` вычищает и справочники, а лифспан сервера сидит их один раз при старте —
    поэтому справочники садим здесь, перед каждым тестом.

    Корутина уходит в отдельную нить: синхронный Playwright держит свой event loop в главной
    нити, и `asyncio.run()` там уже не поднять.
    """

    async def prepare() -> None:
        await _clear_data()
        test_engine = create_engine(os.environ["DATABASE_URL"])
        try:
            session_factory = async_sessionmaker(test_engine, expire_on_commit=False)
            async with session_factory() as db_session:
                await seed_defaults(db_session)
        finally:
            await test_engine.dispose()

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(lambda: asyncio.run(prepare())).result()


@pytest.fixture
def page_factory(live_server: str, live_data: None, browser: Browser) -> Iterator[Callable]:
    """Открыть страницу приложения в Chromium; лишние контексты закрывает после теста.

    Нужен проверкам, которые сравнивают две роли одновременно: Гость и Владелец видят
    сервис разными глазами и не должны мешать друг другу.
    """
    contexts: list[BrowserContext] = []

    def open_page(**kwargs) -> Page:
        context = browser.new_context(base_url=live_server, **kwargs)
        contexts.append(context)
        return context.new_page()

    yield open_page

    for context in contexts:
        context.close()


@pytest.fixture
def page(page_factory: Callable) -> Page:
    """Гостевая страница в Chromium: адрес сервиса задан базой контекста, дальше — только пути."""
    return page_factory()


@pytest.fixture
def owner_page(page_factory: Callable, owner_credentials: tuple[str, str]) -> Page:
    """Страница раздела Владельца с той же общей парой, что использует `owner_client`."""
    username, password = owner_credentials
    token = b64encode(f"{username}:{password}".encode()).decode("ascii")
    return page_factory(extra_http_headers={"Authorization": f"Basic {token}"})


#: Форматы, которые сеит приложение (`app/seed.py`): браузерные проверки берут названия
#: отсюда, чтобы не держать второй список ссылок и подписей.
SEED_LABELS = {row["slug"]: row["label"] for row in EVENT_TYPE_ROWS}


@pytest.fixture
def seeded_formats() -> dict[str, str]:
    """slug → название Формата, которое видит Гость: один источник с приложением."""
    return SEED_LABELS


@pytest.fixture
def book_first_slot(seeded_formats: dict[str, str]) -> Callable[..., dict[str, str]]:
    """Провести Гостя по всем шагам записи и вернуть занятое время.

    Помощник проверкам, которым нужна уже сделанная Запись: повестка Владельца, отказ
    занятого времени, исчезнувший вариант в календаре. Возвращает slug Формата, дату,
    начало в том виде, в котором его принимает форма, начало как его видит Гость («10:30»)
    и адрес личной ссылки Записи.
    """

    def book(
        page: Page,
        *,
        format_slug: str = "meeting30",
        guest_name: str = "Аня Петрова",
        guest_email: str = "anya@example.com",
        guest_comment: str | None = None,
    ) -> dict[str, str]:
        from playwright.sync_api import expect

        page.goto("/book")
        page.get_by_role("link", name=seeded_formats[format_slug]).click()
        expect(page).to_have_url(re.compile(r"/book/calendar"))

        chosen_date = page.input_value("input[name='date']")
        slot = page.locator("a.slot").first
        expect(slot).to_be_visible()
        starts_text = slot.locator("strong").inner_text()
        slot.click()
        expect(page).to_have_url(re.compile(r"/book/confirm"))

        slug = page.input_value("input[name='event_type']")
        starts_at = page.input_value("input[name='starts_at']")

        page.get_by_label("Имя").fill(guest_name)
        page.get_by_label("Email").fill(guest_email)
        if guest_comment is not None:
            page.get_by_label("Комментарий").fill(guest_comment)
        page.get_by_role("button", name="Подтвердить запись").click()

        expect(page.locator("h1")).to_have_text("Вы записаны")

        return {
            "slug": slug,
            "date": chosen_date,
            "starts_at": starts_at,
            "starts_text": starts_text,
            "guest_name": guest_name,
            "guest_email": guest_email,
            "personal_url": page.url,
        }

    return book


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Без extra `e2e` браузерные модули пропускаются на импорте, и pytest отдаёт
    NO_TESTS_COLLECTED (5) — из-за этого `mise run e2e` и `mise run check` падали,
    хотя по AGENTS.md фаза Playwright без браузера должна пропускаться. Меняем 5 на 0
    только если playwright не установлен: настоящие падения и «нечего запускать» при
    установленном extra остаются ошибкой.
    """
    if exitstatus != pytest.ExitCode.NO_TESTS_COLLECTED:
        return
    if importlib.util.find_spec("playwright") is None:
        session.exitstatus = int(pytest.ExitCode.OK)
