"""Защита от пересечений подтверждённых записей на уровне PostgreSQL.

Ограничение `bookings_no_overlap` (EXCLUDE USING gist) создаёт миграция Alembic,
поэтому тесты имеют смысл только на PostgreSQL со схемой из миграций:

    docker compose up -d db
    alembic upgrade head
    TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/call_calendar pytest

У ограничения нет ключа по Формату звонка: интервалы записей разных Форматов тоже
не пересекаются. Без PostgreSQL проверки пропускаются фикстурой `require_postgres`,
их выполняет CI-джоба с PostgreSQL.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import STATUS_CANCELLED, STATUS_CONFIRMED

CONSTRAINT_NAME = "bookings_no_overlap"

INSERT_BOOKING = text(
    """
    INSERT INTO bookings (id, event_type_id, starts_at, ends_at, guest_name, guest_email, status)
    VALUES (:id, :event_type_id, :starts_at, :ends_at, :guest_name, :guest_email, :status)
    """
)


async def _format_id(session, slug: str) -> int:
    event_type_id = await session.scalar(
        text("SELECT id FROM event_types WHERE slug = :slug"), {"slug": slug}
    )
    assert event_type_id is not None, f"справочник не заполнен: {slug}"
    return event_type_id


async def _insert(
    session,
    *,
    event_type_id: int,
    starts_at: dt.datetime,
    minutes: int,
    status: str,
    email: str,
) -> None:
    await session.execute(
        INSERT_BOOKING,
        {
            "id": uuid.uuid4(),
            "event_type_id": event_type_id,
            "starts_at": starts_at,
            "ends_at": starts_at + dt.timedelta(minutes=minutes),
            "guest_name": "Гость",
            "guest_email": email,
            "status": status,
        },
    )
    await session.commit()


async def _add_format(session, *, slug: str, label: str, duration_minutes: int) -> int:
    """Формат для проверки. Интервал Записи — собственное значение строки, поэтому
    длительность строки задаём явно, а Формат нужен лишь как ссылка в bookings."""
    await session.execute(
        text(
            "INSERT INTO event_types (slug, label, duration_minutes) "
            "VALUES (:slug, :label, :duration_minutes)"
        ),
        {"slug": slug, "label": label, "duration_minutes": duration_minutes},
    )
    await session.commit()
    return await _format_id(session, slug)


async def _require_guard(session) -> None:
    has_guard = await session.scalar(
        text("SELECT 1 FROM pg_constraint WHERE conname = :name"), {"name": CONSTRAINT_NAME}
    )
    if not has_guard:
        pytest.skip("схема поднята без миграций: примените alembic upgrade head")


async def test_confirmed_bookings_cannot_overlap(session, require_postgres) -> None:
    """Две подтверждённые записи в одно время — гонка двух пользователей: Postgres её не даст."""
    await _require_guard(session)
    event_type_id = await _format_id(session, "meeting15")
    starts = dt.datetime(2026, 12, 3, 10, 0, tzinfo=dt.UTC)

    await _insert(
        session,
        event_type_id=event_type_id,
        starts_at=starts,
        minutes=15,
        status=STATUS_CONFIRMED,
        email="first@example.com",
    )

    with pytest.raises(IntegrityError, match=CONSTRAINT_NAME):
        await _insert(
            session,
            event_type_id=event_type_id,
            starts_at=starts + dt.timedelta(minutes=5),
            minutes=15,
            status=STATUS_CONFIRMED,
            email="second@example.com",
        )

    await session.rollback()


async def test_cancelled_bookings_do_not_block_a_slot(session, require_postgres) -> None:
    """Ограничение действует только на статус confirmed: отменённая запись слот не занимает."""
    await _require_guard(session)
    event_type_id = await _format_id(session, "meeting15")
    starts = dt.datetime(2026, 12, 3, 10, 0, tzinfo=dt.UTC)

    await _insert(
        session,
        event_type_id=event_type_id,
        starts_at=starts,
        minutes=15,
        status=STATUS_CANCELLED,
        email="cancelled@example.com",
    )
    await _insert(
        session,
        event_type_id=event_type_id,
        starts_at=starts,
        minutes=15,
        status=STATUS_CONFIRMED,
        email="confirmed@example.com",
    )

    confirmed = await session.scalar(
        text("SELECT count(*) FROM bookings WHERE status = :status"), {"status": STATUS_CONFIRMED}
    )
    assert confirmed == 1


async def test_bookings_of_different_formats_cannot_overlap(session, require_postgres) -> None:
    """Гонка двух Гостей разных Форматов: у ограничения нет ключа по Формату.

    Подтверждённая Запись 10:00–11:00 одного Формата отклоняет 10:30–11:00 другого.
    """
    await _require_guard(session)
    long_format = await _add_format(
        session, slug="guard60", label="Часовой звонок", duration_minutes=60
    )
    short_format = await _format_id(session, "meeting30")
    assert long_format != short_format, "нужны два разных Формата"
    starts = dt.datetime(2026, 12, 3, 10, 0, tzinfo=dt.UTC)

    await _insert(
        session,
        event_type_id=long_format,
        starts_at=starts,
        minutes=60,
        status=STATUS_CONFIRMED,
        email="first@example.com",
    )

    with pytest.raises(IntegrityError, match=CONSTRAINT_NAME):
        await _insert(
            session,
            event_type_id=short_format,
            starts_at=starts + dt.timedelta(minutes=30),
            minutes=30,
            status=STATUS_CONFIRMED,
            email="second@example.com",
        )

    await session.rollback()


async def test_adjacent_booking_of_another_format_is_allowed(session, require_postgres) -> None:
    """Интервал полуоткрыт: занято до 11:00, и с 11:00 другой Формат стартует свободно.

    Без ограничения базы эта проверка прошла бы молча, поэтому ей предшествует
    _require_guard: она подтверждает, что bookings_no_overlap в схеме действительно есть.
    """
    await _require_guard(session)
    long_format = await _add_format(
        session, slug="guard60", label="Часовой звонок", duration_minutes=60
    )
    short_format = await _format_id(session, "meeting15")
    starts = dt.datetime(2026, 12, 3, 10, 0, tzinfo=dt.UTC)
    adjacent_start = starts + dt.timedelta(hours=1)

    await _insert(
        session,
        event_type_id=long_format,
        starts_at=starts,
        minutes=60,
        status=STATUS_CONFIRMED,
        email="first@example.com",
    )
    await _insert(
        session,
        event_type_id=short_format,
        starts_at=adjacent_start,
        minutes=15,
        status=STATUS_CONFIRMED,
        email="second@example.com",
    )

    rows = await session.execute(text("SELECT starts_at, ends_at FROM bookings ORDER BY starts_at"))
    spans = [(row.starts_at.astimezone(dt.UTC), row.ends_at.astimezone(dt.UTC)) for row in rows]
    assert spans == [
        (starts, adjacent_start),
        (adjacent_start, adjacent_start + dt.timedelta(minutes=15)),
    ]
