"""Самопроверка сторожа гостевого словаря: основы ловит, гостевые тексты не трогает.

Сторож (`tests/conftest.py::guest_vocabulary`) бессмысленен, если не ловит слово
в другой форме и регистре: проверка обязана ловить «Владельца» с основой «владел».
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

# Каждая строка содержит одну из служебных основ — в другой форме и не с маленькой буквы.
SERVICE_TEXTS = (
    "Это страница Владельца сервиса.",
    "Ваш слот забронирован.",
    "Слоты закончились на сегодня.",
    "Начнётся встреча в десять.",
    "Тип события: короткий звонок.",
    "Предстоящие события этой недели.",
)

# Так говорят страницы Гостя: сторож не имеет права их валить.
GUEST_TEXTS = (
    "Вы записаны. Ближайшее свободное время — 10:00, Формат звонка выбран.",
    "Это время уже занято или недоступно. Выберите другое время.",
)


def test_guard_catches_service_words_in_any_form_and_case(
    guest_vocabulary: Callable[[str], None],
) -> None:
    for page in SERVICE_TEXTS:
        with pytest.raises(AssertionError):
            guest_vocabulary(page)


def test_guard_leaves_guest_wording_alone(guest_vocabulary: Callable[[str], None]) -> None:
    for page in GUEST_TEXTS:
        guest_vocabulary(page)
