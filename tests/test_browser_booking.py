"""Гость записывается в настоящем браузере: от главной страницы до личной ссылки.

HTTP-проверки смотрят ответы сервиса. Эти смотрят на путь человека: ссылки шагов ведут
туда, куда обещают, форму можно заполнить и отправить, подтверждение открывается по личной
ссылке отдельно, а занятое время исчезает из календаря.

Без extra `e2e` и скачанного Chromium файл пропускается: `mise run check` проходит и без браузера.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import pytest

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import Page, expect

pytestmark = pytest.mark.browser

GUEST_NAME = "Аня Петрова"
GUEST_EMAIL = "anya@example.com"
GUEST_COMMENT = "Хочу обсудить план обучения"


def test_home_page_leads_the_guest_to_the_first_step(
    page: Page,
    seeded_formats: dict[str, str],
    guest_vocabulary: Callable[[str], None],
) -> None:
    """Главная обещает запись и ведёт на выбор Формата, не теряя слов Гостя."""
    page.goto("/")
    expect(page).to_have_title("Календарь звонков")
    expect(page.get_by_role("heading", level=1)).to_have_text("Календарь звонков")

    page.get_by_role("link", name="Записаться").first.click()
    expect(page).to_have_url(re.compile(r"/book$"))
    expect(page.get_by_role("heading", level=1)).to_have_text("Шаг 1. Формат звонка")
    for label in seeded_formats.values():
        expect(page.get_by_role("link", name=label)).to_be_visible()

    guest_vocabulary(page.inner_text("body"))


def test_guest_walks_the_four_steps_and_keeps_a_personal_link(
    page: Page,
    page_factory: Callable,
    book_first_slot: Callable,
    guest_vocabulary: Callable[[str], None],
) -> None:
    """Полный путь Гостя: Формат, время, имя и email — и рабочая личная ссылка Записи."""
    booking = book_first_slot(
        page,
        guest_name=GUEST_NAME,
        guest_email=GUEST_EMAIL,
        guest_comment=GUEST_COMMENT,
    )

    expect(page.locator("h1")).to_have_text("Вы записаны")
    expect(page.locator(".summary-date")).to_contain_text(booking["starts_text"])
    expect(page.get_by_text(GUEST_COMMENT)).to_be_visible()
    guest_vocabulary(page.inner_text("body"))

    # Личную ссылку открывают с другого устройства и без истории браузера.
    fresh_page = page_factory()
    fresh_page.goto(booking["personal_url"])
    expect(fresh_page.locator("h1")).to_have_text("Вы записаны")
    expect(fresh_page.get_by_text(GUEST_NAME)).to_be_visible()
    expect(fresh_page.get_by_text(booking["starts_text"])).to_be_visible()
    guest_vocabulary(fresh_page.inner_text("body"))


def test_booked_time_leaves_the_calendar(
    page: Page,
    page_factory: Callable,
    book_first_slot: Callable,
) -> None:
    """Занятое время больше не предлагается: в календаре того же дня его уже нет."""
    booking = book_first_slot(page)

    other_guest = page_factory()
    other_guest.goto(f"/book/calendar?event_type={booking['slug']}&date={booking['date']}")
    expect(other_guest.locator("a.slot")).not_to_have_count(0)
    expect(other_guest.locator("a.slot", has_text=booking["starts_text"])).to_have_count(0)
