"""Окно записи на HTTP-шве (тикет #17, пункты 6 и 7).

Две гарантии:

1. Календарь и страница подтверждения никогда не предлагают начала раньше, чем
   `сейчас + SLOT_LEAD_MINUTES`: сгоревшее время не продаётся даже как подсказка.
2. Прямая попытка записаться вне Окна записи (дата за горизонтом, начало в прошлом) —
   отказ 409, который называет окно записи, а не выдуманную занятость. Запись при этом
   не создаётся, а заполненная форма Гостя возвращается неразобранной.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx

from app.config import get_settings
from app.time_utils import to_utc

CONFIRM_LINK_RE = re.compile(r'href="(/book/confirm\?[^"]+)"')
OPTION_VALUE_RE = re.compile(r'<option value="([^"]+)"')

#: Момент фиксированных часов тестов (tests/conftest.py): четверг, утро рабочего дня.
FROZEN_THURSDAY = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)
#: Вечер того же дня: утро уже сгорело по запасу, остаток дня — после 14:00.
LATE_MORNING = datetime(2026, 12, 10, 11, 50, tzinfo=UTC)


def _starts_from_links(page: str) -> list[datetime]:
    """Начала, которые календарь предлагает как свободное время."""
    return [
        to_utc(datetime.fromisoformat(parse_qs(urlparse(link).query)["starts_at"][0]))
        for link in CONFIRM_LINK_RE.findall(page)
    ]


def _starts_from_options(page: str) -> list[datetime]:
    """Начала из подсказки «Другое свободное время этого дня» на шаге подтверждения."""
    return [to_utc(datetime.fromisoformat(value)) for value in OPTION_VALUE_RE.findall(page)]


def _assert_not_earlier_than_lead(starts: list[datetime], moment: datetime) -> None:
    """Ни одно предложенное начало не раньше ближайшего доступного момента."""
    earliest = moment + timedelta(minutes=get_settings().slot_lead_minutes)
    assert starts, "страница осталась без предложений — проверка пустая"
    for start in starts:
        assert start >= earliest, f"{start.isoformat()} раньше ближайшего начала {earliest}"


async def test_calendar_never_offers_burned_starts(client: httpx.AsyncClient) -> None:
    """Пункт 6: сегодня утром календарь предлагает только время не раньше `сейчас + запас`."""
    response = await client.get(
        "/book/calendar", params={"event_type": "meeting15", "date": "2026-12-10"}
    )

    assert response.status_code == 200
    _assert_not_earlier_than_lead(_starts_from_links(response.text), FROZEN_THURSDAY)


async def test_calendar_at_the_end_of_the_morning_offers_only_the_afternoon(
    client: httpx.AsyncClient, clock_at
) -> None:
    """Пункт 6: в 11:50 утро уже сгорело — календарь держит запас и ведёт после 14:00."""
    with clock_at(LATE_MORNING) as moment:
        response = await client.get(
            "/book/calendar", params={"event_type": "meeting15", "date": "2026-12-10"}
        )

    assert response.status_code == 200
    starts = _starts_from_links(response.text)
    _assert_not_earlier_than_lead(starts, moment)
    assert all(start >= datetime(2026, 12, 10, 14, 0, tzinfo=UTC) for start in starts)


async def test_confirm_alternatives_respect_the_lead(client: httpx.AsyncClient, clock_at) -> None:
    """Пункт 6: замены на странице отказа — тоже только время не раньше `сейчас + запас`."""
    with clock_at(LATE_MORNING) as moment:
        refused = await client.get(
            "/book/confirm",
            params={"event_type": "meeting15", "starts_at": "2026-12-10T11:55:00+00:00"},
        )

    assert refused.status_code == 409
    assert "окна записи" in refused.text.lower()
    _assert_not_earlier_than_lead(_starts_from_options(refused.text), moment)


async def _post_start(client: httpx.AsyncClient, starts_at: str) -> httpx.Response:
    """Прямая попытка записаться на заданное начало от имени Гостя с заполненной формой."""
    return await client.post(
        "/book",
        data={
            "event_type": "meeting15",
            "starts_at": starts_at,
            "guest_name": "Запоздалый Гость",
            "guest_email": "late-window@example.com",
            "guest_comment": "Хочу на это время",
        },
    )


async def _assert_window_refusal(
    refusal: httpx.Response, client: httpx.AsyncClient, owner_client: httpx.AsyncClient
) -> None:
    """Отказ называет окно записи, не выдумывает занятость, не создаёт Запись, бережёт форму."""
    assert refusal.status_code == 409, refusal.status_code
    assert 400 <= refusal.status_code < 500  # не 5xx: это отказ Гостю, а не поломка сервиса
    lowered = refusal.text.lower()
    assert "окна записи" in lowered, refusal.text
    assert "занято" not in lowered, "отказ вне окна не должен притворяться занятым временем"
    # Заполненная форма возвращена неразобранной: менять нужно только время или дату.
    assert 'value="Запоздалый Гость"' in refusal.text
    assert 'value="late-window@example.com"' in refusal.text
    assert "Хочу на это время" in refusal.text
    # Записи нет: ни в списке Владельца, ни где-либо ещё.
    agenda = (await owner_client.get("/owner/bookings")).text
    assert "Запоздалый Гость" not in agenda
    assert "late-window@example.com" not in agenda


async def test_post_beyond_the_horizon_names_the_booking_window(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient
) -> None:
    """Пункт 7: дата за горизонтом — отказ про Окно записи, а не «уже занято»."""
    horizon = get_settings().booking_horizon_days
    beyond = FROZEN_THURSDAY + timedelta(days=horizon)  # первый день за границей окна
    refusal = await _post_start(client, beyond.isoformat())
    await _assert_window_refusal(refusal, client, owner_client)


async def test_post_into_the_past_names_the_booking_window(
    client: httpx.AsyncClient, owner_client: httpx.AsyncClient
) -> None:
    """Пункт 7: начало в прошлом сегодня — отказ про окно и запас, а не про занятое время."""
    refusal = await _post_start(client, "2026-12-10T09:40:00+00:00")
    await _assert_window_refusal(refusal, client, owner_client)
