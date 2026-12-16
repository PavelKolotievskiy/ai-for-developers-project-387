"""Раскладка сегодняшнего дня на свободные, занятые и недоступные промежутки.

Главная страница показывает время дня тремя состояниями (GLOSSARY.md):

* **свободно** — в этот момент можно начать Звонок выбранного Формата;
* **занято** — время пересекается с чужой подтверждённой Записью;
* **недоступно** — начать Звонок нельзя: время прошло, ближе запаса или Формат
  не помещается до Занятого времени либо до конца Окна доступности.

Свободные начала берутся только из `find_free_slots` — той же функции, что кормит
календарь, поэтому главная и шаг 2 не могут разойтись. Записи для «занято» и окна
доступности сервис `today_schedule` читает один раз на день, а не на каждый Формат.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import EventType
from ..time_utils import date_local, get_timezone, to_utc
from .bookings import load_rules, slot_options, spans_in_range
from .slots import (
    DayWindow,
    Rule,
    Slot,
    SlotOptions,
    Span,
    find_free_slots,
    windows_for_day,
)

__all__ = [
    "FREE",
    "OCCUPIED",
    "UNAVAILABLE",
    "DayInterval",
    "DayScheduleRow",
    "layout_day",
    "today_schedule",
]

#: Состояния времени дня. Словом их называют шаблон и глоссарий, а не цвет.
FREE = "free"
OCCUPIED = "occupied"
UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class DayInterval:
    """Промежуток дня одного состояния; моменты — в UTC."""

    starts_at: datetime
    ends_at: datetime
    state: str


@dataclass(frozen=True, slots=True)
class DayScheduleRow:
    """Строка Формата: его промежутки, сгруппированные по состоянию."""

    event_type: EventType
    free: tuple[DayInterval, ...]
    occupied: tuple[DayInterval, ...]
    unavailable: tuple[DayInterval, ...]

    @property
    def has_free(self) -> bool:
        return bool(self.free)


def _merge(intervals: Sequence[DayInterval]) -> list[DayInterval]:
    """Склеивает пересекающиеся и идущие встык промежутки одного состояния."""
    merged: list[DayInterval] = []
    for interval in sorted(intervals, key=lambda item: (item.starts_at, item.ends_at)):
        last = merged[-1] if merged else None
        if last is not None and last.state == interval.state and interval.starts_at <= last.ends_at:
            merged[-1] = DayInterval(
                starts_at=last.starts_at,
                ends_at=max(last.ends_at, interval.ends_at),
                state=last.state,
            )
        else:
            merged.append(interval)
    return merged


def _free_intervals(
    slots: Sequence[Slot], duration_minutes: int, *, step_minutes: int
) -> list[DayInterval]:
    """Максимальные ряды подряд идущих свободных начал.

    Промежуток тянется от первого начала до «последнее начало + длительность
    Формата»: внутри него Гость может выбрать любое из предложенных начал.
    """
    starts = sorted({slot.starts_at for slot in slots})
    if not starts:
        return []

    duration = timedelta(minutes=duration_minutes)
    step = timedelta(minutes=step_minutes)
    intervals: list[DayInterval] = []
    first = previous = starts[0]
    for starts_at in starts[1:]:
        if starts_at - previous != step:
            intervals.append(DayInterval(first, previous + duration, FREE))
            first = starts_at
        previous = starts_at
    intervals.append(DayInterval(first, previous + duration, FREE))
    return intervals


def _occupied_intervals(
    windows: Sequence[DayWindow], bookings: Sequence[Span], *, earliest_start: datetime
) -> list[DayInterval]:
    """Пересечения окон доступности с Записями, обрезанные окном и запасом времени.

    Нижняя граница — `max(сейчас + запас, начало окна)`: сгоревшая по запасу часть
    Записи временем «занято» не называется (тикет #15).
    """
    intervals: list[DayInterval] = []
    for window in windows:
        for booking in bookings:
            starts_at = max(booking.starts_at, window.starts_at, earliest_start)
            ends_at = min(booking.ends_at, window.ends_at)
            if starts_at < ends_at:
                intervals.append(DayInterval(starts_at, ends_at, OCCUPIED))
    return _merge(intervals)


def _subtract(
    intervals: Sequence[DayInterval], blockers: Sequence[DayInterval]
) -> list[DayInterval]:
    """Вырезает из промежутков пересечения с блокерами.

    Занятая Запись может попасть внутрь свободного промежутка, если шаг сетки не
    совпадает с длительностью Формата: `find_free_slots` уже не предлагает старты,
    пересекающие Запись, но склейка соседних начал по шагу всё равно проходит через
    занятое время. После вычитания свободный промежуток не накрывает «Занято».
    """
    result: list[DayInterval] = []
    for interval in intervals:
        pieces = [interval]
        for blocker in blockers:
            next_pieces: list[DayInterval] = []
            for piece in pieces:
                if blocker.ends_at <= piece.starts_at or blocker.starts_at >= piece.ends_at:
                    next_pieces.append(piece)
                    continue
                if piece.starts_at < blocker.starts_at:
                    next_pieces.append(DayInterval(piece.starts_at, blocker.starts_at, piece.state))
                if blocker.ends_at < piece.ends_at:
                    next_pieces.append(DayInterval(blocker.ends_at, piece.ends_at, piece.state))
            pieces = next_pieces
        result.extend(pieces)
    return result


def _unavailable_intervals(
    windows: Sequence[DayWindow], taken: Sequence[DayInterval]
) -> list[DayInterval]:
    """Дополнение свободных и занятых промежутков внутри каждого окна доступности."""
    intervals: list[DayInterval] = []
    for window in windows:
        busy = sorted(
            (
                DayInterval(
                    starts_at=max(interval.starts_at, window.starts_at),
                    ends_at=min(interval.ends_at, window.ends_at),
                    state=UNAVAILABLE,
                )
                for interval in taken
                if interval.starts_at < window.ends_at and interval.ends_at > window.starts_at
            ),
            key=lambda item: item.starts_at,
        )
        cursor = window.starts_at
        for interval in busy:
            if interval.starts_at > cursor:
                intervals.append(DayInterval(cursor, interval.starts_at, UNAVAILABLE))
            cursor = max(cursor, interval.ends_at)
        if cursor < window.ends_at:
            intervals.append(DayInterval(cursor, window.ends_at, UNAVAILABLE))
    return _merge(intervals)


def layout_day(
    *,
    day: date,
    rules: Sequence[Rule],
    duration_minutes: int,
    tz: ZoneInfo,
    horizon_days: int,
    bookings: Sequence[Span] = (),
    options: SlotOptions,
    now: datetime,
) -> tuple[DayInterval, ...]:
    """Раскладывает день на промежутки трёх состояний по возрастанию времени.

    Чистая функция: всё, что нужно для ответа, приходит параметрами — окна дня,
    Записи, длительность Формата, настройки сетки и запаса и момент «сейчас».
    """
    windows = windows_for_day(day, rules, tz)
    if not windows:
        return ()

    moment = to_utc(now)
    slots = find_free_slots(
        day=day,
        rules=rules,
        duration_minutes=duration_minutes,
        tz=tz,
        horizon_days=horizon_days,
        bookings=bookings,
        options=options,
        now=moment,
    )
    occupied = _occupied_intervals(
        windows,
        bookings,
        earliest_start=moment + timedelta(minutes=options.lead_minutes),
    )
    free = _subtract(
        _free_intervals(slots, duration_minutes, step_minutes=options.step_minutes),
        occupied,
    )
    unavailable = _unavailable_intervals(windows, [*free, *occupied])
    return tuple(_merge([*free, *occupied, *unavailable]))


async def today_schedule(
    session: AsyncSession,
    event_types: Sequence[EventType],
    *,
    moment: datetime,
) -> list[DayScheduleRow]:
    """По строке на Формат в продаже: сегодняшние промежутки трёх состояний.

    Правила доступности и занятость читаются один раз на весь день, а не на каждый
    Формат. Снятые с продажи Форматы в строки не попадают: Гость не должен видеть
    то, что Владелец больше не предлагает.
    """
    settings = get_settings()
    tz = get_timezone(settings.timezone)
    day = date_local(moment, tz)
    rules = await load_rules(session)
    bookings = await spans_in_range(session, day, day)
    options = slot_options(settings)

    rows: list[DayScheduleRow] = []
    for event_type in event_types:
        if not event_type.is_active:
            continue
        intervals = layout_day(
            day=day,
            rules=rules,
            duration_minutes=event_type.duration_minutes,
            tz=tz,
            horizon_days=settings.booking_horizon_days,
            bookings=bookings,
            options=options,
            now=moment,
        )
        rows.append(
            DayScheduleRow(
                event_type=event_type,
                free=tuple(interval for interval in intervals if interval.state == FREE),
                occupied=tuple(interval for interval in intervals if interval.state == OCCUPIED),
                unavailable=tuple(
                    interval for interval in intervals if interval.state == UNAVAILABLE
                ),
            )
        )
    return rows
