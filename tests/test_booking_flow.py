"""Сквозные тесты сценария записи (HTTP-слой + сервисы)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, time, timedelta
from urllib.parse import parse_qs, urlparse

import httpx

import app
from app.config import get_settings
from app.time_utils import weekday_name

SLOT_LINK_RE = re.compile(r'href="(/book/confirm\?[^"]+)"')
DAY_SECTION_RE = re.compile(r'<section class="day-schedule">(.*?)</section>', re.S)
DAY_ROW_RE = re.compile(r'<article class="day-format">(.*?)</article>', re.S)
DAY_STATE_RE = re.compile(
    r'<div class="day-state day-state-(free|occupied|unavailable)">(.*?)</div>', re.S
)


def _day_section(page: str) -> str:
    match = DAY_SECTION_RE.search(page)
    assert match is not None, "На главной нет секции «Свободное время сегодня»"
    return match.group(1)


def _day_rows(page: str) -> list[str]:
    return DAY_ROW_RE.findall(_day_section(page))


def _day_states(row: str) -> dict[str, str]:
    """Промежутки строки Формата по состояниям: у каждого состояния свой блок."""
    return {state: body for state, body in DAY_STATE_RE.findall(row)}


def _starts_at(today: date, hour: int, minute: int) -> datetime:
    return datetime.combine(today, time(hour, minute), tzinfo=UTC)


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


async def test_landing_page_shows_the_day_schedule_between_cards_and_next_time(
    client: httpx.AsyncClient, today: date
) -> None:
    response = await client.get("/")

    assert response.status_code == 200
    page = response.text
    assert (
        page.index("Форматы звонка")
        < page.index("Свободное время сегодня")
        < page.index("Ближайшее свободное время")
    )
    section = _day_section(page)
    assert "Звонок на 15 минут" in section
    assert "Звонок на 30 минут" in section
    assert today.strftime("%d.%m.%Y") in section
    assert weekday_name(today) in section
    assert get_settings().timezone in section
    assert f"/book/calendar?event_type=meeting15&date={today.isoformat()}" in section
    assert f"/book/calendar?event_type=meeting30&date={today.isoformat()}" in section
    rows = _day_rows(page)
    assert len(rows) == 2
    for row in rows:
        states = _day_states(row)
        # «Сейчас» — 10:00, запас — 30 минут: раньше 10:30 свободного быть не может.
        assert "09:00" not in states["free"]
        assert "10:30–12:00" in states["free"]
        # Недоступное время — не ссылка, а подписанный промежуток.
        assert '<span class="day-interval">09:00–10:30</span>' in states["unavailable"]


async def test_landing_page_shows_occupied_time_without_guest_details(
    client: httpx.AsyncClient, today: date, guest_vocabulary: Callable[[str], None]
) -> None:
    booked = await client.post(
        "/book",
        data={
            "event_type": "meeting15",
            "starts_at": _starts_at(today, 11, 20).isoformat(),
            "guest_name": "Секретный Гость",
            "guest_email": "secret@example.com",
        },
    )
    assert booked.status_code == 200

    page = (await client.get("/")).text

    for row in _day_rows(page):
        states = _day_states(row)
        assert "11:20–11:35" in states["occupied"]
        assert "<a" not in states["occupied"]
    assert "Секретный Гость" not in page
    assert "secret@example.com" not in page
    assert re.search(r'href="/book/[0-9a-f-]{36}"', page) is None
    guest_vocabulary(page)


async def test_landing_page_shows_a_short_free_gap_only_for_the_short_format(
    client: httpx.AsyncClient, today: date
) -> None:
    booked = await client.post(
        "/book",
        data={
            "event_type": "meeting15",
            "starts_at": _starts_at(today, 11, 20).isoformat(),
            "guest_name": "Гость Проверка",
            "guest_email": "check@example.com",
        },
    )
    assert booked.status_code == 200

    rows = _day_rows((await client.get("/")).text)
    short_row = next(row for row in rows if "Звонок на 15 минут" in row)
    long_row = next(row for row in rows if "Звонок на 30 минут" in row)

    short_states = _day_states(short_row)
    long_states = _day_states(long_row)
    # Занятость — свойство дня, а не Формата.
    assert "11:20–11:35" in short_states["occupied"]
    assert "11:20–11:35" in long_states["occupied"]
    # Короткий промежуток помещается только в короткий Формат.
    assert "11:35–12:00" in short_states["free"]
    assert re.search(
        r'<a[^>]*class="day-interval"[^>]*>\s*11:35–12:00</a>', short_states["free"], re.S
    )
    assert "11:35–12:00" not in long_states.get("free", "")
    assert "11:35–12:00" in long_states["unavailable"]


async def test_landing_page_shows_the_empty_day_on_a_weekend(
    client: httpx.AsyncClient, clock_at: Callable[[datetime], Iterator[datetime]]
) -> None:
    with clock_at(datetime(2026, 12, 12, 10, 0, tzinfo=UTC)):
        page = (await client.get("/")).text

    section = _day_section(page)
    assert "на сегодня свободного времени нет" in section
    assert "Занято" not in section
    assert "Недоступно" not in section
    # В выходной у Форматов нет ни одного подписанного состояния.
    assert all(_day_states(row) == {} for row in _day_rows(page))


async def test_landing_page_evening_marks_the_burned_windows_unavailable(
    client: httpx.AsyncClient, clock_at: Callable[[datetime], Iterator[datetime]]
) -> None:
    with clock_at(datetime(2026, 12, 10, 17, 45, tzinfo=UTC)):
        page = (await client.get("/")).text

    section = _day_section(page)
    assert "Недоступно" in section
    assert "Занято" not in section
    assert "на сегодня свободного времени нет" in section
    assert '<a class="day-interval"' not in section
    for row in _day_rows(page):
        states = _day_states(row)
        assert "free" not in states
        assert "occupied" not in states
        assert "14:00–18:00" in states["unavailable"]


async def test_landing_page_hides_a_retired_format(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient
) -> None:
    retired = await owner_client.post("/owner/formats/meeting30/sale", data={"on_sale": "0"})
    assert retired.status_code == 200

    page = (await client.get("/")).text

    assert "Звонок на 30 минут" not in page
    assert "event_type=meeting30" not in page
    assert "Звонок на 15 минут" in page


async def test_landing_page_without_formats_hides_the_day_schedule(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient
) -> None:
    for slug in ("meeting15", "meeting30"):
        retired = await owner_client.post(f"/owner/formats/{slug}/sale", data={"on_sale": "0"})
        assert retired.status_code == 200

    page = (await client.get("/")).text

    assert "Свободное время сегодня" not in page
    assert "Форматы звонка ещё не настроены" in page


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
    # Сравнение с `app.__version__`, а не с hardcoded числом: релизный PR поднимает версию.
    assert f"Версия {app.__version__}" in home.text
    assert f"Версия {app.__version__}" in book.text
