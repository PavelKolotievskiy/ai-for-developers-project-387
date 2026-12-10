"""Владелец правит Формат звонка и снимает его с продажи (HTTP-шов, тикет #13).

Гость обращается к Формату по slug, поэтому проверяется внешнее поведение: код ответа,
тексты страниц Владельца и витрины Гостя, и главное — интервалы уже сделанных Записей,
которые правка Формата не трогает (длительность Записи — её собственный интервал).

Снятие с продажи — деактивация, а не удаление: Формат исчезает из гостевого выбора,
остаётся в списке Владельца и возвращается в продажу той же операцией. Удаления Форматов
в интерфейсе нет ни в одном месте.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx

from app.models import EventType
from app.services import format_is_retired, get_event_type, list_event_types, set_on_sale

SLOT_LINK_RE = re.compile(r'href="(/book/confirm\?[^"]+)"')
TIME_RANGE_RE = re.compile(r"(\d{2}:\d{2})\u2013(\d{2}:\d{2})")

EDITED = {
    "label": "Разбор кода по частям",
    "description": "Смотрим архитектуру и правим узкие места.",
    "duration_minutes": "25",
}


async def _starts_at(client: httpx.AsyncClient, slug: str, *, today: date) -> str:
    """Начало первого свободного времени этого Формата в Окне записи (не сегодня)."""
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
) -> tuple[str, str]:
    """Запись Гостя: возвращает (адрес записи в ссылке, её интервал «HH:MM–HH:MM»)."""
    response = await client.post(
        "/book",
        data={
            "event_type": slug,
            "starts_at": await _starts_at(client, slug, today=today),
            "guest_name": name,
            "guest_email": email,
        },
    )

    assert response.status_code == 200
    assert "Вы записаны" in response.text
    booking_id = response.url.path.rsplit("/", 1)[-1]
    match = TIME_RANGE_RE.search(response.text)
    assert match is not None
    return booking_id, match.group(0)


async def _edit(
    owner_client: httpx.AsyncClient, slug: str, *, data: dict[str, str] | None = None, **kwargs
) -> httpx.Response:
    """Правка Формата по его адресу: `data` — поля формы, `kwargs` — параметры запроса httpx."""
    return await owner_client.post(
        f"/owner/formats/{slug}", data={**EDITED, **(data or {})}, **kwargs
    )


async def _retire(owner_client: httpx.AsyncClient, slug: str, **kwargs) -> httpx.Response:
    """Снять Формат с продажи кнопкой списка."""
    return await owner_client.post(f"/owner/formats/{slug}/sale", data={"on_sale": "0"}, **kwargs)


async def _sell(owner_client: httpx.AsyncClient, slug: str, **kwargs) -> httpx.Response:
    """Вернуть Формат в продажу той же кнопкой с другим значением."""
    return await owner_client.post(f"/owner/formats/{slug}/sale", data={"on_sale": "1"}, **kwargs)


async def test_owner_edits_the_label_description_and_duration(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient
) -> None:
    """Критерий 1: название, описание и длительность правятся, адрес Формата — нет."""
    form_page = await owner_client.get("/owner/formats/meeting15")

    assert form_page.status_code == 200
    assert "Звонок на 15 минут" in form_page.text
    assert "meeting15" in form_page.text
    # Slug — адрес, а не поле правки: формы с ним на странице нет.
    assert 'name="slug"' not in form_page.text

    saved = await _edit(owner_client, "meeting15", follow_redirects=False)

    assert saved.status_code == 303
    assert saved.headers["location"] == "/owner"

    formats_page = (await owner_client.get("/owner")).text
    assert "<code>meeting15</code>" in formats_page
    assert EDITED["label"] in formats_page
    assert EDITED["description"] in formats_page
    assert ">25 мин<" in formats_page
    assert "Звонок на 15 минут" not in formats_page

    # Новая длительность сразу видна Гостю.
    showcase = (await client.get("/book")).text
    assert EDITED["label"] in showcase
    assert EDITED["description"] in showcase
    assert "25 минут" in showcase


async def test_the_slug_of_a_format_never_changes(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient
) -> None:
    """Критерий 1: slug неизменен — даже если форма прислала другой slug."""
    saved = await _edit(owner_client, "meeting15", data={"slug": "novyy-adres"})

    assert saved.status_code == 200

    formats_page = (await owner_client.get("/owner")).text
    assert "<code>meeting15</code>" in formats_page
    assert "<code>novyy-adres</code>" not in formats_page

    # Адрес Гостя продолжает работать, нового адреса не появилось.
    assert (
        await client.get("/book/calendar", params={"event_type": "meeting15"})
    ).status_code == 200
    assert (
        await client.get("/book/calendar", params={"event_type": "novyy-adres"})
    ).status_code == 404


async def test_an_invalid_edit_keeps_the_owner_on_the_form(owner_client: httpx.AsyncClient) -> None:
    """Отказ правки называет поле и ничего не меняет: Формат ждёт исправленной формы."""
    refused = await _edit(owner_client, "meeting15", data={"duration_minutes": "0"})

    assert refused.status_code == 422
    assert "Длительность" in refused.text
    assert "Разбор кода по частям" in refused.text

    formats_page = (await owner_client.get("/owner")).text
    assert "Звонок на 15 минут" in formats_page
    assert ">15 мин<" in formats_page
    assert "Разбор кода по частям" not in formats_page


async def test_a_duration_edit_leaves_existing_bookings_as_they_were(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient, today: date
) -> None:
    """Критерий 2: интервал Записи остаётся своим, новые предложения — новой длительности."""
    _, time_range = await _book(
        client, "meeting15", name="Ольга Старая Запись", email="olga@example.com", today=today
    )

    assert (await _edit(owner_client, "meeting15")).status_code == 200

    agenda = (await owner_client.get("/owner/bookings")).text
    assert "Ольга Старая Запись" in agenda
    # Запись держит свой интервал и свою длительность: 15 минут, а не новые 25.
    assert time_range in agenda
    assert ">15 мин<" in agenda
    assert ">25 мин<" not in agenda

    # Новые предложения этого Формата живут уже новой длительностью.
    calendar = await client.get("/book/calendar", params={"event_type": "meeting15"})

    assert calendar.status_code == 200
    assert ">25 мин<" in calendar.text
    link = SLOT_LINK_RE.search(calendar.text)
    assert link is not None

    confirm = (await client.get(link.group(1))).text
    assert EDITED["label"] in confirm
    assert "25 мин" in confirm
    # Новое предложение длится ровно новую длительность Формата.
    starts, ends = TIME_RANGE_RE.search(confirm).groups()
    span = datetime.min.replace(hour=int(starts[:2]), minute=int(starts[3:]))
    until = datetime.min.replace(hour=int(ends[:2]), minute=int(ends[3:]))
    assert (until - span).total_seconds() // 60 == 25


async def test_a_retired_format_disappears_from_the_guest(
    client: httpx.AsyncClient,
    owner_client: httpx.AsyncClient,
    guest_vocabulary: Callable[[str], None],
) -> None:
    """Критерий 3: снятый Формат исчезает из выбора Гостя, прямой запрос — 404 на список."""
    assert "Звонок на 30 минут" in (await client.get("/book")).text

    retired = await _retire(owner_client, "meeting30", follow_redirects=False)

    assert retired.status_code == 303

    showcase = (await client.get("/book")).text
    assert "Звонок на 30 минут" not in showcase
    assert "meeting30" not in showcase

    calendar = await client.get("/book/calendar", params={"event_type": "meeting30"})

    assert calendar.status_code == 404
    assert "больше не предлагается" in calendar.text
    # Отказ указывает на список Форматов звонка и остаётся на словаре Гостя.
    assert 'href="/book"' in calendar.text
    guest_vocabulary(calendar.text)

    # Прямые шаги записи к снятому Формату тоже закрыты.
    confirm = await client.get(
        "/book/confirm",
        params={"event_type": "meeting30", "starts_at": "2026-12-11T09:00:00+00:00"},
    )
    assert confirm.status_code == 404

    refused = await client.post(
        "/book",
        data={
            "event_type": "meeting30",
            "starts_at": "2026-12-11T09:00:00+00:00",
            "guest_name": "Сквозной Гость",
            "guest_email": "through@example.com",
        },
    )
    assert refused.status_code == 404
    assert "Сквозной Гость" not in (await owner_client.get("/owner/bookings")).text


async def test_the_nearest_free_time_skips_a_retired_format(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient
) -> None:
    """Критерий 3: Гость не получает ближайший момент по Формату, который ему не предложить."""
    landing = (await client.get("/")).text
    # Без снятия ближайший момент предлагает самый короткий Формат.
    assert "event_type=meeting15" in landing

    assert (await _retire(owner_client, "meeting15")).status_code == 200

    landing = (await client.get("/")).text
    assert "meeting15" not in landing
    assert "Звонок на 15 минут" not in landing
    # Остальной календарь работает: другой Формат на месте.
    assert "event_type=meeting30" in landing


async def test_a_retired_format_keeps_its_bookings_in_the_owner_agenda(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient, today: date
) -> None:
    """Критерий 4: снятие не трогает Записи — они в повестке со своим названием и длительностью."""
    _, time_range = await _book(
        client, "meeting30", name="Илья Позвонит", email="ilya@example.com", today=today
    )

    assert (await _retire(owner_client, "meeting30")).status_code == 200

    agenda = (await owner_client.get("/owner/bookings")).text

    assert "Илья Позвонит" in agenda
    assert "ilya@example.com" in agenda
    assert "Звонок на 30 минут" in agenda
    assert ">30 мин<" in agenda
    assert time_range in agenda

    # Снятый Формат виден Владельцу: он его возвращает в продажу.
    formats_page = (await owner_client.get("/owner")).text
    assert "<code>meeting30</code>" in formats_page
    assert "снят с продажи" in formats_page


async def test_a_booking_on_a_retired_format_still_opens_by_its_link(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient, today: date
) -> None:
    """Личная ссылка Записи работает и после снятия Формата: свои название и интервал."""
    booking_id, time_range = await _book(
        client, "meeting30", name="Пётр Личная Ссылка", email="petr@example.com", today=today
    )

    assert (await _retire(owner_client, "meeting30")).status_code == 200

    personal = await client.get(f"/book/{booking_id}")

    assert personal.status_code == 200
    assert "Вы записаны" in personal.text
    assert "Звонок на 30 минут" in personal.text
    assert time_range in personal.text


async def test_a_retired_format_returns_to_sale_without_losing_bookings(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient, today: date
) -> None:
    """Критерий 5: снятие обратимо — Формат снова в продаже, его Записи целы."""
    await _book(client, "meeting30", name="Мария Ждёт", email="maria@example.com", today=today)

    assert (await _retire(owner_client, "meeting30")).status_code == 200
    assert "Звонок на 30 минут" not in (await client.get("/book")).text

    # Возврат в продажу — та же кнопка списка с другим значением.
    formats_page = (await owner_client.get("/owner")).text
    assert "Вернуть в продажу" in formats_page

    sold = await _sell(owner_client, "meeting30", follow_redirects=False)

    assert sold.status_code == 303

    showcase = (await client.get("/book")).text
    assert "Звонок на 30 минут" in showcase
    assert "meeting30" in showcase

    calendar = await client.get("/book/calendar", params={"event_type": "meeting30"})
    assert calendar.status_code == 200
    assert SLOT_LINK_RE.search(calendar.text) is not None

    agenda = (await owner_client.get("/owner/bookings")).text
    assert "Мария Ждёт" in agenda
    assert ">30 мин<" in agenda


async def test_there_is_no_way_to_delete_a_format(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient
) -> None:
    """Критерий 6: удаления Формата нет ни в одном месте интерфейса."""
    pages = [
        (await owner_client.get("/owner")).text,
        (await owner_client.get("/owner/formats/meeting15")).text,
        (await owner_client.get("/owner/bookings")).text,
        (await client.get("/book")).text,
    ]

    for text in pages:
        assert "Удалить" not in text
        assert "delete" not in text.lower()
        assert 'method="delete"' not in text.lower()

    # И пути удаления нет: ни GET, ни POST к нему не существуют.
    for response in (
        await owner_client.get("/owner/formats/meeting15/delete"),
        await owner_client.post("/owner/formats/meeting15/delete", data={"on_sale": "0"}),
    ):
        assert response.status_code == 404

    # Ничего не удалилось: справочник и Записи на месте.
    formats_page = (await owner_client.get("/owner")).text
    assert formats_page.count("<code>") == 2


async def test_edit_and_sale_paths_are_closed_like_the_rest_of_the_owner_area(
    client: httpx.AsyncClient, owner_credentials: tuple[str, str]
) -> None:
    """401 и 404 наследуются от зависимости раздела: новых проверок входа в маршрутах нет."""
    username, password = owner_credentials

    anonymous = await client.get("/owner/formats/meeting15")
    assert anonymous.status_code == 401
    assert anonymous.headers["www-authenticate"].lower().startswith("basic")

    stranger = await client.post(
        "/owner/formats/meeting30/sale",
        data={"on_sale": "0"},
        auth=httpx.BasicAuth(username, "не-та-пара"),
    )
    assert stranger.status_code == 401
    assert password not in stranger.text

    formats_page = (await client.get("/owner", auth=httpx.BasicAuth(username, password))).text
    assert "<code>meeting30</code>" in formats_page
    assert "снят с продажи" not in formats_page


async def test_the_owner_paths_are_absent_without_the_pair(
    client_without_owner_pair: httpx.AsyncClient,
) -> None:
    """Без пары в окружении путей правки и продажи просто нет: 404 без подсказки входа."""
    responses = [
        await client_without_owner_pair.get("/owner/formats/meeting15"),
        await client_without_owner_pair.post("/owner/formats/meeting15", data=EDITED),
        await client_without_owner_pair.post(
            "/owner/formats/meeting15/sale", data={"on_sale": "0"}
        ),
    ]

    for response in responses:
        assert response.status_code == 404
        assert "www-authenticate" not in response.headers


async def test_an_unknown_format_address_is_404_for_the_owner(
    owner_client: httpx.AsyncClient,
) -> None:
    """Формата с таким адресом нет: правка и продажа отвечают 404, справочник не меняется."""
    responses = [
        await owner_client.get("/owner/formats/net-takogo-formata"),
        await owner_client.post("/owner/formats/net-takogo-formata", data=EDITED),
        await owner_client.post("/owner/formats/net-takogo-formata/sale", data={"on_sale": "1"}),
    ]

    for response in responses:
        assert response.status_code == 404

    assert (await owner_client.get("/owner")).text.count("<code>") == 2


async def test_the_sale_flag_defaults_to_on_sale_and_only_the_guest_hides_it(session) -> None:
    """Критерий 7: колонка «в продаже» по умолчанию — снятие видно только Гостю."""
    event_type = EventType(
        slug="probnaya-formata",
        label="Пробный звонок",
        description="Пробный Формат: проверяем признак продажи.",
        duration_minutes=20,
    )
    session.add(event_type)
    await session.commit()
    await session.refresh(event_type)

    assert event_type.is_active is True
    assert "probnaya-formata" in [item.slug for item in await list_event_types(session)]

    await set_on_sale(session, event_type, on_sale=False)

    # Витрина Гостя — без него, раздел Владельца — с ним.
    assert "probnaya-formata" not in [item.slug for item in await list_event_types(session)]
    owner_slugs = [item.slug for item in await list_event_types(session, on_sale_only=False)]
    assert "probnaya-formata" in owner_slugs

    assert await get_event_type(session, "probnaya-formata") is None
    assert await get_event_type(session, "probnaya-formata", on_sale_only=False) is not None

    # «Снят с продажи» и «такого нет» — разные случаи отказа Гостю.
    assert await format_is_retired(session, "probnaya-formata") is True
    assert await format_is_retired(session, "net-takogo-formata") is False

    await set_on_sale(session, event_type, on_sale=True)
    assert "probnaya-formata" in [item.slug for item in await list_event_types(session)]
