"""Независимость от настоящих часов (тикет #15).

Шов один: `app.time_utils.now_utc` — единственная точка приложения, которая смотрит
в системные часы; всё остальное получает момент параметром (`now=`/`moment=`), а
HTTP-слой берёт его один раз на запрос из `current_moment` (`ctx["now"]`).

Отсюда три проверки:

1. Статическая: в `app/` и `tests/` больше никто не вызывает `datetime.now`,
   `date.today` и `utcnow` напрямую.
2. Поведенческая: сервис без переданного момента берёт «сейчас» из часов приложения
   (которые тесты фиксируют), а не из зашитой константы.
3. Враждебные часы: выходной 23:50 UTC и будний 17:45 UTC дают детерминированный
   ответ — календарь не падает пустым списком и не продаёт уже сгоревшее время.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app import time_utils
from app.config import get_settings
from app.services import free_slots, get_event_type
from app.time_utils import date_local, to_utc

ROOT = Path(__file__).resolve().parents[1]

# Враждебные моменты: ровно те часы, на которых тесты раньше flake-или.
WEEKEND_LATE = datetime(2026, 12, 12, 23, 50, tzinfo=UTC)  # суббота
WORKDAY_LATE = datetime(2026, 12, 10, 17, 45, tzinfo=UTC)  # четверг, конец рабочего дня

CLOCK_CALLS_RE = re.compile(r"\bdatetime\.now\(|\bdate\.today\(|\.utcnow\(|\bdatetime\.today\(")
SLOT_LINK_RE = re.compile(r'href="(/book/confirm\?[^"]+)"')


def _files(directory: Path) -> list[Path]:
    return sorted(p for p in directory.rglob("*.py") if "__pycache__" not in p.parts)


def test_only_time_utils_reads_the_system_clock() -> None:
    """В приложении системные часы смотрит ровно одна функция — `time_utils.now_utc`.

    `created_at` в модели — серверное время базы (`func.now()`), оно не участвует в
    правилах продажи времени и проверкам не мешает.
    """
    offenders = []
    for path in _files(ROOT / "app"):
        if path.name == "time_utils.py":
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if CLOCK_CALLS_RE.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{lineno}: {line.strip()}")
    assert offenders == [], "прямые обращения к часам помимо time_utils.now_utc:\n" + "\n".join(
        offenders
    )


def test_tests_never_read_the_real_clock() -> None:
    """Ни одна проверка не зависит от часов запуска: `date.today` запрещён везде...

    `datetime.now` разрешён только здесь — этот файл доказывает, что настоящие часы
    по-прежнему работают там, где их явно вернули (`system_clock`).
    """
    offenders = []
    this_file = Path(__file__).resolve()
    for path in _files(ROOT / "tests"):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if re.search(r"\bdate\.today\(|\.utcnow\(", line):
                offenders.append(f"{path.relative_to(ROOT)}:{lineno}: {line.strip()}")
            if path != this_file and re.search(r"\bdatetime\.now\(", line):
                offenders.append(f"{path.relative_to(ROOT)}:{lineno}: {line.strip()}")
    assert offenders == [], "тесты читают настоящие часы:\n" + "\n".join(offenders)


def test_frozen_clock_replaces_app_time(frozen_now: datetime) -> None:
    """Autouse-фикстура ставит фиксированный момент вместо часов во весь пакет app."""
    assert time_utils.now_utc() == frozen_now
    assert time_utils.today_local(get_settings().timezone) == date_local(
        frozen_now, get_settings().timezone
    )


def test_system_clock_fixture_restores_real_time(system_clock) -> None:
    """`system_clock` возвращает настоящие часы всем модулям, которые их импортировали."""
    from app.routes import pages
    from app.services import bookings, slots

    restored = system_clock
    assert time_utils.now_utc is restored
    assert pages.now_utc is restored
    assert slots.now_utc is restored
    assert bookings.now_utc is restored
    drift = abs(restored() - datetime.now(UTC))
    assert drift < timedelta(seconds=5)


async def test_service_without_a_moment_follows_the_app_clock(
    session, frozen_now: datetime, today, clock_at
) -> None:
    """Без `now=` сервис берёт «сейчас» из шва: подвинь часы — ответ изменится следом."""
    event_type = await get_event_type(session, "meeting15")
    assert event_type is not None
    settings = get_settings()

    # Берём ближайший будущий день — он открыт при любых зафиксированных часах прогона.
    day = None
    implicit = []
    for offset in range(1, settings.booking_horizon_days):
        candidate = today + timedelta(days=offset)
        slots = await free_slots(session, event_type, candidate)
        if slots:
            day, implicit = candidate, slots
            break
    assert day is not None, "в Окне записи обязан быть открытый день"

    explicit = await free_slots(session, event_type, day, now=frozen_now)
    assert [slot.starts_at for slot in implicit] == [slot.starts_at for slot in explicit]

    # Сдвигаем часы на враждебный вечер того же дня: неявный вызов должен остаться пустым,
    # как и явный с тем же моментом, — без флейка от времени запуска.
    with clock_at(WORKDAY_LATE) as moment:
        late_day = date_local(moment, settings.timezone)
        late_implicit = await free_slots(session, event_type, late_day)
        late_explicit = await free_slots(session, event_type, late_day, now=moment)
        assert late_implicit == late_explicit
        if late_day == today:
            # 17:45 + запас 30 минут — за пределами Окна доступности (до 18:00).
            assert late_implicit == []


async def test_weekend_clock_keeps_the_calendar_deterministic(client, clock_at) -> None:
    """Выходной 23:50 UTC: у «сегодня» нет времени, календарь называет понедельник."""
    with clock_at(WEEKEND_LATE):
        response = await client.get(
            "/book/calendar", params={"event_type": "meeting15", "date": "2026-12-12"}
        )

    assert response.status_code == 200
    assert not SLOT_LINK_RE.search(response.text)
    assert "2026-12-14" in response.text  # ближайший открытый день — понедельник
    landing = await client.get("/")
    assert landing.status_code == 200
    assert "Ближайшее свободное время" in landing.text
    assert "2026-12-14" in landing.text


async def test_weekday_evening_clock_does_not_sell_burned_time(client, clock_at) -> None:
    """Будний 17:45 UTC: вечер сегодня сгорел по запасу — страница ведёт на пятницу."""
    with clock_at(WORKDAY_LATE):
        calendar = await client.get(
            "/book/calendar", params={"event_type": "meeting15", "date": "2026-12-10"}
        )

    assert calendar.status_code == 200
    assert not SLOT_LINK_RE.search(calendar.text)
    assert "2026-12-11" in calendar.text  # ближайший открытый день — пятница

    # Даже прямая попытка забронировать «вчерашний» вечер получает человеческий отказ.
    burned = to_utc(datetime(2026, 12, 10, 16, 0, tzinfo=UTC))
    with clock_at(WORKDAY_LATE):
        refusal = await client.post(
            "/book",
            data={
                "event_type": "meeting15",
                "starts_at": burned.isoformat(),
                "guest_name": "Опоздавший",
                "guest_email": "late@example.com",
            },
        )

    assert refusal.status_code == 409
    assert "занято" in refusal.text.lower() or "недоступно" in refusal.text.lower()
