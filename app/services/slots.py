from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..time_utils import UTC, date_local, now_utc, to_utc

MINUTES_PER_DAY = 24 * 60


@dataclass(frozen=True, slots=True)
class Rule:
    """Окно доступности владельца в локальном времени."""

    weekday: int
    starts_at: time
    ends_at: time


@dataclass(frozen=True, slots=True)
class Span:
    """Занятый промежуток (UTC)."""

    starts_at: datetime
    ends_at: datetime


@dataclass(frozen=True, slots=True)
class Slot:
    """Свободный слот (UTC)."""

    starts_at: datetime
    ends_at: datetime
    duration_minutes: int

    @property
    def label(self) -> str:
        return self.starts_at.strftime("%H:%M")


@dataclass(frozen=True, slots=True)
class SlotOptions:
    step_minutes: int = 5
    lead_minutes: int = 30


@dataclass(frozen=True, slots=True)
class DayWindow:
    """Рабочее окно конкретного дня в UTC."""

    starts_at: datetime
    ends_at: datetime

    @property
    def duration_minutes(self) -> int:
        return int((self.ends_at - self.starts_at).total_seconds() // 60)


@dataclass(frozen=True, slots=True)
class _Taken:
    spans: list[Span] = field(default_factory=list)

    def overlaps(self, starts_at: datetime, ends_at: datetime) -> bool:
        return any(starts_at < span.ends_at and ends_at > span.starts_at for span in self.spans)


def windows_for_day(day: date, rules: Sequence[Rule], tz: ZoneInfo) -> list[DayWindow]:
    """Переводит правила доступности дня в UTC-окна."""
    windows: list[DayWindow] = []
    for rule in rules:
        if rule.weekday != day.weekday():
            continue
        starts_at = datetime.combine(day, rule.starts_at, tzinfo=tz).astimezone(UTC)
        ends_at = datetime.combine(day, rule.ends_at, tzinfo=tz).astimezone(UTC)
        if ends_at > starts_at:
            windows.append(DayWindow(starts_at=starts_at, ends_at=ends_at))
    return sorted(windows, key=lambda window: window.starts_at)


def next_available_day(start: date, rules: Sequence[Rule], *, horizon_days: int) -> date | None:
    """Ближайший день окна записи, в который владелец принимает звонки.

    Горизонт считают включительно: `horizon_days=14` — это смещения 0..13 от `start`.
    """
    weekdays = {rule.weekday for rule in rules}
    if not weekdays:
        return None
    for offset in range(horizon_days):
        day = start + timedelta(days=offset)
        if day.weekday() in weekdays:
            return day
    return None


def find_free_slots(
    *,
    day: date,
    rules: Sequence[Rule],
    duration_minutes: int,
    tz: ZoneInfo,
    horizon_days: int,
    bookings: Sequence[Span] = (),
    options: SlotOptions = SlotOptions(),
    now: datetime | None = None,
) -> list[Slot]:
    """Считает свободные слоты дня с учётом занятости и запаса времени.

    `now` — момент, от которого считают окно записи и запас старта; если его не передали,
    берётся текущее время (`now_utc`).

    Горизонт считают включительно: `horizon_days=14` — это сегодняшний день и 13 следующих.
    """
    if duration_minutes <= 0:
        raise ValueError("duration_minutes должен быть положительным")
    if options.step_minutes <= 0:
        raise ValueError("step_minutes должен быть положительным")

    moment = to_utc(now) if now is not None else to_utc(now_utc())
    # Окно записи начинается сегодня включительно: горизонт 14 — это смещения 0..13.
    latest_day = date_local(moment, tz) + timedelta(days=horizon_days - 1)
    if day > latest_day:
        return []

    earliest_start = moment + timedelta(minutes=options.lead_minutes)
    duration = timedelta(minutes=duration_minutes)
    step = timedelta(minutes=options.step_minutes)
    taken = _Taken(spans=[Span(to_utc(b.starts_at), to_utc(b.ends_at)) for b in bookings])

    slots: list[Slot] = []
    for window in windows_for_day(day, rules, tz):
        cursor = window.starts_at
        while cursor + duration <= window.ends_at:
            ends_at = cursor + duration
            if cursor >= earliest_start and not taken.overlaps(cursor, ends_at):
                slots.append(
                    Slot(starts_at=cursor, ends_at=ends_at, duration_minutes=duration_minutes)
                )
            cursor += step
    return slots


def is_free(slot_start: datetime, slots: Sequence[Slot]) -> bool:
    """Проверяет, что начало слота совпадает с одним из предложенных."""
    starts_at = to_utc(slot_start)
    return any(slot.starts_at == starts_at for slot in slots)
