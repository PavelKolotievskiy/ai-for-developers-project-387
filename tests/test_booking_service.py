"""Тесты сервисного слоя: расписание, создание записи, список предстоящих."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from app.config import get_settings
from app.services import (
    SlotUnavailableError,
    create_booking,
    ensure_slot_free,
    free_slots,
    get_event_type,
    load_rules,
    next_available_day,
    upcoming_bookings,
)


async def _first_free_slot(session, slug: str, *, today: date):
    settings = get_settings()
    event_type = await get_event_type(session, slug)
    assert event_type is not None

    # стартуем с завтрашнего дня: `today` — «сегодня» по фиксированному моменту тестов
    start = today
    for offset in range(1, settings.booking_horizon_days):
        day = start + timedelta(days=offset)
        slots = await free_slots(session, event_type, day)
        if slots:
            return event_type, day, slots
    raise AssertionError("Нет свободных слотов в Окне записи")


async def test_service_creates_a_booking_and_frees_the_slot(session, today: date) -> None:
    event_type, day, slots = await _first_free_slot(session, "meeting30", today=today)

    booking = await create_booking(
        session,
        event_type=event_type,
        starts_at=slots[0].starts_at,
        guest_name="  Мария Иванова  ",
        guest_email="  MARIA@example.com  ",
    )

    assert booking.id is not None
    assert booking.guest_name == "Мария Иванова"
    assert booking.guest_email == "maria@example.com"
    assert booking.ends_at - booking.starts_at == timedelta(minutes=30)

    remaining = await free_slots(session, event_type, day)
    assert slots[0].starts_at not in [slot.starts_at for slot in remaining]


async def test_service_rejects_a_taken_slot(session, today: date) -> None:
    event_type, _day, slots = await _first_free_slot(session, "meeting15", today=today)
    await create_booking(
        session,
        event_type=event_type,
        starts_at=slots[0].starts_at,
        guest_name="Первый",
        guest_email="first@example.com",
    )

    with pytest.raises(SlotUnavailableError):
        await create_booking(
            session,
            event_type=event_type,
            starts_at=slots[0].starts_at,
            guest_name="Второй",
            guest_email="second@example.com",
        )


async def test_service_rejects_a_slot_outside_the_offered_grid(session, today: date) -> None:
    event_type, _day, slots = await _first_free_slot(session, "meeting30", today=today)
    odd_time = slots[0].starts_at + timedelta(minutes=1)

    with pytest.raises(SlotUnavailableError):
        await ensure_slot_free(session, event_type, odd_time)


async def test_upcoming_bookings_are_sorted_and_limit_the_past(
    session, frozen_now: datetime, today: date
) -> None:
    event_type, _day, slots = await _first_free_slot(session, "meeting30", today=today)
    first_slot, last_slot = slots[0], slots[-1]

    second = await create_booking(
        session,
        event_type=event_type,
        starts_at=last_slot.starts_at,
        guest_name="Вторая",
        guest_email="second@example.com",
    )
    first = await create_booking(
        session,
        event_type=event_type,
        starts_at=first_slot.starts_at,
        guest_name="Первая",
        guest_email="first@example.com",
    )

    upcoming = await upcoming_bookings(session, moment=frozen_now)

    assert [booking.starts_at for booking in upcoming] == [first.starts_at, second.starts_at]
    assert {booking.event_type.slug for booking in upcoming} == {"meeting30"}


async def test_next_available_day_respects_availability_rules(session, today: date) -> None:
    settings = get_settings()
    day = next_available_day(
        today,
        await load_rules(session),
        horizon_days=settings.booking_horizon_days,
    )

    assert day is not None
    assert day.weekday() < 5
