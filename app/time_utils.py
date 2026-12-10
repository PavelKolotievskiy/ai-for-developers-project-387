from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

UTC = UTC

WEEKDAY_NAMES = (
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
)


def get_timezone(name: str | ZoneInfo) -> ZoneInfo:
    """Часовой пояс по имени; готовый ZoneInfo принимается как есть."""
    return name if isinstance(name, ZoneInfo) else ZoneInfo(name)


def now_utc() -> datetime:
    """Текущий момент в UTC.

    Единственная точка приложения, которая смотрит в системные часы: весь остальной код
    получает момент параметром (`now=`/`moment=`) либо через эту функцию. Тесты подменяют
    её и тем самым фиксируют «сейчас» (см. `tests/conftest.py`).
    """
    return datetime.now(UTC)


def to_utc(value: datetime) -> datetime:
    """Приводит datetime к UTC. Naive-значения считаются UTC (так хранит SQLite)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def to_local(value: datetime, tz_name: str | ZoneInfo) -> datetime:
    return to_utc(value).astimezone(get_timezone(tz_name))


def date_local(moment: datetime, tz_name: str | ZoneInfo) -> date:
    """Дата заданного момента в часовом поясе Владельца (имя или ZoneInfo)."""
    return to_utc(moment).astimezone(get_timezone(tz_name)).date()


def today_local(tz_name: str) -> date:
    """Сегодня по часам: дата текущего момента в часовом поясе Владельца."""
    return date_local(now_utc(), tz_name)


def iso_utc(value: datetime) -> str:
    return to_utc(value).isoformat()


def parse_utc(value: str, tz_name: str = "UTC") -> datetime:
    """Разбирает ISO-дату. Naive-значения трактуются как локальное время владельца."""
    raw = value.strip()
    if raw.endswith("Z"):
        raw = f"{raw[:-1]}+00:00"
    parsed = datetime.fromisoformat(raw)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=get_timezone(tz_name))
    return parsed.astimezone(UTC)


def parse_date(value: str) -> date:
    return date.fromisoformat(value.strip())


def weekday_name(value: date) -> str:
    return WEEKDAY_NAMES[value.weekday()]
