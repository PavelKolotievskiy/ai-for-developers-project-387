from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import EventType
from ..time_utils import get_timezone, now_utc, to_utc
from .booking_window import booking_window
from .bookings import load_rules, slot_options, spans_in_range
from .slots import Rule, Slot, find_free_slots, windows_for_day

__all__ = [
    "AvailabilityWindow",
    "FreeMoment",
    "longest_window_minutes",
    "nearest_free_time",
    "summarize_rules",
]

WEEKDAY_SHORT = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")


@dataclass(frozen=True, slots=True)
class AvailabilityWindow:
    """Одинаковые окна доступности, свёрнутые в диапазон дней недели."""

    days: str
    starts_at: time
    ends_at: time

    @property
    def label(self) -> str:
        return f"{self.starts_at:%H:%M}–{self.ends_at:%H:%M}"


@dataclass(frozen=True, slots=True)
class FreeMoment:
    """Ближайший свободный момент и формат звонка, который в него помещается."""

    day: str
    slot: Slot
    event_type: EventType


def summarize_rules(rules: Sequence[Rule]) -> list[AvailabilityWindow]:
    """Превращает правила доступности в «пн–пт, 09:00–12:00»-подобные окна."""
    days_by_time: dict[tuple[time, time], set[int]] = {}
    for rule in rules:
        days_by_time.setdefault((rule.starts_at, rule.ends_at), set()).add(rule.weekday)

    windows = [
        AvailabilityWindow(
            days=_days_label(weekdays),
            starts_at=starts_at,
            ends_at=ends_at,
        )
        for (starts_at, ends_at), weekdays in days_by_time.items()
        if weekdays
    ]
    return sorted(windows, key=lambda window: (window.starts_at, window.ends_at, window.days))


def _days_label(weekdays: set[int]) -> str:
    """Непрерывный ряд дней — «пн–пт», разрозненные — «пн, ср»."""
    ordered = sorted(weekdays)
    parts: list[str] = []
    run_start = previous = ordered[0]
    for weekday in ordered[1:]:
        if weekday == previous + 1:
            previous = weekday
            continue
        parts.append(_run_label(run_start, previous))
        run_start = previous = weekday
    parts.append(_run_label(run_start, previous))
    return ", ".join(parts)


def _run_label(first: int, last: int) -> str:
    if first == last:
        return WEEKDAY_SHORT[first]
    return f"{WEEKDAY_SHORT[first]}–{WEEKDAY_SHORT[last]}"


async def longest_window_minutes(session: AsyncSession, *, first_day: date) -> int:
    """Длина самого длинного Окна доступности недели — предел длительности Формата.

    Формат длиннее этого предела не попадёт ни в одно Окно доступности ни в один день:
    Свободного времени у него не будет никогда. Раздел Владельца считает предел по
    тем же правилам доступности, что и календарь Гостя (`windows_for_day`), и предупреждает
    Владельца заранее. Неделя начинается с `first_day` и потому закрывает все семь дней.
    """
    rules = await load_rules(session)
    if not rules:
        return 0

    tz = get_timezone(get_settings().timezone)
    return max(
        (
            window.duration_minutes
            for offset in range(7)
            for window in windows_for_day(first_day + timedelta(days=offset), rules, tz)
        ),
        default=0,
    )


async def nearest_free_time(
    session: AsyncSession,
    event_types: Sequence[EventType],
    *,
    moment: datetime | None = None,
) -> FreeMoment | None:
    """Ближайший свободный момент в Окне записи по всем форматам звонка сразу.

    Границу поиска задаёт тот же горизонт записи, что и календарь с расчётом
    Свободного времени. Самый ранний старт; если в него помещаются оба формата —
    более короткий.

    Снятый с продажи Формат в поиске не участвует: Гость не должен получить момент,
    который ему не предложить.
    """
    if not event_types:
        return None

    settings = get_settings()
    tz: ZoneInfo = get_timezone(settings.timezone)
    rules = await load_rules(session)
    if not rules:
        return None

    now = to_utc(moment) if moment is not None else now_utc()
    # Границу поиска задаёт Окно записи из настроек — тот же расчёт, что у календаря.
    window = booking_window(now=now, settings=settings)
    first_day, last_day = window.first_day, window.last_day
    spans = await spans_in_range(session, first_day, last_day)
    options = slot_options(settings)
    ordered_types = sorted(
        (event_type for event_type in event_types if event_type.is_active),
        key=lambda event_type: event_type.duration_minutes,
    )

    day = first_day
    while day <= last_day:
        for event_type in ordered_types:
            slots = find_free_slots(
                day=day,
                rules=rules,
                duration_minutes=event_type.duration_minutes,
                tz=tz,
                bookings=spans,
                options=options,
                now=now,
                horizon_days=settings.booking_horizon_days,
            )
            if slots:
                return FreeMoment(day=day.isoformat(), slot=slots[0], event_type=event_type)
        day += timedelta(days=1)

    return None
