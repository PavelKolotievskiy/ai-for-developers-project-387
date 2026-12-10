"""Отказы Гостя в настоящем браузере: занятое время, границы окна записи, ошибки формы.

Отказ проверяют так, как его видит человек: текст называет причину и то, что осталось
поправить, заполненные поля возвращаются в форму, рядом появляется другое свободное время,
а страница подтверждения не выбрасывает Гостя из шага.

Без extra `e2e` и скачанного Chromium файл пропускается: `mise run check` проходит и без браузера.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from datetime import timedelta
from urllib.parse import quote

import pytest

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import Page, expect

pytestmark = pytest.mark.browser

TAKEN_MESSAGE = "Это время уже занято или недоступно."


def _open_confirm(page: Page, slug: str) -> None:
    """Довести Гостя до страницы подтверждения на первом свободном времени дня."""
    page.goto(f"/book/calendar?event_type={slug}")
    expect(page.locator("a.slot")).not_to_have_count(0)
    page.locator("a.slot").first.click()
    expect(page).to_have_url(re.compile(r"/book/confirm"))


def test_taken_time_is_refused_and_another_one_is_offered(
    page_factory: Callable,
    book_first_slot: Callable,
) -> None:
    """Два Гостя на одно время: второму — отказ с другим свободным временем в том же дне."""
    first_page = page_factory()
    booking = book_first_slot(
        first_page,
        guest_name="Первый Гость",
        guest_email="first@example.com",
    )

    second_page = page_factory()
    # starts_at содержит «+00:00»: в адресе «+» значит пробел, поэтому время в адрес кодируем.
    starts_at = quote(booking["starts_at"], safe="")
    second_page.goto(f"/book/confirm?event_type={booking['slug']}&starts_at={starts_at}")
    expect(second_page.locator(".summary-refused")).to_be_visible()
    expect(second_page.locator(".errors")).to_contain_text(TAKEN_MESSAGE)

    alternatives = second_page.locator("select[name='starts_at']")
    expect(alternatives).to_be_visible()
    expect(alternatives.locator("option")).not_to_have_count(0)

    alternatives.select_option(index=0)
    second_page.get_by_label("Имя").fill("Второй Гость")
    second_page.get_by_label("Email").fill("second@example.com")
    second_page.get_by_role("button", name="Подтвердить запись").click()

    expect(second_page.locator("h1")).to_have_text("Вы записаны")
    expect(second_page.locator(".summary-date")).not_to_contain_text(booking["starts_text"])


def test_an_invalid_email_names_the_field_and_keeps_the_answer(
    page: Page,
) -> None:
    """Отказ проверки называет поле и возвращает в форму то, что Гость уже написал."""
    _open_confirm(page, "meeting30")
    page.get_by_label("Имя").fill("Семён")
    # Браузер считает это адресом, сервис — нет: отказ приходит от проверки формы сервиса.
    page.get_by_label("Email").fill("semen@example")
    page.get_by_role("button", name="Подтвердить запись").click()

    expect(page.locator(".errors")).to_contain_text("Email")
    expect(page.get_by_label("Имя")).to_have_value("Семён")
    expect(page.get_by_label("Email")).to_have_value("semen@example")
    expect(page.locator(".progress .active")).to_have_text("Имя и email")


def test_the_browser_itself_does_not_send_an_obviously_broken_email(
    page: Page,
) -> None:
    """Пределы полей живуть и в разметке формы: явную не-почту браузер не отправляет."""
    _open_confirm(page, "meeting30")
    page.get_by_label("Имя").fill("Семён")
    page.get_by_label("Email").fill("semen@")
    page.get_by_role("button", name="Подтвердить запись").click()

    expect(page).to_have_url(re.compile(r"/book/confirm"))
    expect(page.locator(".errors")).to_have_count(0)


def test_dates_outside_the_booking_window_are_explained(
    page: Page,
    today,
    guest_vocabulary: Callable[[str], None],
) -> None:
    """За границей окна записи отказ называет окно, а не выдуманную занятость."""
    far_ahead = (today + timedelta(days=30)).isoformat()
    page.goto(f"/book/calendar?event_type=meeting30&date={far_ahead}")
    expect(page.locator(".alert")).to_contain_text("Окно записи")
    expect(page.locator(".alert")).not_to_contain_text("занято")

    gone = (today - timedelta(days=3)).isoformat()
    page.goto(f"/book/calendar?event_type=meeting30&date={gone}")
    expect(page.locator(".alert")).to_contain_text("Эта дата уже прошла")

    guest_vocabulary(page.inner_text("body"))


def test_a_personal_link_of_an_unknown_booking_is_not_found(page: Page) -> None:
    """Ссылка на Записи, которой нет, не показывает чужую Запись и не роняет сервис."""
    page.goto(f"/book/{uuid.uuid4()}")
    expect(page.locator("h1")).to_have_text("Страница не найдена")
