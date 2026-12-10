"""Окно записи: границы и поиск открытого дня — служебная логика, не деталь маршрута.

Границы читаются из настроек (`booking_horizon_days`), дни считаются по локальному
календарю Владельца через `date_local`. Маршрут календаря только берёт `first_day`
и `last_day` и называет их Гостю.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from ..config import Settings, get_settings
from ..time_utils import date_local
from .slots import Rule, next_available_day

__all__ = [
    "BookingWindow",
    "booking_window",
    "nearest_open_day",
]


@dataclass(frozen=True, slots=True)
class BookingWindow:
    """Первый и последний день, открытые Гостю для записи."""

    first_day: date
    last_day: date

    def __contains__(self, day: object) -> bool:
        return isinstance(day, date) and self.first_day <= day <= self.last_day

    @property
    def days(self) -> int:
        """Число дней окна включительно."""
        return (self.last_day - self.first_day).days + 1


def booking_window(*, now: datetime, settings: Settings | None = None) -> BookingWindow:
    """Окно записи от заданного момента: сегодняшний день и горизонт следующих дней."""
    settings = settings or get_settings()
    first_day = date_local(now, settings.timezone)
    return BookingWindow(
        first_day=first_day,
        last_day=first_day + timedelta(days=settings.booking_horizon_days - 1),
    )


def nearest_open_day(day: date, *, window: BookingWindow, rules: Sequence[Rule]) -> date | None:
    """Ближайший день приёма не раньше `day` и не позже границы окна записи.

    Выходной и день вне часов приёма пропускаются: ищем по правилам доступности,
    как это делает календарь. День позади окна сдвигается к началу окна.
    """
    start = max(day, window.first_day)
    if start > window.last_day:
        return None
    horizon_days = window.last_day.toordinal() - start.toordinal() + 1
    return next_available_day(start, rules, horizon_days=horizon_days)
