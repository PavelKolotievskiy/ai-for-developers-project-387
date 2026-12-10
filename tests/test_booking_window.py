"""Границы Окна записи: 14 календарных дней Владельца, сегодняшний день включительно."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import delete

from app.config import get_settings
from app.models import AvailabilityRule, Booking
from app.services import free_slots, get_event_type, list_event_types, nearest_free_time
from app.time_utils import date_local, to_local

SLOT_LINK_RE = re.compile(r'href="(/book/confirm\?[^"]+)"')

# Середина Окна доступности буднего дня: у «сегодня» гарантированно есть старты,
# и запас в 30 минут отнимает у дня часть сетки, а не весь день.
WORKDAY_MIDMORNING = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)  # четверг


async def _owner_available_every_day(session) -> None:
    """Границы окна не должны зависеть от того, какой день недели оказался сегодня."""
    await session.execute(delete(AvailabilityRule))
    for weekday in range(7):
        session.add(AvailabilityRule(weekday=weekday, starts_at=time(9, 0), ends_at=time(18, 0)))
        await session.flush()
    await session.commit()


async def test_free_time_ends_on_the_last_day_of_the_booking_window(session, today: date) -> None:
    """Окно записи — сегодняшний день и 13 следующих: на 14-й день времени уже нет."""
    settings = get_settings()
    await _owner_available_every_day(session)
    event_type = await get_event_type(session, "meeting30")
    assert event_type is not None

    last_day = today + timedelta(days=settings.booking_horizon_days - 1)

    assert await free_slots(session, event_type, last_day)
    assert await free_slots(session, event_type, last_day + timedelta(days=1)) == []


async def test_lead_time_only_shortens_today(session, clock_at) -> None:
    """Запас времени отнимает ближайшие старты сегодня, но не трогает следующие дни окна."""
    settings = get_settings()
    await _owner_available_every_day(session)
    event_type = await get_event_type(session, "meeting15")
    assert event_type is not None

    # Момент зафиксирован явным блоком, а не почерпнут из часов запуска: иначе вечером или
    # в выходной «сегодня» не имело бы ни одного старта и проверка падала бы пустым списком.
    with clock_at(WORKDAY_MIDMORNING) as moment:
        today = date_local(moment, settings.timezone)

        slots = await free_slots(session, event_type, today)
        assert slots, "даже сегодня должны оставаться старты с учётом запаса"
        # 09:00–10:25 съедены запасом: первый доступный старт ровно через 30 минут.
        first_start = to_local(slots[0].starts_at, settings.timezone)
        assert first_start == moment + timedelta(minutes=settings.slot_lead_minutes)
        assert first_start.time() == time(10, 30)
        for slot in slots:
            local_start = to_local(slot.starts_at, settings.timezone)
            assert local_start >= moment + timedelta(minutes=settings.slot_lead_minutes)

        tomorrow = await free_slots(session, event_type, today + timedelta(days=1))
        assert to_local(tomorrow[0].starts_at, settings.timezone).time() == time(9, 0)


async def test_last_day_of_the_window_holds_the_whole_call(session, today: date) -> None:
    """В последний день окна Звонок целиком умещается в Окно доступности (до 18:00)."""
    settings = get_settings()
    await _owner_available_every_day(session)
    event_type = await get_event_type(session, "meeting30")
    assert event_type is not None

    last_day = today + timedelta(days=settings.booking_horizon_days - 1)
    slots = await free_slots(session, event_type, last_day)
    assert slots

    local_ends = [to_local(slot.ends_at, settings.timezone) for slot in slots]
    assert max(local_ends).time() == time(18, 0)
    assert all(to_local(slot.starts_at, settings.timezone).time() <= time(17, 30) for slot in slots)


async def test_calendar_names_the_nearest_open_day_for_a_past_date(
    session, client, today: date
) -> None:
    """Прошедшая дата: переносим на ближайший подходящий день окна и называем его."""
    # приём только в один день недели — завтрашний: он всегда впереди сегодняшнего,
    # поэтому ближайший открытый день не зависит от того, какой день зафиксирован.
    open_weekday = (today.weekday() + 1) % 7
    await session.execute(delete(AvailabilityRule))
    session.add(AvailabilityRule(weekday=open_weekday, starts_at=time(9, 0), ends_at=time(18, 0)))
    await session.commit()
    nearest_open_day = today + timedelta(days=1)

    response = await client.get(
        "/book/calendar", params={"event_type": "meeting15", "date": "2000-01-01"}
    )

    assert response.status_code == 200
    assert "дата уже прошла" in response.text
    assert nearest_open_day.isoformat() in response.text
    assert SLOT_LINK_RE.search(response.text)


async def test_calendar_offers_time_on_the_last_day_of_the_window(
    session, client, today: date
) -> None:
    """Последний день окна (13-й от сегодня) календарь предлагает как обычно."""
    settings = get_settings()
    await _owner_available_every_day(session)
    last_day = today + timedelta(days=settings.booking_horizon_days - 1)

    response = await client.get(
        "/book/calendar", params={"event_type": "meeting15", "date": last_day.isoformat()}
    )

    assert response.status_code == 200
    assert SLOT_LINK_RE.search(response.text)


async def test_calendar_names_the_booking_window_for_a_date_beyond_it(
    session, client, today: date
) -> None:
    """Дата за окном отклоняется фразой про окно записи, а не молча подменяется."""
    settings = get_settings()
    await _owner_available_every_day(session)
    last_day = today + timedelta(days=settings.booking_horizon_days - 1)
    beyond = today + timedelta(days=settings.booking_horizon_days)

    response = await client.get(
        "/book/calendar", params={"event_type": "meeting15", "date": beyond.isoformat()}
    )

    assert response.status_code == 200
    assert "окно записи" in response.text.lower()
    assert beyond.isoformat() in response.text
    assert f'max="{last_day}"' in response.text
    assert not SLOT_LINK_RE.search(response.text)


async def test_calendar_names_the_nearest_open_day_when_a_day_is_empty(client, today: date) -> None:
    """Выходной: календарь говорит об этом прямо и называет ближайший открытый день."""
    days_to_saturday = (5 - today.weekday()) % 7 or 7
    saturday = today + timedelta(days=days_to_saturday)
    next_open_day = saturday + timedelta(days=2)  # понедельник по часам по умолчанию

    response = await client.get(
        "/book/calendar", params={"event_type": "meeting15", "date": saturday.isoformat()}
    )

    assert response.status_code == 200
    assert not SLOT_LINK_RE.search(response.text)
    assert next_open_day.isoformat() in response.text


async def test_nearest_moment_search_follows_the_configured_window(session, monkeypatch) -> None:
    """Границу поиска ближайшего момента задаёт настройка окна записи, а не своё число."""
    settings = get_settings()
    event_type = await get_event_type(session, "meeting15")
    assert event_type is not None

    # приём только по средам, и ближайшие две среды заняты целиком
    await session.execute(delete(AvailabilityRule))
    session.add(AvailabilityRule(weekday=2, starts_at=time(9, 0), ends_at=time(18, 0)))
    await session.commit()
    base = datetime(2026, 12, 7, tzinfo=UTC)  # понедельник
    for offset in (2, 9):  # среды 09.12 и 16.12
        day = base + timedelta(days=offset)
        session.add(
            Booking(
                event_type_id=event_type.id,
                starts_at=datetime.combine(day.date(), time(9, 0), tzinfo=UTC),
                ends_at=datetime.combine(day.date(), time(18, 0), tzinfo=UTC),
                guest_name="Занято",
                guest_email="busy@example.com",
            )
        )
    await session.commit()

    event_types = await list_event_types(session)
    moment = base + timedelta(hours=8)

    # следующий открытый день — среда 23.12: на 16 дней вперёд
    monkeypatch.setattr(settings, "booking_horizon_days", 17)
    found = await nearest_free_time(session, event_types, moment=moment)
    assert found is not None
    assert found.day == "2026-12-23"

    monkeypatch.setattr(settings, "booking_horizon_days", 14)
    assert await nearest_free_time(session, event_types, moment=moment) is None
