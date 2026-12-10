"""Непересечение подтверждённых Записей разных Форматов на HTTP-шве.

Первая линия — проверка сервиса: Гость получает человеческий отказ (этот файл).
Вторая линия — ограничение базы `bookings_no_overlap`: его проверяет
tests/test_postgres_guard.py на PostgreSQL, потому что SQLite его не поддерживает.

Отказ — это не только код 409: Гость остаётся на шаге подтверждения со своей заполненной
формой, своим Форматом звонка и названным временем, которое не удалось занять (тикет #14).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs

import httpx

SLOT_HREF_RE = re.compile(r'href="/book/confirm\?([^"]+)"')

# Ожидания к текстам витрины взяты из сида справочника (app/seed.py).
FOR_15_MINUTES = "один вопрос"
FOR_30_MINUTES = "разобрать тему целиком"

# Слова, которые гостевые страницы потеряли, сторожит фикстура guest_vocabulary
# (tests/conftest.py) — один список основ на все тесты.

# Имена ограничения базы, драйвера и SQLAlchemy: они не должны попадать в текст для Гостя.
INTERNAL_TOKENS = (
    "bookings_no_overlap",
    "tstzrange",
    "exclude",
    "gist",
    "psycopg",
    "asyncpg",
    "sqlalchemy",
    "integrityerror",
    "constraint",
    "traceback",
    "insert into",
    "select ",
)

# Рядом с текстом отказа не должно быть и следов разбора значения: Гость читает
# человеческую фразу, а не сообщение исключения.
PARSER_TOKENS = ("isoformat", "valueerror", "datetime", "parse")

ERRORS_BLOCK_RE = re.compile(r'<ul class="errors">(?P<body>.*?)</ul>', re.S)
LIST_ITEM_RE = re.compile(r"<li>(.*?)</li>", re.S)
INPUT_VALUE_RE = re.compile(r'name="(?P<name>[a-z_]+)"[^>]*value="(?P<value>[^"]*)"')
TEXTAREA_RE = re.compile(r'<textarea[^>]*name="guest_comment"[^>]*>(?P<value>.*?)</textarea>', re.S)
STARTS_SELECT_RE = re.compile(r'<select[^>]*name="starts_at"[^>]*>(?P<body>.*?)</select>', re.S)
OPTION_VALUE_RE = re.compile(r'<option value="(?P<value>[^"]+)"')


async def _first_free_slot(client: httpx.AsyncClient, slug: str, *, today: date) -> dict[str, str]:
    """Первое предложенное начало ближайшего рабочего дня для выбранного Формата."""
    for offset in range(1, 14):
        day = (today + timedelta(days=offset)).isoformat()
        response = await client.get("/book/calendar", params={"event_type": slug, "date": day})
        assert response.status_code == 200
        match = SLOT_HREF_RE.search(response.text)
        if match:
            query = parse_qs(match.group(1))
            return {key: values[0] for key, values in query.items()}
    raise AssertionError("Не нашли свободное время в ближайших 14 днях")


def _shift(slot: dict[str, str], minutes: int) -> str:
    """Начало на столько-то минут позже выбранного — в том же виде, что отдаёт форма."""
    return (datetime.fromisoformat(slot["starts_at"]) + timedelta(minutes=minutes)).isoformat()


def _day_of(slot: dict[str, str]) -> str:
    return datetime.fromisoformat(slot["starts_at"]).date().isoformat()


def _offered_starts(html: str) -> list[datetime]:
    """Начала, которые страница Свободного времени предлагает Гостю."""
    starts = []
    for query_string in SLOT_HREF_RE.findall(html):
        query = parse_qs(query_string)
        starts.append(datetime.fromisoformat(query["starts_at"][0]))
    return starts


async def _book(
    client: httpx.AsyncClient,
    *,
    slug: str,
    starts_at: str,
    name: str,
    email: str,
    comment: str | None = None,
) -> httpx.Response:
    data = {
        "event_type": slug,
        "starts_at": starts_at,
        "guest_name": name,
        "guest_email": email,
    }
    if comment is not None:
        data["guest_comment"] = comment
    return await client.post("/book", data=data)


async def _refuse_second_guest(
    client: httpx.AsyncClient, today: date, *, comment: str | None = None
) -> tuple[dict[str, str], httpx.Response]:
    """Первый Гость занял время, второй получил отказ на пересекающееся начало."""
    slot = await _first_free_slot(client, "meeting30", today=today)
    first = await _book(
        client,
        slug=slot["event_type"],
        starts_at=slot["starts_at"],
        name="Первый гость",
        email="first@example.com",
    )
    assert first.status_code == 200

    second = await _book(
        client,
        slug="meeting15",
        starts_at=_shift(slot, 15),
        name="Второй гость",
        email="second@example.com",
        comment=comment,
    )
    assert second.status_code == 409
    return slot, second


def _form_values(html: str) -> dict[str, str]:
    """Значения, которые форма подтверждения вернула Гостю."""
    values = {match.group("name"): match.group("value") for match in INPUT_VALUE_RE.finditer(html)}
    comment = TEXTAREA_RE.search(html)
    if comment is not None:
        values["guest_comment"] = comment.group("value").strip()
    return values


def _alternative_starts(html: str) -> list[str]:
    """Начала, которые страница отказа предлагает вместо занятого (значение <option>)."""
    block = STARTS_SELECT_RE.search(html)
    if block is None:
        return []
    return [match.group("value") for match in OPTION_VALUE_RE.finditer(block.group("body"))]


def _refusal_messages(html: str) -> list[str]:
    """Сообщения, которые Гость видит на странице отказа (блок ошибок формы)."""
    block = ERRORS_BLOCK_RE.search(html)
    if block is None:
        return []
    return [item.strip() for item in LIST_ITEM_RE.findall(block.group("body")) if item.strip()]


def _assert_human_refusal(response: httpx.Response) -> None:
    messages = _refusal_messages(response.text)
    assert messages, "Гость не увидел объяснения отказа"
    text = " ".join(messages).lower()
    assert "занято" in text
    for token in INTERNAL_TOKENS:
        assert token not in text, f"в тексте отказа осталось служебное имя {token!r}"


def _assert_human_words(response: httpx.Response) -> None:
    """Объяснение написано по-человечески: ни служебных имён, ни следов разбора значения."""
    messages = _refusal_messages(response.text)
    assert messages, "Гость не увидел объяснения отказа"
    text = " ".join(messages).lower()
    for token in INTERNAL_TOKENS + PARSER_TOKENS:
        assert token not in text, f"в тексте отказа осталось служебное имя {token!r}"


async def test_time_taken_by_one_format_is_refused_for_another(
    client: httpx.AsyncClient, today: date
) -> None:
    """Записанный 30-минутный Звонок закрыл и середину интервала для 15-минутного."""
    slot = await _first_free_slot(client, "meeting30", today=today)

    first = await _book(
        client,
        slug=slot["event_type"],
        starts_at=slot["starts_at"],
        name="Первый гость",
        email="first@example.com",
    )
    assert first.status_code == 200

    # Начало на 15 минут позже: 15-минутный Звонок целиком внутри занятого интервала.
    second = await _book(
        client,
        slug="meeting15",
        starts_at=_shift(slot, 15),
        name="Второй гость",
        email="second@example.com",
    )

    assert second.status_code == 409
    assert "занято" in second.text


async def test_refused_attempt_leaves_no_booking(client: httpx.AsyncClient, today: date) -> None:
    """Отказ второму Гостю не оставил Записи и не тронул Запись первого."""
    slot = await _first_free_slot(client, "meeting30", today=today)
    first = await _book(
        client,
        slug=slot["event_type"],
        starts_at=slot["starts_at"],
        name="Первый гость",
        email="first@example.com",
    )
    assert first.status_code == 200

    params = {"event_type": "meeting15", "date": _day_of(slot)}
    offered_after_first = _offered_starts((await client.get("/book/calendar", params=params)).text)
    assert _shift(slot, 30) in [start.isoformat() for start in offered_after_first]

    # Начало за 5 минут до конца занятого интервала: пересекается с ним на 5 минут.
    second = await _book(
        client,
        slug="meeting15",
        starts_at=_shift(slot, 25),
        name="Второй гость",
        email="second@example.com",
    )
    assert second.status_code == 409

    # Если бы отказ оставил Запись, пересекающиеся с ней начала исчезли бы из предложений.
    after_refusal = await client.get("/book/calendar", params=params)
    assert _offered_starts(after_refusal.text) == offered_after_first

    personal_page = await client.get(first.url)
    assert personal_page.status_code == 200
    assert "Первый гость" in personal_page.text


async def test_interval_of_another_format_may_start_exactly_at_the_taken_end(
    client: httpx.AsyncClient, today: date
) -> None:
    """Интервалы полуоткрытые: другой Формат стартует ровно там, где кончилось занятое."""
    slot = await _first_free_slot(client, "meeting30", today=today)
    first = await _book(
        client,
        slug=slot["event_type"],
        starts_at=slot["starts_at"],
        name="Первый гость",
        email="first@example.com",
    )
    assert first.status_code == 200

    adjacent = _shift(slot, 30)
    calendar = await client.get(
        "/book/calendar", params={"event_type": "meeting15", "date": _day_of(slot)}
    )
    offered = [start.isoformat() for start in _offered_starts(calendar.text)]
    assert _shift(slot, 25) not in offered
    assert adjacent in offered

    second = await _book(
        client,
        slug="meeting15",
        starts_at=adjacent,
        name="Второй гость",
        email="second@example.com",
    )

    assert second.status_code == 200
    assert "Второй гость" in second.text
    assert "Звонок на 15 минут" in second.text


async def test_refusal_names_no_constraint_or_driver(
    client: httpx.AsyncClient, today: date
) -> None:
    """Гость читает человеческое объяснение, а не имя ограничения базы."""
    slot = await _first_free_slot(client, "meeting30", today=today)
    first = await _book(
        client,
        slug=slot["event_type"],
        starts_at=slot["starts_at"],
        name="Первый гость",
        email="first@example.com",
    )
    assert first.status_code == 200

    second = await _book(
        client,
        slug="meeting15",
        starts_at=_shift(slot, 15),
        name="Второй гость",
        email="second@example.com",
    )

    assert second.status_code == 409
    _assert_human_refusal(second)


async def test_stale_confirm_link_of_a_taken_time_refuses_without_internal_names(
    client: httpx.AsyncClient, today: date
) -> None:
    """Ссылка на время, занятым чужим Форматом, не создаёт Запись и не показывает службу."""
    slot = await _first_free_slot(client, "meeting30", today=today)
    first = await _book(
        client,
        slug=slot["event_type"],
        starts_at=slot["starts_at"],
        name="Первый гость",
        email="first@example.com",
    )
    assert first.status_code == 200

    response = await client.get(
        "/book/confirm", params={"event_type": "meeting15", "starts_at": _shift(slot, 15)}
    )

    assert response.status_code == 409
    _assert_human_refusal(response)


async def test_refusal_keeps_the_guest_on_step_three_of_their_format(
    client: httpx.AsyncClient, today: date
) -> None:
    """Отказ не выбрасывает Гостя из шага подтверждения: путь к другому времени на месте."""
    slot = await _first_free_slot(client, "meeting30", today=today)
    first = await _book(
        client,
        slug=slot["event_type"],
        starts_at=slot["starts_at"],
        name="Первый гость",
        email="first@example.com",
    )
    assert first.status_code == 200

    second = await _book(
        client,
        slug="meeting15",
        starts_at=_shift(slot, 15),
        name="Второй гость",
        email="second@example.com",
    )

    assert second.status_code == 409
    assert "Шаг 3" in second.text
    assert "Звонок на 15 минут" in second.text
    assert "/book/calendar?event_type=meeting15" in second.text


async def test_second_guest_keeps_the_filled_in_values_after_the_refusal(
    client: httpx.AsyncClient, today: date
) -> None:
    """Заполненная форма сохранена: имя, email и комментарий вернулись в поля формы."""
    _, second = await _refuse_second_guest(client, today, comment="Хочу обсудить план на квартал")

    values = _form_values(second.text)
    assert values["guest_name"] == "Второй гость"
    assert values["guest_email"] == "second@example.com"
    assert values["guest_comment"] == "Хочу обсудить план на квартал"


async def test_refusal_names_the_format_and_the_time_that_failed(
    client: httpx.AsyncClient, today: date
) -> None:
    """Отказ называет и Формат Гостя (название, длительность, описание), и сорванное время."""
    slot, second = await _refuse_second_guest(client, today)
    page = second.text

    assert "Звонок на 15 минут" in page
    assert "15 мин" in page
    assert FOR_15_MINUTES in page
    # Чужое описание на страницу отказа не попадает.
    assert FOR_30_MINUTES not in page

    # Время, которое не удалось занять, названо датой и интервалом. Тесты идут в поясе UTC
    # (`TIMEZONE=UTC` в tests/conftest.py), поэтому локальное время здесь совпадает с UTC.
    lost = datetime.fromisoformat(_shift(slot, 15))
    interval = f"{lost.strftime('%H:%M')}–{(lost + timedelta(minutes=15)).strftime('%H:%M')}"
    assert lost.strftime("%d.%m.%Y") in page
    assert interval in page
    assert "не удалось занять" in page
    assert "Запись не создана" in page


async def test_refusal_links_to_the_calendar_of_the_same_format_and_day(
    client: httpx.AsyncClient, today: date
) -> None:
    """Рядом с отказом — ссылка на календарь того же Формата и той же даты."""
    slot, second = await _refuse_second_guest(client, today)

    expected = f'href="/book/calendar?event_type=meeting15&date={_day_of(slot)}"'
    assert expected in second.text


async def test_stale_confirm_link_offers_other_starts_instead_of_an_empty_form(
    client: httpx.AsyncClient, today: date
) -> None:
    """Прямая ссылка на занятое время объясняет отказ и предлагает другой выбор."""
    slot = await _first_free_slot(client, "meeting30", today=today)
    first = await _book(
        client,
        slug=slot["event_type"],
        starts_at=slot["starts_at"],
        name="Первый гость",
        email="first@example.com",
    )
    assert first.status_code == 200

    response = await client.get(
        "/book/confirm", params={"event_type": "meeting15", "starts_at": _shift(slot, 15)}
    )

    assert response.status_code == 409
    _assert_human_refusal(response)
    assert "<form" in response.text
    assert "Другое свободное время этого дня" in response.text
    assert "/book/calendar?event_type=meeting15" in response.text

    alternatives = _alternative_starts(response.text)
    assert alternatives, "страница отказа не предложила другого времени"
    # Занятое время снова не предлагается, а соседнее с ним — предлагается.
    assert _shift(slot, 15) not in alternatives
    assert _shift(slot, 30) in alternatives


async def test_guest_rebooks_by_changing_only_the_time(
    client: httpx.AsyncClient, today: date
) -> None:
    """Гость меняет только время и пробует снова: его данные форма сохранила."""
    _, second = await _refuse_second_guest(client, today, comment="Хочу обсудить сроки")

    values = _form_values(second.text)
    alternatives = _alternative_starts(second.text)
    assert alternatives, "страница отказа не предложила другого времени"

    retry = await client.post(
        "/book",
        data={
            "event_type": values["event_type"],
            "starts_at": alternatives[0],
            "guest_name": values["guest_name"],
            "guest_email": values["guest_email"],
            "guest_comment": values["guest_comment"],
        },
    )

    assert retry.status_code == 200
    assert "Вы записаны" in retry.text
    assert "Второй гость" in retry.text
    assert "second@example.com" in retry.text
    # Комментарий тоже доехал до Записи.
    assert "Хочу обсудить сроки" in retry.text


async def test_confirm_link_with_a_broken_time_explains_it_in_human_words(
    client: httpx.AsyncClient,
) -> None:
    """Время вне разбора тоже получает объяснение и путь к календарю, а не пустую форму."""
    response = await client.get(
        "/book/confirm", params={"event_type": "meeting15", "starts_at": "не-дата"}
    )

    assert response.status_code == 409
    _assert_human_words(response)
    assert "<form" in response.text
    assert "/book/calendar?event_type=meeting15" in response.text


async def test_refusal_page_uses_the_visitor_vocabulary(
    client: httpx.AsyncClient, today: date, guest_vocabulary: Callable[[str], None]
) -> None:
    """Страница отказа говорит языком Гостя: служебных слов словаря в ней нет."""
    slot, refusal = await _refuse_second_guest(client, today)
    stale_link = await client.get(
        "/book/confirm", params={"event_type": "meeting15", "starts_at": _shift(slot, 15)}
    )

    for text in (refusal.text, stale_link.text):
        guest_vocabulary(text)
