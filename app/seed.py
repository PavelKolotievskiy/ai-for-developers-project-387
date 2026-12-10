from __future__ import annotations

from datetime import time

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AvailabilityRule, EventType

# Справочник форматов для сида и миграции 0001: тут только те колонки,
# которые существуют на момент создания таблицы.
EVENT_TYPE_ROWS: list[dict] = [
    {"slug": "meeting15", "label": "Звонок на 15 минут", "duration_minutes": 15},
    {"slug": "meeting30", "label": "Звонок на 30 минут", "duration_minutes": 30},
]

# Описания форматов для витрины Гостя. Один источник текста и для нового сида,
# и для заполнения уже существующих строк (миграция 0002).
EVENT_TYPE_DESCRIPTIONS: dict[str, str] = {
    "meeting15": (
        "Короткий разговор на 15 минут: один вопрос, быстрая сверка планов или первое "
        "знакомство. Хватает, чтобы обсудить одну тему и договориться о следующих шагах."
    ),
    "meeting30": (
        "Разговор на 30 минут, когда нужно разобрать тему целиком: несколько вопросов, "
        "детали и варианты решения. Хватает, чтобы спокойно всё обсудить и решить, "
        "что делать дальше."
    ),
}

# Понедельник–пятница, 09:00–12:00 и 14:00–18:00 локального времени владельца
AVAILABILITY_ROWS: list[dict] = [
    {"weekday": weekday, "starts_at": time(9, 0), "ends_at": time(12, 0)} for weekday in range(5)
] + [{"weekday": weekday, "starts_at": time(14, 0), "ends_at": time(18, 0)} for weekday in range(5)]


async def seed_defaults(session: AsyncSession) -> bool:
    """Заполняет справочники при первом запуске. Возвращает True, если что-то добавили."""
    existing = await session.scalar(select(func.count()).select_from(EventType))
    if existing:
        return False

    session.add_all(
        [
            EventType(**row, description=EVENT_TYPE_DESCRIPTIONS.get(row["slug"]))
            for row in EVENT_TYPE_ROWS
        ]
    )
    session.add_all([AvailabilityRule(**row) for row in AVAILABILITY_ROWS])
    await session.commit()
    return True
