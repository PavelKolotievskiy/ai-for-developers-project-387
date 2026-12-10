"""Витрина Формата звонка: Гость видит название, описание и длительность (HTTP-шов)."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, timedelta

import httpx

SLOT_LINK_RE = re.compile(r'href="(/book/confirm\?[^"]+)"')

# Ожидания взяты из тикета #9: описание объясняет, для чего формат,
# и отличается от описания другого формата.
FOR_15_MINUTES = "один вопрос"
FOR_30_MINUTES = "разобрать тему целиком"


async def test_showcase_explains_what_each_format_is_for(client: httpx.AsyncClient) -> None:
    """На шаге выбора формата Гость видит название, описание и длительность каждого формата."""
    response = await client.get("/book")

    assert response.status_code == 200
    page = response.text

    # Название, описание и длительность идут в карточке своего формата.
    assert "Звонок на 15 минут" in page
    assert "15 минут" in page
    assert FOR_15_MINUTES in page

    assert "Звонок на 30 минут" in page
    assert "30 минут" in page
    assert FOR_30_MINUTES in page

    # Порядок по карточкам: описание 15 минут стоит между своим названием и следующим форматом.
    assert page.index("Звонок на 15 минут") < page.index(FOR_15_MINUTES)
    assert page.index(FOR_15_MINUTES) < page.index("Звонок на 30 минут")
    assert page.index("Звонок на 30 минут") < page.index(FOR_30_MINUTES)


async def test_calendar_shows_the_description_of_the_chosen_format(
    client: httpx.AsyncClient,
) -> None:
    """На шаге даты Гость видит название и описание выбранного Формата, но не чужие."""
    response = await client.get("/book/calendar", params={"event_type": "meeting30"})

    assert response.status_code == 200
    page = response.text

    assert "Звонок на 30 минут" in page
    assert FOR_30_MINUTES in page
    assert FOR_15_MINUTES not in page


async def _confirm_link(client: httpx.AsyncClient, slug: str, *, today: date) -> str:
    """Первая ссылка на шаг подтверждения для этого Формата."""
    for offset in range(1, 15):
        day = (today + timedelta(days=offset)).isoformat()
        response = await client.get("/book/calendar", params={"event_type": slug, "date": day})
        assert response.status_code == 200
        match = SLOT_LINK_RE.search(response.text)
        if match:
            return match.group(1)
    raise AssertionError("Не нашли свободное время в ближайших 14 днях")


async def test_confirm_step_restates_the_chosen_format(
    client: httpx.AsyncClient, today: date
) -> None:
    """На шаге подтверждения Гость видит название, описание и длительность своего Формата."""
    link = await _confirm_link(client, "meeting30", today=today)

    response = await client.get(link)

    assert response.status_code == 200
    page = response.text

    assert "Звонок на 30 минут" in page
    assert FOR_30_MINUTES in page
    assert "30 мин" in page
    assert FOR_15_MINUTES not in page


async def test_showcase_pages_use_the_visitor_vocabulary(
    client: httpx.AsyncClient, today: date, guest_vocabulary: Callable[[str], None]
) -> None:
    """Описания форматов приходят Гостю без служебных слов."""
    link = await _confirm_link(client, "meeting15", today=today)

    pages = [
        (await client.get("/book")).text,
        (await client.get("/book/calendar", params={"event_type": "meeting30"})).text,
        (await client.get(link)).text,
    ]

    for text in pages:
        guest_vocabulary(text)
