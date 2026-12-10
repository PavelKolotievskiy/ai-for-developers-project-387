"""Тесты описания доступного времени: свёртка окон и ближайший свободный момент."""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import delete

from app.config import get_settings
from app.models import AvailabilityRule
from app.services.availability import nearest_free_time, summarize_rules
from app.services.bookings import list_event_types
from app.services.slots import Rule


def test_identical_hours_on_five_weekdays_collapse_into_one_window() -> None:
    rules = [Rule(weekday, time(9, 0), time(12, 0)) for weekday in range(5)] + [
        Rule(weekday, time(14, 0), time(18, 0)) for weekday in range(5)
    ]

    assert [(window.days, window.label) for window in summarize_rules(rules)] == [
        ("пн–пт", "09:00–12:00"),
        ("пн–пт", "14:00–18:00"),
    ]


def test_windows_of_one_day_are_sorted_by_time() -> None:
    rules = [Rule(0, time(14, 0), time(18, 0)), Rule(0, time(9, 0), time(12, 0))]

    assert [(window.days, window.label) for window in summarize_rules(rules)] == [
        ("пн", "09:00–12:00"),
        ("пн", "14:00–18:00"),
    ]


def test_scattered_weekdays_are_listed_one_by_one() -> None:
    rules = [
        Rule(0, time(9, 0), time(12, 0)),
        Rule(2, time(9, 0), time(12, 0)),
        Rule(4, time(9, 0), time(12, 0)),
    ]

    assert [window.days for window in summarize_rules(rules)] == ["пн, ср, пт"]


def test_a_two_day_run_is_named_as_a_range() -> None:
    rules = [Rule(5, time(10, 0), time(13, 0)), Rule(6, time(10, 0), time(13, 0))]

    assert [window.days for window in summarize_rules(rules)] == ["сб–вс"]


def test_without_rules_there_is_nothing_to_show() -> None:
    assert summarize_rules([]) == []


async def test_nearest_free_time_offers_a_moment_outside_the_lead_time(
    session, frozen_now: datetime
) -> None:
    settings = get_settings()
    moment = await nearest_free_time(session, await list_event_types(session))

    assert moment is not None
    # Отсчёт от фиксированного «сейчас» тестов, а не от часов запуска прогона.
    assert moment.slot.starts_at >= frozen_now + timedelta(minutes=settings.slot_lead_minutes)
    assert moment.slot.starts_at < moment.slot.ends_at


async def test_nearest_free_time_prefers_the_shorter_format_of_the_same_moment(session) -> None:
    moment = await nearest_free_time(session, await list_event_types(session))

    assert moment is not None
    assert moment.event_type.duration_minutes == 15


async def test_nearest_free_time_returns_nothing_without_availability(session) -> None:
    await session.execute(delete(AvailabilityRule))
    await session.commit()

    assert await nearest_free_time(session, await list_event_types(session)) is None
