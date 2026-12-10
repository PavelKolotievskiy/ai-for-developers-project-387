"""Сквозные тесты сценария записи (HTTP-слой + сервисы)."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx

import app

SLOT_LINK_RE = re.compile(r'href="(/book/confirm\?[^"]+)"')


async def _bookable_slot(client: httpx.AsyncClient, slug: str, *, today: date) -> dict[str, str]:
    """Находит первый доступный слот внутри Окна записи, пропустив сегодня.

    `today` — «сегодня» по фиксированному моменту тестов (`today` из conftest), а не по
    настоящим часам: иначе прогон вечером или в выходной остался бы без единого слота.
    """
    for offset in range(1, 14):
        day = (today + timedelta(days=offset)).isoformat()
        response = await client.get("/book/calendar", params={"event_type": slug, "date": day})
        assert response.status_code == 200
        match = SLOT_LINK_RE.search(response.text)
        if match:
            query = parse_qs(urlparse(match.group(1)).query)
            return {key: values[0] for key, values in query.items()}
    raise AssertionError("Не нашли свободный слот в Окне записи")


async def _book(
    client: httpx.AsyncClient, slug: str, *, name: str, email: str, today: date
) -> httpx.Response:
    slot = await _bookable_slot(client, slug, today=today)
    return await client.post(
        "/book",
        data={
            "event_type": slot["event_type"],
            "starts_at": slot["starts_at"],
            "guest_name": name,
            "guest_email": email,
        },
    )


async def test_landing_page_describes_the_service(client: httpx.AsyncClient) -> None:
    response = await client.get("/")

    assert response.status_code == 200
    assert "Календарь звонков" in response.text
    assert 'href="/book"' in response.text


async def test_landing_page_shows_the_nearest_free_time(client: httpx.AsyncClient) -> None:
    response = await client.get("/")

    assert response.status_code == 200
    assert "Ближайшее свободное время" in response.text
    # Ссылка ведёт на шаг 2 с уже выбранным форматом и датой.
    assert "event_type=meeting" in response.text
    assert "date=" in response.text


async def test_landing_page_lists_availability_windows(client: httpx.AsyncClient) -> None:
    response = await client.get("/")

    assert response.status_code == 200
    assert "пн–пт" in response.text
    assert "09:00–12:00" in response.text
    assert "14:00–18:00" in response.text


async def test_landing_page_hides_other_guests_bookings(
    client: httpx.AsyncClient, today: date
) -> None:
    await _book(client, "meeting15", name="Олег Скрытый", email="oleg@example.com", today=today)

    response = await client.get("/")

    assert response.status_code == 200
    assert "Олег Скрытый" not in response.text
    assert 'class="upcoming"' not in response.text


async def test_visitor_pages_drop_the_retired_vocabulary(
    client: httpx.AsyncClient, today: date, guest_vocabulary: Callable[[str], None]
) -> None:
    calendar = await client.get("/book/calendar", params={"event_type": "meeting15"})
    booked = await _book(
        client, "meeting15", name="Гость Витрина", email="visitor@example.com", today=today
    )
    slot = await _bookable_slot(client, "meeting30", today=today)
    confirm = await client.get(
        "/book/confirm", params={"event_type": slot["event_type"], "starts_at": slot["starts_at"]}
    )
    personal = await client.get("/book/11111111-1111-1111-1111-111111111111")

    pages = [
        (await client.get("/")).text,
        (await client.get("/book")).text,
        calendar.text,
        confirm.text,
        booked.text,
        personal.text,
    ]

    for text in pages:
        guest_vocabulary(text)


async def test_guest_pages_do_not_link_to_the_bookings_list(
    client: httpx.AsyncClient, today: date
) -> None:
    """Открытая часть потеряла ссылку на список Записей: её больше нет нигде (ADR-0002)."""
    booked = await _book(
        client, "meeting30", name="Гость Без Списка", email="nosuchlist@example.com", today=today
    )

    pages = [
        (await client.get("/")).text,
        (await client.get("/book")).text,
        (await client.get("/book/calendar", params={"event_type": "meeting30"})).text,
        booked.text,
    ]

    for text in pages:
        assert 'href="/events"' not in text
        assert 'href="/owner' not in text
        assert "Ближайшие записи" not in text

    response = await client.get("/events")
    assert response.status_code == 404


async def test_type_page_lists_both_formats(client: httpx.AsyncClient) -> None:
    response = await client.get("/book")

    assert response.status_code == 200
    assert "15" in response.text
    assert "30" in response.text


async def test_calendar_rejects_unknown_event_type(client: httpx.AsyncClient) -> None:
    response = await client.get("/book/calendar", params={"event_type": "no-such-type"})

    assert response.status_code == 404
    assert "Неизвестный формат звонка" in response.text


async def test_calendar_warns_about_a_past_date(client: httpx.AsyncClient) -> None:
    response = await client.get(
        "/book/calendar", params={"event_type": "meeting30", "date": "2000-01-01"}
    )

    assert response.status_code == 200
    assert "дата уже прошла" in response.text


async def test_confirm_page_rejects_a_time_outside_the_grid(
    client: httpx.AsyncClient, today: date
) -> None:
    slot = await _bookable_slot(client, "meeting30", today=today)
    shifted = datetime.fromisoformat(slot["starts_at"]) + timedelta(minutes=1)

    response = await client.get(
        "/book/confirm", params={"event_type": slot["event_type"], "starts_at": shifted.isoformat()}
    )

    assert response.status_code == 409
    assert "не удалось занять" in response.text
    assert "Другое свободное время этого дня" in response.text


async def test_full_booking_flow(client: httpx.AsyncClient, today: date) -> None:
    type_page = await client.get("/book")
    assert type_page.status_code == 200

    calendar_page = await client.get("/book/calendar", params={"event_type": "meeting15"})
    assert calendar_page.status_code == 200

    response = await _book(
        client, "meeting15", name="Анна Петрова", email="anna@example.com", today=today
    )

    assert response.status_code == 200
    assert "Вы записаны" in response.text
    assert "Анна Петрова" in response.text
    assert "anna@example.com" in response.text


async def test_other_guest_bookings_moved_to_the_owner_area(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient, today: date
) -> None:
    """Список Записей ушёл в раздел Владельца: наружу он больше не отдаётся (ADR-0002)."""
    await _book(client, "meeting30", name="Иван Смирнов", email="ivan@example.com", today=today)

    assert (await client.get("/events")).status_code == 404
    guest_pages = [
        (await client.get("/")).text,
        (await client.get("/book")).text,
        (await client.get("/book/calendar", params={"event_type": "meeting30"})).text,
    ]
    for text in guest_pages:
        assert "Иван Смирнов" not in text
        assert "ivan@example.com" not in text

    agenda = await owner_client.get("/owner/bookings")

    assert agenda.status_code == 200
    assert "Иван Смирнов" in agenda.text
    assert "ivan@example.com" in agenda.text


async def test_same_slot_cannot_be_booked_twice(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient, today: date
) -> None:
    slot = await _bookable_slot(client, "meeting30", today=today)
    first = await client.post(
        "/book",
        data={**slot, "guest_name": "Первый гость", "guest_email": "first@example.com"},
    )
    assert first.status_code == 200

    second = await client.post(
        "/book",
        data={**slot, "guest_name": "Второй гость", "guest_email": "second@example.com"},
    )

    assert second.status_code == 409
    assert "занято" in second.text
    agenda = await owner_client.get("/owner/bookings")
    assert "Второй гость" not in agenda.text
    assert "second@example.com" not in agenda.text


async def test_invalid_email_is_rejected(client: httpx.AsyncClient, today: date) -> None:
    slot = await _bookable_slot(client, "meeting15", today=today)

    response = await client.post(
        "/book",
        data={**slot, "guest_name": "Проверка", "guest_email": "not-an-email"},
    )

    assert response.status_code == 422
    assert "Email" in response.text


async def test_unknown_booking_page_returns_404(client: httpx.AsyncClient) -> None:
    response = await client.get("/book/11111111-1111-1111-1111-111111111111")

    assert response.status_code == 404


async def test_healthcheck(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")

    assert response.status_code == 200
    # Версия в ответе — та же, что у пакета: tests/test_version.py следит за этим.
    assert response.json() == {"status": "ok", "version": app.__version__}


async def test_footer_shows_the_service_version(client: httpx.AsyncClient) -> None:
    """Подвал страницы показывает **Версию сервиса** (GLOSSARY.md) — ту же, что /healthz."""
    home = await client.get("/")
    book = await client.get("/book")

    assert home.status_code == 200
    assert book.status_code == 200
    # Сравнение с `app.__version__`, а не с hardcoded числом: `mise run release` поднимает версию.
    assert f"Версия {app.__version__}" in home.text
    assert f"Версия {app.__version__}" in book.text
