"""Комментарий Гостя (тикет #11): необязателен, до 500 знаков, виден Владельцу и самому Гостю.

Шов один — HTTP-поток поверх ASGI-приложения (как в tests/test_owner_area.py): проверяем
код ответа и текст страницы, а не внутренние хелперы. Один тест идёт на сервисном шве,
потому что «поля нет» — это состояние данных, а не интерфейса.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from urllib.parse import parse_qs

import httpx

from app.services import create_booking, free_slots, get_event_type

SLOT_HREF_RE = re.compile(r'href="/book/confirm\?([^"]+)"')
ERRORS_BLOCK_RE = re.compile(r'<ul class="errors">(?P<body>.*?)</ul>', re.S)
LIST_ITEM_RE = re.compile(r"<li>(.*?)</li>", re.S)
ROW_RE = re.compile(r"<tr>.*?</tr>", re.S)

SECRET = "Секретная заметка о здоровье"
LONG_COMMENT = "к" * 500


async def _free_slot(client: httpx.AsyncClient, slug: str, *, today: date) -> dict[str, str]:
    """Пары выбранного Формата из первой ещё не занятой ссылки Свободного времени."""
    for offset in range(1, 14):
        day = (today + timedelta(days=offset)).isoformat()
        response = await client.get("/book/calendar", params={"event_type": slug, "date": day})
        assert response.status_code == 200
        match = SLOT_HREF_RE.search(response.text)
        if match:
            query = parse_qs(match.group(1))
            return {key: values[0] for key, values in query.items()}
    raise AssertionError("Не нашли свободное время в Окне записи")


async def _book(
    client: httpx.AsyncClient,
    slug: str,
    *,
    name: str,
    email: str,
    today: date,
    comment: str | None = None,
) -> httpx.Response:
    """Запись через гостевой поток; `comment` не передаём вовсе — это Запись без комментария."""
    slot = await _free_slot(client, slug, today=today)
    data = {
        "event_type": slot["event_type"],
        "starts_at": slot["starts_at"],
        "guest_name": name,
        "guest_email": email,
    }
    if comment is not None:
        data["guest_comment"] = comment
    return await client.post("/book", data=data)


def _error_messages(html: str) -> list[str]:
    """Сообщения из блока ошибок формы — того же блока, что сторожит tests/test_overlap_http.py."""
    block = ERRORS_BLOCK_RE.search(html)
    if block is None:
        return []
    return [item.strip() for item in LIST_ITEM_RE.findall(block.group("body")) if item.strip()]


def _row_of(html: str, needle: str) -> str:
    """Строка таблицы Владельца, в которой стоит `needle`."""
    for row in ROW_RE.findall(html):
        if needle in row:
            return row
    raise AssertionError(f"строки с {needle!r} в списке Владельца нет")


async def test_confirmation_page_offers_an_optional_comment_field(
    client: httpx.AsyncClient, today: date
) -> None:
    """На шаге подтверждения есть поле комментария: оно необязательное и ограничено 500 знаками."""
    slot = await _free_slot(client, "meeting30", today=today)
    page = (
        await client.get(
            "/book/confirm",
            params={"event_type": slot["event_type"], "starts_at": slot["starts_at"]},
        )
    ).text

    assert 'name="guest_comment"' in page
    assert "Комментарий (необязательно)" in page
    assert 'maxlength="500"' in page


async def test_booking_is_created_without_a_comment(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient, today: date
) -> None:
    """Комментарий необязателен: Запись без него создаётся и доходит до Владельца."""
    booked = await _book(
        client, "meeting15", name="Гость Без Комментария", email="quiet@example.com", today=today
    )

    assert booked.status_code == 200
    assert "Вы записаны" in booked.text
    assert "Гость Без Комментария" in booked.text
    # Комментария нет — и страница не притворяется, что он есть.
    assert "Ваш комментарий" not in booked.text

    agenda = await owner_client.get("/owner/bookings")
    assert agenda.status_code == 200
    row = _row_of(agenda.text, "Гость Без Комментария")
    assert "quiet@example.com" in row
    cells = re.findall(r"<td>(.*?)</td>", row, re.S)
    # Колонка комментария не выдумывает текст: у Записи без комментария там прочерк.
    assert cells[-1].strip() == "—", row


async def _first_free_start(session, event_type, today: date):
    """Первое свободное начало: после занятого времени сервис его больше не отдаёт."""
    for offset in range(1, 14):
        slots = await free_slots(session, event_type, today + timedelta(days=offset))
        if slots:
            return slots[0].starts_at
    raise AssertionError("В Окне записи не осталось свободных начал")


async def test_service_creates_a_booking_with_no_comment_or_a_stripped_one(
    session, today: date
) -> None:
    """Сервисный шов: «не оставил», «пустая строка» и текст с пробелами вокруг."""
    event_type = await get_event_type(session, "meeting15")
    assert event_type is not None

    silent = await create_booking(
        session,
        event_type=event_type,
        starts_at=await _first_free_start(session, event_type, today),
        guest_name="Без комментария",
        guest_email="silent@example.com",
    )
    blank = await create_booking(
        session,
        event_type=event_type,
        starts_at=await _first_free_start(session, event_type, today),
        guest_name="Пустая строка",
        guest_email="blank@example.com",
        guest_comment="   ",
    )
    talkative = await create_booking(
        session,
        event_type=event_type,
        starts_at=await _first_free_start(session, event_type, today),
        guest_name="С текстом",
        guest_email="talkative@example.com",
        guest_comment="  О вопросе курса  ",
    )

    assert silent.guest_comment is None
    assert blank.guest_comment is None
    assert talkative.guest_comment == "О вопросе курса"


async def test_guest_sees_their_own_comment_on_the_personal_link(
    client: httpx.AsyncClient, today: date
) -> None:
    """Личная ссылка Записи возвращает Гостю его собственный комментарий."""
    booked = await _book(
        client,
        "meeting30",
        name="Гость С Комментарием",
        email="mine@example.com",
        today=today,
        comment="Хочу обсудить план курса",
    )

    assert booked.status_code == 200
    assert "Ваш комментарий: Хочу обсудить план курса" in booked.text

    personal = await client.get(booked.url)

    assert personal.status_code == 200
    assert "Хочу обсудить план курса" in personal.text


async def test_owner_sees_the_comment_next_to_the_guest_contacts(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient, today: date
) -> None:
    """Комментарий Гостя стоит в строке повестки рядом с именем, email, Форматом и длительностью."""
    await _book(
        client,
        "meeting30",
        name="Иван Смирнов",
        email="ivan@example.com",
        today=today,
        comment="Про сроки проекта",
    )

    agenda = await owner_client.get("/owner/bookings")

    assert agenda.status_code == 200
    assert "Комментарий" in agenda.text
    row = _row_of(agenda.text, "Иван Смирнов")
    assert "Про сроки проекта" in row
    assert "ivan@example.com" in row
    assert "Звонок на 30 минут" in row
    assert "30 мин" in row


async def test_foreign_comment_is_absent_from_the_open_pages(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient, today: date
) -> None:
    """Чужого комментария нет ни на главной, ни в календаре, ни в чужой личной ссылке."""
    await _book(
        client,
        "meeting30",
        name="Первый Гость",
        email="first@example.com",
        today=today,
        comment=SECRET,
    )
    other = await _book(
        client, "meeting15", name="Второй Гость", email="second@example.com", today=today
    )
    slot = await _free_slot(client, "meeting15", today=today)

    open_pages = [
        (await client.get("/")).text,
        (await client.get("/book")).text,
        (await client.get("/book/calendar", params={"event_type": "meeting30"})).text,
        (await client.get("/book/calendar", params={"event_type": "meeting15"})).text,
        (
            await client.get(
                "/book/confirm",
                params={"event_type": slot["event_type"], "starts_at": slot["starts_at"]},
            )
        ).text,
        other.text,
    ]

    for text in open_pages:
        assert SECRET not in text, "чужой комментарий появился в открытой части сервиса"
    assert SECRET not in (await client.get("/events")).text

    # Тот же комментарий доходит до закрытого раздела — проверка не пустая.
    agenda = await owner_client.get("/owner/bookings")
    assert SECRET in agenda.text


async def test_comment_too_long_is_rejected_with_the_field_name(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient, today: date
) -> None:
    """501 знак — ошибка проверки с именем поля; 500 знаков Гость оставить может."""
    slot = await _free_slot(client, "meeting15", today=today)

    refusal = await client.post(
        "/book",
        data={
            **slot,
            "guest_name": "Длинный Гость",
            "guest_email": "long@example.com",
            "guest_comment": LONG_COMMENT + "х",
        },
    )

    assert refusal.status_code == 422
    messages = _error_messages(refusal.text)
    assert messages, "Гость не увидел сообщения об ошибке"
    # Ошибка называет поле, чтобы Гость понял, что править (текст сообщения — забота формы).
    assert any(message.startswith("Комментарий") for message in messages), messages
    # Отклонённая попытка не оставила Записи.
    agenda = await owner_client.get("/owner/bookings")
    assert "Длинный Гость" not in agenda.text

    accepted = await client.post(
        "/book",
        data={
            **slot,
            "guest_name": "Гость На Пределе",
            "guest_email": "exact@example.com",
            "guest_comment": LONG_COMMENT,
        },
    )

    assert accepted.status_code == 200
    assert LONG_COMMENT in accepted.text
