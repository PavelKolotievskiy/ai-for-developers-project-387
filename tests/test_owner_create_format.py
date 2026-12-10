"""Владелец создаёт Формат звонка: slug, название, описание, длительность (HTTP-шов, #12).

Проверяется только внешнее поведение: код ответа, текст страницы Владельца, видимость
Формата Гостю, факт Записи на новый Формат и освобождение занятого времени.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

import httpx

SLOT_LINK_RE = re.compile(r'href="(/book/confirm\?[^"]+)"')
EVENT_TYPE_LINK_RE = re.compile(r'event_type=([^&"]+)')

# Новый Формат Владельца: 45 минут заведомо помещаются в Окна доступности (180 и 240 минут).
NEW_FORMAT = {
    "slug": "razgovor-o-kode",
    "label": "Разговор о коде",
    "description": "Разбор архитектуры и кода: показываю, где узко, и предлагаю, как выпрямить.",
    "duration_minutes": "45",
}

SEEDED_SLUGS = {"meeting15", "meeting30"}


async def _create(owner_client: httpx.AsyncClient, **overrides) -> httpx.Response:
    """Создание Формата под учётной парой Владельца; редирект ведёт на список Форматов."""
    return await owner_client.post("/owner/formats", data={**NEW_FORMAT, **overrides})


async def _free_day_and_start(
    client: httpx.AsyncClient, slug: str, *, today: date
) -> tuple[str, str, str]:
    """Первый день Окна записи со свободным временем этого Формата: дата, ссылка, начало."""
    for offset in range(1, 14):
        day = (today + timedelta(days=offset)).isoformat()
        calendar = await client.get("/book/calendar", params={"event_type": slug, "date": day})
        assert calendar.status_code == 200
        match = SLOT_LINK_RE.search(calendar.text)
        if match:
            link = match.group(1)
            starts_at = parse_qs(urlparse(link).query)["starts_at"][0]
            return day, link, starts_at
    raise AssertionError("Не нашли свободное время в Окне записи")


def _offered_starts(page: str) -> list[str]:
    """Начала, которые календарь Гостя предлагает как свободное время."""
    return [
        parse_qs(urlparse(link).query).get("starts_at", [""])[0]
        for link in SLOT_LINK_RE.findall(page)
    ]


async def test_owner_creates_a_format_and_it_appears_in_both_areas(
    client: httpx.AsyncClient,
    owner_client: httpx.AsyncClient,
    guest_vocabulary: Callable[[str], None],
) -> None:
    """Создание с учётными данными Владельца → список Владельца → витрина Гостя."""
    created = await owner_client.post("/owner/formats", data=NEW_FORMAT, follow_redirects=False)

    assert created.status_code == 303
    assert created.headers["location"] == "/owner"

    formats_page = (await owner_client.get("/owner")).text
    assert "<code>razgovor-o-kode</code>" in formats_page
    assert "Разговор о коде" in formats_page
    assert "Разбор архитектуры и кода" in formats_page
    assert ">45 мин<" in formats_page

    showcase = (await client.get("/book")).text
    assert "Разговор о коде" in showcase
    assert "Разбор архитектуры и кода" in showcase
    assert "45 минут" in showcase

    landing = (await client.get("/")).text
    assert "Разговор о коде" in landing
    assert "45 минут разговора" in landing

    # Витрина Гостя не набирает служебных слов из-за нового Формата.
    for text in (showcase, landing):
        guest_vocabulary(text)


async def test_guest_books_the_new_format_and_the_time_is_released(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient, today: date
) -> None:
    """Календарь нового Формата предлагает время → Запись создаётся → слот освобождён."""
    assert (await _create(owner_client)).status_code == 200

    day, link, starts_at = await _free_day_and_start(client, NEW_FORMAT["slug"], today=today)

    # Шаг подтверждения держит выбранное время в скрытом поле: Гость меняет только имя и email.
    confirm_page = (await client.get(link)).text
    assert f'name="starts_at" value="{starts_at}"' in confirm_page
    assert "Разговор о коде" in confirm_page

    booked = await client.post(
        "/book",
        data={
            "event_type": NEW_FORMAT["slug"],
            "starts_at": starts_at,
            "guest_name": "Пётр Гость",
            "guest_email": "petr@example.com",
        },
    )

    assert booked.status_code == 200
    assert "Вы записаны" in booked.text
    assert "Разговор о коде" in booked.text

    calendar = await client.get(
        "/book/calendar", params={"event_type": NEW_FORMAT["slug"], "date": day}
    )
    assert calendar.status_code == 200
    assert starts_at not in _offered_starts(calendar.text)

    agenda = await owner_client.get("/owner/bookings")
    assert agenda.status_code == 200
    assert "Пётр Гость" in agenda.text
    assert "petr@example.com" in agenda.text
    assert "Разговор о коде" in agenda.text
    assert ">45 мин<" in agenda.text


async def test_taken_slug_is_refused_with_a_human_text(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient
) -> None:
    """Занятый slug — отказ с текстом об уже занятом slug, а не текст базы."""
    assert (await _create(owner_client)).status_code == 200

    refused = await _create(owner_client, description="Описание, которое не дошло до базы.")

    assert refused.status_code == 422
    assert "Slug: этот slug уже занят" in refused.text
    # Имена ограничений БД Владельцу не показывают.
    assert "event_types_slug" not in refused.text
    assert "uq_" not in refused.text
    # Заполненная форма возвращена: править нужно только slug.
    assert 'value="razgovor-o-kode"' in refused.text
    assert "Описание, которое не дошло до базы." in refused.text
    # Формат не появился второй раз.
    formats_page = (await owner_client.get("/owner")).text
    assert formats_page.count("<code>razgovor-o-kode</code>") == 1
    assert "Описание, которое не дошло до базы." not in formats_page
    # Витрина Гостя тоже осталась прежней.
    assert (await client.get("/book")).text.count("Разговор о коде") == 1


async def test_seeded_slug_is_taken_too(owner_client: httpx.AsyncClient) -> None:
    """Slug справочника уже занят: Владелец получает тот же человеческий отказ."""
    refused = await _create(owner_client, slug="meeting15", label="Мой короткий звонок")

    assert refused.status_code == 422
    assert "Slug: этот slug уже занят" in refused.text
    # Форма возвращена: Владелец меняет именно slug.
    assert 'value="Мой короткий звонок"' in refused.text
    # Новой строки в справочнике не появилось: их по-прежнему две.
    assert (await owner_client.get("/owner")).text.count("<code>") == 2


async def test_every_validation_error_names_its_field(owner_client: httpx.AsyncClient) -> None:
    """Каждая ошибка проверки называет поле и его предел (HTTP-шов формы Владельца)."""
    cases = [
        ({"slug": "Razgovor O Kode"}, "Slug"),
        ({"slug": "разговор-о-коде"}, "Slug"),
        ({"slug": "-razgovor"}, "Slug"),
        ({"slug": "a" * 33}, "Slug"),
        ({"slug": ""}, "Slug"),
        ({"label": "Н" * 121}, "Название"),
        ({"label": "К"}, "Название"),
        ({"label": ""}, "Название"),
        ({"description": "о" * 501}, "Описание"),
        ({"description": ""}, "Описание"),
        ({"duration_minutes": "0"}, "Длительность"),
        ({"duration_minutes": "481"}, "Длительность"),
        ({"duration_minutes": "шестьдесят"}, "Длительность"),
        ({"duration_minutes": ""}, "Длительность"),
    ]

    for override, field in cases:
        response = await _create(owner_client, **override)
        assert response.status_code == 422, override
        assert field in response.text, override
        assert "<code>razgovor-o-kode</code>" not in response.text, override

    # Ни один отказ ничего не создал: в списке только засеянные Форматы.
    formats_page = (await owner_client.get("/owner")).text
    assert formats_page.count("<code>") == 2


async def test_owner_is_warned_when_the_duration_fits_no_window(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient
) -> None:
    """Длительность ни в одно Окно доступности — предупреждение, а не ошибка сохранения."""
    created = await _create(
        owner_client,
        slug="dva-dnya",
        label="Двухдневный марафон",
        description="Разговор длиной в целый рабочий день: всё, что накопилось.",
        duration_minutes="480",
    )

    assert created.status_code == 200
    page = created.text
    assert "<code>dva-dnya</code>" in page
    assert "ничего не предложит" in page
    assert "Окна доступности" in page
    assert "240 мин" in page
    assert "Двухдневный марафон" in page
    # Предупреждение — не отказ: форма не исписана ошибками.
    assert '<ul class="errors">' not in page

    # Формат остался в витрине Гостя, но Свободного времени у него нет ни в один день.
    showcase = (await client.get("/book")).text
    assert "Двухдневный марафон" in showcase

    calendar = await client.get("/book/calendar", params={"event_type": "dva-dnya"})
    assert calendar.status_code == 200
    assert not SLOT_LINK_RE.search(calendar.text)
    assert "свободного времени нет" in calendar.text.lower()

    booking = await client.post(
        "/book",
        data={
            "event_type": "dva-dnya",
            "starts_at": "2026-12-11T09:00:00+00:00",
            "guest_name": "Слишком длинный",
            "guest_email": "long@example.com",
        },
    )
    assert booking.status_code == 409
    assert "занято" in booking.text.lower() or "недоступно" in booking.text.lower()


async def test_a_format_that_fits_a_window_is_not_warned(owner_client: httpx.AsyncClient) -> None:
    """Контроль: Формат, который помещается в Окно доступности, предупреждения не получает."""
    response = await _create(owner_client)

    assert response.status_code == 200
    assert "<code>razgovor-o-kode</code>" in response.text
    assert "ничего не предложит" not in response.text


async def test_guest_addresses_a_format_by_slug_not_by_number(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient
) -> None:
    """Адрес Формата для Гостя — slug; числовой ключ справочника интерфейсу не нужен."""
    assert (await _create(owner_client)).status_code == 200

    calendar = await client.get("/book/calendar", params={"event_type": NEW_FORMAT["slug"]})
    assert calendar.status_code == 200
    assert "Разговор о коде" in calendar.text

    # По числовому идентификатору Гость получает «неизвестный Формат звонка».
    for number in ("1", "2", "3"):
        refused = await client.get("/book/calendar", params={"event_type": number})
        assert refused.status_code == 404
        assert "Неизвестный формат звонка" in refused.text

    pages = [
        (await client.get("/")).text,
        (await client.get("/book")).text,
        calendar.text,
        (await owner_client.get("/owner")).text,
    ]
    for text in pages:
        assert set(EVENT_TYPE_LINK_RE.findall(text)) <= SEEDED_SLUGS | {NEW_FORMAT["slug"]}
        assert "event_type_id" not in text

    # В списке Владельца нет колонки с числовым идентификатором.
    formats_page = (await owner_client.get("/owner")).text
    assert not re.search(r"<td>\s*\d+\s*</td>", formats_page)


async def test_the_new_owner_path_is_absent_without_the_pair(
    client_without_owner_pair: httpx.AsyncClient,
) -> None:
    """Без пары в окружении нового пути просто нет: 404, входа наружу не видно.

    Отдельный тест: фикстуры `client` и `client_without_owner_pair` подменяют окружение
    процесса, поэтому в одном тесте их не смешивают.
    """
    response = await client_without_owner_pair.post("/owner/formats", data=NEW_FORMAT)

    assert response.status_code == 404
    assert "www-authenticate" not in response.headers


async def test_the_new_owner_path_requires_the_credentials(
    client: httpx.AsyncClient,
    owner_credentials: tuple[str, str],
) -> None:
    """Без учётных данных и с чужой парой — 401: создание Формата закрыто для Гостя."""
    username, password = owner_credentials

    anonymous = await client.post("/owner/formats", data=NEW_FORMAT)
    assert anonymous.status_code == 401
    assert "razgovor-o-kode" not in (await client.get("/owner")).text

    stranger = await client.post(
        "/owner/formats", data=NEW_FORMAT, auth=httpx.BasicAuth(username, "не-та-пара")
    )
    assert stranger.status_code == 401
    assert password not in stranger.text
    assert "<code>razgovor-o-kode</code>" not in (await client.get("/owner")).text
