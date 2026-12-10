"""Другие свободные начала того же дня рядом с сорванным моментом.

Список замены — часть расчёта Свободного времени, а не разметки страницы: его дают
и страница подтверждения с отказом, и проверка отказа. Один источник порядка и длины
списка.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from .slots import Slot

__all__ = [
    "OTHER_STARTS_SHOWN",
    "nearest_free_starts",
]

#: Сколько ближайших свободных начал этого дня предлагаем Гостю на странице отказа.
OTHER_STARTS_SHOWN = 6


def nearest_free_starts(
    starts: Sequence[Slot],
    attempted: datetime,
    *,
    shown: int = OTHER_STARTS_SHOWN,
) -> list[Slot]:
    """Ближайшие к сорванному моменту свободные начала того же дня — по хронологии."""
    nearest = sorted(starts, key=lambda slot: abs((slot.starts_at - attempted).total_seconds()))
    return sorted(nearest[:shown], key=lambda slot: slot.starts_at)
