"""Тесты чистой логики расписания: без БД и HTTP."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.services.slots import (
    Rule,
    SlotOptions,
    Span,
    find_free_slots,
    next_available_day,
    windows_for_day,
)

OPTIONS = SlotOptions(step_minutes=5, lead_minutes=30)
# Окно записи по умолчанию: сегодняшний день и 13 следующих.
HORIZON_DAYS = 14


def _rules(starts_at: time, ends_at: time, weekdays: range = range(5)) -> list[Rule]:
    return [Rule(weekday=day, starts_at=starts_at, ends_at=ends_at) for day in weekdays]


# единственное окно: понедельник 09:00–12:00
MORNING_RULES = _rules(time(9, 0), time(12, 0), weekdays=range(0, 1))
# будни 09:00–12:00 и 14:00–18:00
WORKDAY_RULES = _rules(time(9, 0), time(12, 0)) + _rules(time(14, 0), time(18, 0))
# любой день недели 09:00–12:00
EVERYDAY_RULES = _rules(time(9, 0), time(12, 0), weekdays=range(7))

MONDAY = date(2026, 12, 7)
SATURDAY = date(2026, 12, 5)
NOW = datetime(2026, 12, 7, 8, 0, tzinfo=UTC)


def _slots(
    *,
    day: date = MONDAY,
    rules: list[Rule] | None = None,
    duration: int = 30,
    bookings: list[Span] | None = None,
    tz: ZoneInfo = ZoneInfo("UTC"),
    now: datetime = NOW,
    horizon_days: int = HORIZON_DAYS,
) -> list:
    return find_free_slots(
        day=day,
        rules=rules or WORKDAY_RULES,
        duration_minutes=duration,
        tz=tz,
        bookings=bookings or [],
        options=OPTIONS,
        now=now,
        horizon_days=horizon_days,
    )


def test_slots_start_at_the_beginning_of_the_workday() -> None:
    slots = _slots(rules=MORNING_RULES)
    assert slots[0].starts_at == datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
    assert slots[0].ends_at == datetime(2026, 12, 7, 9, 30, tzinfo=UTC)


def test_slots_never_run_past_the_workday() -> None:
    slots = _slots(rules=MORNING_RULES)
    assert slots[-1].starts_at == datetime(2026, 12, 7, 11, 30, tzinfo=UTC)
    assert all(slot.ends_at <= datetime(2026, 12, 7, 12, 0, tzinfo=UTC) for slot in slots)


def test_existing_booking_blocks_overlapping_slots() -> None:
    bookings = [
        Span(datetime(2026, 12, 7, 9, 0, tzinfo=UTC), datetime(2026, 12, 7, 9, 30, tzinfo=UTC))
    ]
    starts = [slot.starts_at for slot in _slots(rules=MORNING_RULES, bookings=bookings)]

    assert datetime(2026, 12, 7, 9, 0, tzinfo=UTC) not in starts
    assert datetime(2026, 12, 7, 9, 25, tzinfo=UTC) not in starts
    assert datetime(2026, 12, 7, 9, 30, tzinfo=UTC) in starts


def test_short_meeting_fits_into_a_small_gap() -> None:
    bookings = [
        Span(datetime(2026, 12, 7, 9, 0, tzinfo=UTC), datetime(2026, 12, 7, 9, 20, tzinfo=UTC)),
        Span(datetime(2026, 12, 7, 9, 40, tzinfo=UTC), datetime(2026, 12, 7, 10, 0, tzinfo=UTC)),
    ]
    starts = [
        slot.starts_at for slot in _slots(rules=MORNING_RULES, duration=15, bookings=bookings)
    ]

    # в окно 09:20–09:40 помещаются слоты 09:20 и 09:25, но уже не 09:30
    assert datetime(2026, 12, 7, 9, 25, tzinfo=UTC) in starts
    assert datetime(2026, 12, 7, 9, 30, tzinfo=UTC) not in starts


def test_lead_time_hides_slots_that_start_too_soon() -> None:
    slots = _slots(now=datetime(2026, 12, 7, 10, 0, tzinfo=UTC))
    assert slots[0].starts_at == datetime(2026, 12, 7, 10, 30, tzinfo=UTC)


def test_no_slots_when_the_day_is_over() -> None:
    assert _slots(now=datetime(2026, 12, 7, 23, 0, tzinfo=UTC)) == []


def test_no_slots_on_a_day_without_availability() -> None:
    assert _slots(day=SATURDAY) == []


def test_slots_stop_at_the_last_day_of_the_window() -> None:
    """Окно записи начинается сегодня включительно: 13-й день открыт, 14-й — нет."""
    # правила на все дни недели, чтобы граница не зависела от выходных
    assert _slots(day=MONDAY + timedelta(days=HORIZON_DAYS - 1), rules=EVERYDAY_RULES)
    assert _slots(day=MONDAY + timedelta(days=HORIZON_DAYS), rules=EVERYDAY_RULES) == []


def test_next_available_day_skips_the_weekend() -> None:
    assert next_available_day(SATURDAY, WORKDAY_RULES, horizon_days=HORIZON_DAYS) == MONDAY


def test_next_available_day_stops_at_the_edge_of_the_window() -> None:
    """Горизонт 14 — это смещения 0..13: за последним днём окна дня уже нет."""
    assert next_available_day(SATURDAY, MORNING_RULES, horizon_days=3) == MONDAY
    assert next_available_day(SATURDAY, MORNING_RULES, horizon_days=2) is None


def test_workday_is_resolved_in_the_owner_timezone() -> None:
    moscow = ZoneInfo("Europe/Moscow")
    windows = windows_for_day(MONDAY, MORNING_RULES, moscow)
    assert windows[0].starts_at.astimezone(moscow).strftime("%H:%M") == "09:00"
    assert windows[0].duration_minutes == 180
