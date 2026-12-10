"""Подпись Записи и личная ссылка (тикет #17, пункты 8 и 9).

Подпись Записи (`bookings.format_label`) — снимок названия Формата на момент создания:
правка справочника не переписывает уже сделанные Звонки. Проверяются оба шва:

* сервис: `create_booking` пишет снимок, правка Формата его не трогает, колонка
  необязательна для строк без снимка;
* HTTP: страница «Вы записаны» печатает личную ссылку текстом и делает её ссылкой,
  личный адрес и agenda Владельца после правки Формата показывают прежнюю подпись,
  а Запись без снимка не подставляет живое название справочника.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

import httpx

from app.config import get_settings
from app.models import STATUS_CONFIRMED, Booking
from app.services import create_booking, free_slots, get_event_type, update_event_type

CONFIRM_LINK_RE = re.compile(r'href="(/book/confirm\?[^"]+)"')
PERSONAL_ANCHOR_RE = re.compile(r'<a href="(/book/[^"]+)">\s*([^\s"]+)\s*</a>')

RENAMED = {
    "label": "Формат после правки",
    "description": "Описание правки: смотрим на код спокойно.",
    "duration_minutes": "15",
}


async def _book_meeting15(
    client: httpx.AsyncClient, today: date, *, name: str, email: str
) -> httpx.Response:
    """Запись на ближайший завтрашний свободный слот: ответ — страница «Вы записаны»."""
    calendar = await client.get(
        "/book/calendar", params={"event_type": "meeting15", "date": (today + timedelta(days=1))}
    )
    link = CONFIRM_LINK_RE.search(calendar.text)
    assert link is not None, "завтрашний день обязан предлагать свободное время"
    query = parse_qs(urlparse(link.group(1)).query)
    return await client.post(
        "/book",
        data={
            "event_type": query["event_type"][0],
            "starts_at": query["starts_at"][0],
            "guest_name": name,
            "guest_email": email,
        },
    )


async def _first_free_slot(session, slug: str, *, today: date):
    """Первый свободный слот ближайшего будущего дня Окна записи."""
    settings = get_settings()
    event_type = await get_event_type(session, slug)
    assert event_type is not None
    for offset in range(1, settings.booking_horizon_days):
        slots = await free_slots(session, event_type, today + timedelta(days=offset))
        if slots:
            return event_type, slots[0]
    raise AssertionError("Нет свободных слотов в Окне записи")


# --- Сервисный шов: снимок и необязательность колонки --------------------------


async def test_create_booking_snapshots_the_format_label(session, today: date) -> None:
    event_type, slot = await _first_free_slot(session, "meeting15", today=today)

    booking = await create_booking(
        session,
        event_type=event_type,
        starts_at=slot.starts_at,
        guest_name="Снимок Имени",
        guest_email="snapshot@example.com",
    )

    assert booking.format_label == "Звонок на 15 минут"

    await update_event_type(
        session,
        event_type,
        label=RENAMED["label"],
        description=RENAMED["description"],
        duration_minutes=int(RENAMED["duration_minutes"]),
    )
    await session.refresh(booking)
    # Правка справочника не переписывает сделанный Звонок.
    assert booking.format_label == "Звонок на 15 минут"


async def test_format_label_is_optional_for_rows_without_a_snapshot(session, today: date) -> None:
    """Сырая строка без снимка живёт: колонка необязательна (миграция 0005 обратима)."""
    event_type, slot = await _first_free_slot(session, "meeting15", today=today)
    booking = Booking(
        event_type_id=event_type.id,
        starts_at=slot.starts_at,
        ends_at=slot.ends_at,
        guest_name="Строка без снимка",
        guest_email="raw@example.com",
        status=STATUS_CONFIRMED,
    )
    session.add(booking)
    await session.commit()
    await session.refresh(booking)

    assert booking.format_label is None


# --- HTTP-шов: личная ссылка и непереписываемая подпись ------------------------


async def test_success_page_prints_the_personal_link(
    client: httpx.AsyncClient, today: date
) -> None:
    """Пункт 8: ссылка на Запись напечатана текстом и она же — настоящая ссылка."""
    response = await _book_meeting15(
        client, today, name="Владелец Ссылки", email="link@example.com"
    )

    assert response.status_code == 200
    # Адрес после 303-редиректа — личная ссылка Записи: /book/<id>.
    booking_link = response.url.path
    anchors = PERSONAL_ANCHOR_RE.findall(response.text)
    assert anchors, "на странице нет ссылки-анкора на Запись"
    assert all(href == booking_link and text == booking_link for href, text in anchors), anchors

    reopened = await client.get(booking_link)
    assert reopened.status_code == 200
    assert "Вы записаны" in reopened.text


async def test_renamed_format_keeps_the_booking_label(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient, today: date
) -> None:
    """Пункт 9: после правки Формата Запись показывает свою прежнюю подпись."""
    booked = await _book_meeting15(client, today, name="Снимок Витрины", email="kept@example.com")
    assert "Звонок на 15 минут" in booked.text
    booking_path = booked.url.path

    renamed = await owner_client.post(
        "/owner/formats/meeting15", data=RENAMED, follow_redirects=False
    )
    assert renamed.status_code == 303

    personal = await client.get(booking_path)
    assert personal.status_code == 200
    assert "Звонок на 15 минут" in personal.text
    assert "Формат после правки" not in personal.text

    agenda = (await owner_client.get("/owner/bookings")).text
    assert "Снимок Витрины" in agenda
    assert "Звонок на 15 минут" in agenda
    assert "Формат после правки" not in agenda

    # Справочник переменился для будущих записей: витрина показывает новое название.
    showcase = (await client.get("/book")).text
    assert "Формат после правки" in showcase


async def test_booking_without_snapshot_never_shows_the_live_format_name(
    client: httpx.AsyncClient,
    owner_client: httpx.AsyncClient,
    session,
    today: date,
) -> None:
    """Показ зависит только от снимка: сырая строка без него остаётся без названия.

    Колонка `format_label` необязательна, поэтому Запись без снимка может существовать
    (так вставляют сырые строки существующие тесты). Страницы Гостя и Владельца обязаны
    не падать и не подставлять живое название Формата из справочника — ровно ту связь,
    от которой уходили в AC2 тикета #13.
    """
    event_type, slot = await _first_free_slot(session, "meeting15", today=today)
    booking = Booking(
        event_type_id=event_type.id,
        starts_at=slot.starts_at,
        ends_at=slot.ends_at,
        guest_name="Строка без подписи",
        guest_email="no-snapshot@example.com",
        status=STATUS_CONFIRMED,
    )
    session.add(booking)
    await session.commit()
    assert booking.format_label is None

    personal = await client.get(f"/book/{booking.id}")

    assert personal.status_code == 200
    assert "Вы записаны" in personal.text
    assert "Строка без подписи" in personal.text
    # Живое название справочника на страницу не попадает: фолбэка на него нет.
    assert "Звонок на 15 минут" not in personal.text

    agenda = (await owner_client.get("/owner/bookings")).text
    assert "Строка без подписи" in agenda
    assert "Звонок на 15 минут" not in agenda
