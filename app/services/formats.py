"""Владелец ведёт справочник Форматов звонка: создаёт, правит, снимает с продажи.

Slug — канонический адрес Формата: его выбирает Владелец и позже не меняет, поэтому
занятый slug — отказ с человеческим текстом, а не сообщение об ограничении базы.
Проверка сервиса — первая линия, уникальность `event_types.slug` — невидимая вторая
на случай гонки двух созданий.

Правка меняет название, описание и длительность, но не slug: по slug уже живут ссылки
Гостя. Снятие с продажи (`is_active=False`) убирает Формат из гостевого выбора и не трогает
его Записи: интервал Записи — собственное значение Записи.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import EventType

__all__ = [
    "SLUG_TAKEN_MESSAGE",
    "FormatError",
    "SlugAlreadyUsedError",
    "create_event_type",
    "set_on_sale",
    "slug_is_taken",
    "update_event_type",
]

#: Отказ для Владельца: имена ограничений базы сюда не попадают, текст говорит
#: языком термина «Slug» (GLOSSARY вычёркивает «идентификатор формата»).
SLUG_TAKEN_MESSAGE = (
    "этот slug уже занят другим Форматом — выберите другой: адрес Формата "
    "в ссылке Гостя должен оставаться уникальным"
)


class FormatError(Exception):
    """Отказ создания Формата с готовым текстом для Владельца."""


class SlugAlreadyUsedError(FormatError):
    """Slug занят: ссылка Гостя на Формат должна оставаться уникальной."""


async def slug_is_taken(session: AsyncSession, slug: str) -> bool:
    """Первая линия проверки: этот slug уже числится в справочнике форматов."""
    found = await session.scalar(select(EventType.id).where(EventType.slug == slug))
    return found is not None


async def create_event_type(
    session: AsyncSession,
    *,
    slug: str,
    label: str,
    description: str,
    duration_minutes: int,
) -> EventType:
    """Добавляет Формат звонка в справочник.

    Занятый slug даёт `SlugAlreadyUsedError` с человеческим текстом — Владелец не
    видит имён ограничений базы.
    """
    if await slug_is_taken(session, slug):
        raise SlugAlreadyUsedError(SLUG_TAKEN_MESSAGE)

    event_type = EventType(
        slug=slug,
        label=label,
        description=description,
        duration_minutes=duration_minutes,
    )
    session.add(event_type)
    try:
        await session.commit()
    except IntegrityError as error:
        # Гонка двух созданий: базу спасает уникальность slug, Владельцу — тот же текст.
        await session.rollback()
        raise SlugAlreadyUsedError(SLUG_TAKEN_MESSAGE) from error
    await session.refresh(event_type)
    return event_type


async def update_event_type(
    session: AsyncSession,
    event_type: EventType,
    *,
    label: str,
    description: str,
    duration_minutes: int,
) -> EventType:
    """Правит Формат: название, описание, длительность. Slug не меняется вовсе.

    Slug — адрес в ссылке Гостя, его правка обнулила бы ссылки, уже данные в почте и
    закладках. Длительность здесь же: она влияет только на новые предложения Свободного
    времени, интервалы существующих Записей этого Формата остаются их собственными.
    """
    event_type.label = label
    event_type.description = description
    event_type.duration_minutes = duration_minutes
    await session.commit()
    await session.refresh(event_type)
    return event_type


async def set_on_sale(session: AsyncSession, event_type: EventType, *, on_sale: bool) -> EventType:
    """Снимает Формат с продажи или возвращает его в продажу.

    Снятие — деактивация, а не удаление: ни Записей Формата, ни его slug не теряется,
    поэтому в продажу Формат возвращается той же обратной операцией.
    """
    event_type.is_active = on_sale
    await session.commit()
    await session.refresh(event_type)
    return event_type
