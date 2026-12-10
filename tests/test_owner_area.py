"""Раздел Владельца: вход общей парой и предстоящие Звонки (HTTP-шов, ADR-0002)."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from urllib.parse import parse_qs, urlparse

import httpx

from app.models import STATUS_CANCELLED, STATUS_CONFIRMED, Booking
from app.services import get_event_type

SLOT_LINK_RE = re.compile(r'href="(/book/confirm\?[^"]+)"')


async def _free_slot(client: httpx.AsyncClient, slug: str, *, today: date) -> str:
    """Начало первого свободного времени в ближайших днях Окна записи.

    `today` — «сегодня» по фиксированному моменту тестов, а не по часам запуска.
    """
    for offset in range(1, 14):
        day = (today + timedelta(days=offset)).isoformat()
        calendar = await client.get("/book/calendar", params={"event_type": slug, "date": day})
        assert calendar.status_code == 200
        match = SLOT_LINK_RE.search(calendar.text)
        if match:
            return parse_qs(urlparse(match.group(1)).query)["starts_at"][0]
    raise AssertionError("Не нашли свободное время в Окне записи")


async def _book(
    client: httpx.AsyncClient, slug: str, *, name: str, email: str, today: date
) -> None:
    response = await client.post(
        "/book",
        data={
            "event_type": slug,
            "starts_at": await _free_slot(client, slug, today=today),
            "guest_name": name,
            "guest_email": email,
        },
    )
    assert response.status_code == 200


async def _seed_booking(
    session,
    slug: str,
    starts_at: datetime,
    ends_at: datetime,
    *,
    name: str,
    email: str,
    status: str,
) -> None:
    """Запись, у которой нет пути в интерфейсе: отмена и завершившийся Звонок.

    Снимок подписи заполняется, как это делает `create_booking`: показ названия
    в повестке зависит только от снимка, фолбэка на живой справочник нет.
    """
    event_type = await get_event_type(session, slug)
    assert event_type is not None
    session.add(
        Booking(
            event_type_id=event_type.id,
            starts_at=starts_at,
            ends_at=ends_at,
            guest_name=name,
            guest_email=email,
            status=status,
            format_label=event_type.label,
        )
    )
    await session.commit()


async def test_owner_sees_only_confirmed_and_unfinished_calls(
    session, owner_client: httpx.AsyncClient, today: date
) -> None:
    """Повестка Владельца: подтверждённые и не завершившиеся Звонки, по времени начала."""
    # Вставляем в порядке, обратном хронологическому: порядок задаёт запрос, а не удача.
    await _seed_booking(
        session,
        "meeting30",
        datetime.combine(today + timedelta(days=3), time(14, 0), tzinfo=UTC),
        datetime.combine(today + timedelta(days=3), time(14, 30), tzinfo=UTC),
        name="Поздний Звонок",
        email="late@example.com",
        status=STATUS_CONFIRMED,
    )
    await _seed_booking(
        session,
        "meeting15",
        datetime.combine(today + timedelta(days=1), time(9, 0), tzinfo=UTC),
        datetime.combine(today + timedelta(days=1), time(9, 15), tzinfo=UTC),
        name="Ранний Звонок",
        email="early@example.com",
        status=STATUS_CONFIRMED,
    )
    await _seed_booking(
        session,
        "meeting15",
        datetime.combine(today - timedelta(days=1), time(10, 0), tzinfo=UTC),
        datetime.combine(today - timedelta(days=1), time(10, 15), tzinfo=UTC),
        name="Завершённый Звонок",
        email="past@example.com",
        status=STATUS_CONFIRMED,
    )
    await _seed_booking(
        session,
        "meeting30",
        datetime.combine(today + timedelta(days=2), time(11, 0), tzinfo=UTC),
        datetime.combine(today + timedelta(days=2), time(11, 30), tzinfo=UTC),
        name="Отменённый Звонок",
        email="cancelled@example.com",
        status=STATUS_CANCELLED,
    )

    page = (await owner_client.get("/owner/bookings")).text

    assert "Ранний Звонок" in page
    assert "early@example.com" in page
    assert "Звонок на 15 минут" in page
    assert ">15 мин<" in page
    # Начался раньше, ещё не закончился — Владельцу он тоже нужен.
    assert page.index("Ранний Звонок") < page.index("Поздний Звонок")
    assert "Завершённый Звонок" not in page
    assert "Отменённый Звонок" not in page
    assert "past@example.com" not in page
    assert "cancelled@example.com" not in page


async def test_owner_area_asks_for_credentials(
    client: httpx.AsyncClient, owner_credentials: tuple[str, str]
) -> None:
    """Без учётных данных — 401 с подсказкой авторизации, а не форма входа и не cookie-сессия."""
    response = await client.get("/owner")

    assert response.status_code == 401
    assert response.headers["www-authenticate"].lower().startswith("basic")
    assert "<form" not in response.text.lower()
    assert "set-cookie" not in response.headers


async def test_wrong_pair_is_refused(
    client: httpx.AsyncClient, owner_credentials: tuple[str, str]
) -> None:
    """Неверные учётные данные — тот же 401; учётных данных Владельца в ответе нет."""
    username, password = owner_credentials

    attempts = [
        await client.get("/owner/bookings", auth=httpx.BasicAuth(username, "не-та-пара")),
        await client.get("/owner/bookings", auth=httpx.BasicAuth("не-тот-логин", password)),
        await client.get("/owner/bookings", headers={"Authorization": "Bearer whatever"}),
    ]

    for response in attempts:
        assert response.status_code == 401
        assert response.headers["www-authenticate"].lower().startswith("basic")
        assert "set-cookie" not in response.headers
        assert password not in response.text


async def test_owner_area_is_absent_without_the_pair(
    client_without_owner_pair: httpx.AsyncClient,
) -> None:
    """Без заданной пары раздела нет: 404 без подсказки входа, даже с учётными данными."""
    anonymous = await client_without_owner_pair.get("/owner")
    stranger = await client_without_owner_pair.get(
        "/owner/bookings", auth=httpx.BasicAuth("кто-то", "что-то")
    )

    assert anonymous.status_code == 404
    assert stranger.status_code == 404
    assert "www-authenticate" not in anonymous.headers
    assert "владелец" not in anonymous.text.lower()


async def test_owner_sees_availability_windows_and_timezone(
    owner_client: httpx.AsyncClient,
) -> None:
    """Рядом со списком Форматов — Окна доступности и часовой пояс: то же, что видит Гость."""
    formats_page = (await owner_client.get("/owner")).text

    assert "пн–пт" in formats_page
    assert "09:00–12:00" in formats_page
    assert "14:00–18:00" in formats_page
    assert "UTC" in formats_page

    bookings_page = (await owner_client.get("/owner/bookings")).text
    assert "пн–пт" in bookings_page
    assert "09:00–12:00" in bookings_page
    assert "UTC" in bookings_page


async def test_owner_sees_the_call_formats(owner_client: httpx.AsyncClient) -> None:
    """В разделе Владельца видно каждый Формат звонка: slug, название, описание, длительность."""
    response = await owner_client.get("/owner")

    assert response.status_code == 200
    page = response.text

    assert "meeting15" in page
    assert "Звонок на 15 минут" in page
    assert "один вопрос" in page
    assert ">15 мин<" in page

    assert "meeting30" in page
    assert "Звонок на 30 минут" in page
    assert "разобрать тему целиком" in page
    assert ">30 мин<" in page


async def test_owner_sees_upcoming_calls_with_guest_contacts(
    owner_client: httpx.AsyncClient, today: date
) -> None:
    """В разделе Владельца предстоящий Звонок виден вместе с контактами Гостя."""
    await _book(
        owner_client, "meeting30", name="Иван Смирнов", email="ivan@example.com", today=today
    )

    response = await owner_client.get("/owner/bookings")

    assert response.status_code == 200
    page = response.text
    assert "Иван Смирнов" in page
    assert "ivan@example.com" in page
    assert "Звонок на 30 минут" in page
    assert ">30 мин<" in page
