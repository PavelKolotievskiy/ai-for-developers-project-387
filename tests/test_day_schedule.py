"""Тесты сервиса «Свободное время сегодня»: раскладка дня и строки Форматов."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from app.services import list_event_types, set_on_sale, today_schedule
from app.services.day_schedule import (
    FREE,
    OCCUPIED,
    UNAVAILABLE,
    DayInterval,
    layout_day,
)
from app.services.slots import Rule, SlotOptions, Span

TZ = ZoneInfo("UTC")
# Четверг, 10 декабря 2026: будний день, окно доступности 09:00–12:00.
DAY = date(2026, 12, 10)
NOW = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)
SATURDAY = date(2026, 12, 12)
RULES = [Rule(weekday=DAY.weekday(), starts_at=time(9, 0), ends_at=time(12, 0))]
OPTIONS = SlotOptions(step_minutes=5, lead_minutes=30)
HORIZON_DAYS = 14


def _at(hour: int, minute: int) -> datetime:
    return datetime.combine(DAY, time(hour, minute), tzinfo=UTC)


def _layout(
    *,
    day: date = DAY,
    rules: list[Rule] | None = None,
    duration: int = 15,
    bookings: list[Span] | None = None,
    options: SlotOptions = OPTIONS,
    now: datetime = NOW,
):
    return layout_day(
        day=day,
        rules=rules or RULES,
        duration_minutes=duration,
        tz=TZ,
        horizon_days=HORIZON_DAYS,
        bookings=bookings or [],
        options=options,
        now=now,
    )


def test_day_has_free_occupied_and_unavailable_intervals() -> None:
    booking = Span(_at(11, 20), _at(11, 35))

    intervals = _layout(bookings=[booking])

    assert [(item.state, item.starts_at, item.ends_at) for item in intervals] == [
        (UNAVAILABLE, _at(9, 0), _at(10, 30)),
        (FREE, _at(10, 30), _at(11, 20)),
        (OCCUPIED, _at(11, 20), _at(11, 35)),
        (FREE, _at(11, 35), _at(12, 0)),
    ]


def test_lead_time_is_unavailable_even_when_the_booking_is_in_the_past() -> None:
    """Сгоревшая по запасу Запись — не «Занято»: время уже нельзя начать."""
    booking = Span(_at(9, 10), _at(9, 40))

    intervals = _layout(bookings=[booking])

    assert [item for item in intervals if item.state == OCCUPIED] == []
    assert intervals == (
        DayInterval(_at(9, 0), _at(10, 30), UNAVAILABLE),
        DayInterval(_at(10, 30), _at(12, 0), FREE),
    )


def test_short_format_fits_where_long_format_does_not() -> None:
    booking = Span(_at(11, 20), _at(11, 35))

    short = _layout(duration=15, bookings=[booking])
    long = _layout(duration=30, bookings=[booking])

    assert (FREE, _at(11, 35), _at(12, 0)) in [(i.state, i.starts_at, i.ends_at) for i in short]
    long_after_booking = [
        (item.state, item.starts_at, item.ends_at) for item in long if item.starts_at >= _at(11, 35)
    ]
    assert long_after_booking == [(UNAVAILABLE, _at(11, 35), _at(12, 0))]


def test_free_intervals_never_cover_an_occupied_span() -> None:
    """Свободный промежуток не может накрыть Запись при несовпадении шага и длительности."""
    rules = [Rule(weekday=DAY.weekday(), starts_at=time(9, 0), ends_at=time(11, 0))]
    booking = Span(_at(9, 5), _at(9, 10))

    intervals = _layout(
        rules=rules,
        duration=5,
        bookings=[booking],
        options=SlotOptions(step_minutes=10, lead_minutes=30),
        now=datetime(2026, 12, 10, 8, 0, tzinfo=UTC),
    )

    occupied = [item for item in intervals if item.state == OCCUPIED]
    free = [item for item in intervals if item.state == FREE]
    assert occupied == [DayInterval(_at(9, 5), _at(9, 10), OCCUPIED)]
    assert free == [
        DayInterval(_at(9, 0), _at(9, 5), FREE),
        DayInterval(_at(9, 10), _at(10, 55), FREE),
    ]


def test_a_format_shorter_than_the_grid_step_does_not_hide_a_booking() -> None:
    """Формат в 1 минуту при шаге 5 не должен «проглатывать» Запись 10:32–10:33."""
    booking = Span(_at(10, 32), _at(10, 33))

    intervals = _layout(duration=1, bookings=[booking])

    assert [item for item in intervals if item.state == OCCUPIED] == [
        DayInterval(_at(10, 32), _at(10, 33), OCCUPIED)
    ]
    assert [item for item in intervals if item.state == FREE] == [
        DayInterval(_at(10, 30), _at(10, 32), FREE),
        DayInterval(_at(10, 33), _at(11, 56), FREE),
    ]


def test_day_without_availability_has_no_intervals() -> None:
    assert _layout(day=SATURDAY) == ()


async def test_today_schedule_keeps_a_row_for_a_day_without_free_time(session) -> None:
    rows = await today_schedule(
        session,
        await list_event_types(session),
        moment=datetime(2026, 12, 12, 10, 0, tzinfo=UTC),
    )

    assert len(rows) == 2
    assert all(not row.has_free for row in rows)
    assert all(not row.occupied for row in rows)


async def test_today_schedule_skips_a_format_that_is_no_longer_on_sale(session) -> None:
    event_types = await list_event_types(session, on_sale_only=False)
    retired = next(item for item in event_types if item.slug == "meeting30")
    await set_on_sale(session, retired, on_sale=False)

    rows = await today_schedule(session, event_types, moment=NOW)

    assert [row.event_type.slug for row in rows] == ["meeting15"]
