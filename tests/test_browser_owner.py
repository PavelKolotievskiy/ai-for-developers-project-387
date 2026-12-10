"""Раздел Владельца в настоящем браузере: Форматы, продажа, повестка и закрытость от Гостя.

Владелец ведёт сервис мышью: создаёт Формат, снимает его с продажи и возвращает в продажу,
видит Записи Гостей. Отдельно проверяют, что без общей учётной пары раздела нет, а неподходящая
пара его не открывает.

Без extra `e2e` и скачанного Chromium файл пропускается: `mise run check` проходит и без браузера.
"""

from __future__ import annotations

import re
from base64 import b64encode
from collections.abc import Callable

import pytest

pytest.importorskip("playwright.sync_api")

from playwright.sync_api import Page, expect

pytestmark = pytest.mark.browser

NEW_FORMAT = {
    "slug": "razgovor-o-arhitekture",
    "label": "Разговор об архитектуре",
    "description": (
        "Разговор об архитектуре проекта: разбираем структуру, узкие места и то, "
        "что стоит переделать первыми."
    ),
    "duration_minutes": "45",
}


def _table_row(page: Page, text: str):
    """Строка таблицы, в которой есть этот текст: список Форматов и повестка Владельца."""
    return page.locator("table tbody tr", has_text=text)


def test_owner_area_is_absent_without_the_pair(
    page: Page,
    guest_vocabulary: Callable[[str], None],
) -> None:
    """Без учётной пары в окружении раздела нет: 404, а не предложение входа."""
    response = page.goto("/owner")
    assert response is not None
    assert response.status == 404

    # Ни формы входа, ни списка Форматов: наружу не видно самого раздела.
    body = page.inner_text("body")
    assert "Форматы звонка" not in body
    assert "пароль" not in body.lower()

    # Гостевые страницы о разделе не говорят ни словом.
    page.goto("/")
    guest_vocabulary(page.inner_text("body"))


def test_a_wrong_pair_does_not_open_the_owner_area(
    page_factory: Callable,
    owner_credentials: tuple[str, str],
) -> None:
    """Раздел есть, но пароль не подошёл: 401 и никаких Форматов Владельца."""
    username, _ = owner_credentials
    wrong_token = b64encode(f"{username}:not-the-pair".encode()).decode("ascii")
    page = page_factory(extra_http_headers={"Authorization": f"Basic {wrong_token}"})

    response = page.goto("/owner")
    assert response is not None
    assert response.status == 401
    assert "Basic" in response.headers.get("www-authenticate", "")

    body = page.inner_text("body")
    assert "Форматы звонка" not in body


def test_owner_creates_a_format_and_the_guest_can_book_it(
    owner_page: Page,
    page_factory: Callable,
    guest_vocabulary: Callable[[str], None],
) -> None:
    """Владелец создаёт Формат своей мышью — Гость тут же может выбрать его время."""
    owner_page.goto("/owner")
    expect(owner_page.locator("h1")).to_have_text("Форматы звонка")

    owner_page.get_by_label("Slug").fill(NEW_FORMAT["slug"])
    owner_page.get_by_label("Название").fill(NEW_FORMAT["label"])
    owner_page.get_by_label("Описание для Гостя").fill(NEW_FORMAT["description"])
    owner_page.get_by_label("Длительность, минут").fill(NEW_FORMAT["duration_minutes"])
    owner_page.get_by_role("button", name="Создать Формат").click()

    expect(owner_page).to_have_url(re.compile(r"/owner$"))
    expect(_table_row(owner_page, NEW_FORMAT["slug"])).to_contain_text("в продаже")

    guest = page_factory()
    guest.goto("/book")
    expect(guest.get_by_role("link", name=NEW_FORMAT["label"])).to_be_visible()
    guest.goto(f"/book/calendar?event_type={NEW_FORMAT['slug']}")
    expect(guest.locator("a.slot")).not_to_have_count(0)
    guest_vocabulary(guest.inner_text("body"))


def test_owner_retires_a_format_and_the_guest_stops_seeing_it(
    owner_page: Page,
    page_factory: Callable,
    seeded_formats: dict[str, str],
) -> None:
    """Снять с продажи — значит убрать Формат от Гостя, не удалив его из своего списка."""
    slug = "meeting15"
    label = seeded_formats[slug]
    owner_page.goto("/owner")
    row = _table_row(owner_page, slug)

    row.get_by_role("button", name="Снять с продажи").click()
    expect(row.locator(".flag-off-sale")).to_be_visible()

    guest = page_factory()
    guest.goto("/book")
    expect(guest.get_by_role("link", name=label)).to_have_count(0)
    guest.goto(f"/book/calendar?event_type={slug}")
    expect(guest.locator(".alert")).to_contain_text("больше не предлагается")

    row.get_by_role("button", name="Вернуть в продажу").click()
    expect(row.locator(".flag-sale")).to_be_visible()
    guest.goto("/book")
    expect(guest.get_by_role("link", name=label)).to_be_visible()


def test_owner_sees_the_guest_booking_in_the_schedule(
    page_factory: Callable,
    owner_page: Page,
    book_first_slot: Callable,
) -> None:
    """Запись Гостя попадает в повестку Владельца со всеми контактами и ссылкой Гостя."""
    guest = page_factory()
    booking = book_first_slot(
        guest,
        guest_name="Пётр",
        guest_email="petr@example.com",
        guest_comment="Про переезд на PostgreSQL",
    )

    owner_page.goto("/owner/bookings")
    expect(owner_page.locator("h1")).to_have_text("Предстоящие звонки")
    row = _table_row(owner_page, "petr@example.com")
    expect(row).to_contain_text("Пётр")
    expect(row).to_contain_text(booking["starts_text"])
    expect(row).to_contain_text("Про переезд на PostgreSQL")

    row.get_by_role("link").click()
    expect(owner_page.locator("h1")).to_have_text("Вы записаны")
