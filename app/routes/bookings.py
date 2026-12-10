from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Path, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import EventType
from ..schemas import BookingForm
from ..services import (
    BookingError,
    BookingWindowError,
    Slot,
    SlotUnavailableError,
    booking_window,
    create_booking,
    ensure_slot_free,
    format_is_retired,
    free_slots,
    get_booking,
    get_event_type,
    humanize_errors,
    load_rules,
    nearest_free_starts,
    nearest_open_day,
    rules_of,
)
from ..templating import render, url
from ..time_utils import date_local, parse_date, parse_utc, weekday_name
from .pages import SessionDep, page_context

router = APIRouter(prefix="/book")

# Правила гостевой формы — из схемы: тексты отказов и пределы полей в одном месте.
FORM_RULES = rules_of(BookingForm)

BAD_TIME_MESSAGE = "Некорректное время. Выберите его в календаре."

# Отказ Гостю, который пришёл к Формату, недоступному для записи: оба текста ведут на
# список Форматов звонка (страница выбора — она и есть список).
UNKNOWN_FORMAT_MESSAGE = "Неизвестный формат звонка. Выберите один из предложенных."
RETIRED_FORMAT_MESSAGE = (
    "Этот Формат звонка больше не предлагается: выберите другой из списка ниже."
)

ContextDep = Annotated[dict, Depends(page_context)]


async def _format_unavailable(
    request: Request, ctx: dict, session: AsyncSession, slug: str
) -> HTMLResponse:
    """404 для Формата, которого Гость не может выбрать, с указанием на список Форматов.

    Текст различает два случая: Формата вовсе нет и Формат снят Владельцем с продажи.
    """
    retired = await format_is_retired(session, slug)
    error = RETIRED_FORMAT_MESSAGE if retired else UNKNOWN_FORMAT_MESSAGE
    return render(request, "book/type.html", {**ctx, "error": error}, status_code=404)


def _attempted_start(value: str, timezone_name: str) -> datetime | None:
    """Время из формы как момент; None, если Гость прислал не дату и время."""
    try:
        return parse_utc(value, timezone_name)
    except ValueError:
        return None


async def _confirm_error(
    request: Request,
    ctx: dict,
    session: AsyncSession,
    selected_type: EventType | None,
    errors: list[str],
    status_code: int,
    *,
    guest_name: str = "",
    guest_email: str = "",
    guest_comment: str | None = None,
    event_type_slug: str = "",
    attempted: datetime | None = None,
    starts_at_value: str = "",
    refused: bool = True,
) -> HTMLResponse:
    """Страница подтверждения, на которой Гость остаётся со своей заполненной формой.

    Отказ не выбрасывает Гостя из шага подтверждения: имя, email и комментарий возвращаются
    в поля формы, Формат звонка и время, которое не удалось занять, названы, рядом — другие
    свободные начала этого дня и ссылка на календарь того же Формата и той же даты.

    `refused` отличает «время не удалось занять» (409) от ошибок проверки формы (422):
    подсказку о другом времени и другие начала предлагаем только при отказе.
    """
    attempted_slot: Slot | None = None
    selected_date: date | None = None
    other_starts: list[Slot] = []

    if selected_type is not None and attempted is not None:
        duration = timedelta(minutes=selected_type.duration_minutes)
        attempted_slot = Slot(
            starts_at=attempted,
            ends_at=attempted + duration,
            duration_minutes=selected_type.duration_minutes,
        )
        selected_date = date_local(attempted, get_settings().timezone)
        if refused:
            available = await free_slots(session, selected_type, selected_date, now=ctx["now"])
            other_starts = nearest_free_starts(available, attempted)

    return render(
        request,
        "book/confirm.html",
        {
            **ctx,
            "selected_type": selected_type,
            "slot": None,
            "attempted_slot": attempted_slot,
            "other_starts": other_starts,
            "selected_date": selected_date,
            "refused": refused,
            "errors": errors,
            "rules": FORM_RULES,
            "form_event_type": selected_type.slug if selected_type else event_type_slug,
            "form_name": guest_name,
            "form_email": guest_email,
            "form_comment": guest_comment or "",
            "form_starts_at": starts_at_value,
        },
        status_code=status_code,
    )


@router.get("", response_class=HTMLResponse)
async def choose_type(request: Request, ctx: ContextDep) -> HTMLResponse:
    """Шаг 1: выбор формата звонка — Форматы, которые сейчас в продаже."""
    return render(request, "book/type.html", ctx)


@router.get("/calendar", response_class=HTMLResponse)
async def calendar_page(
    request: Request,
    event_type: Annotated[str, Query()],
    ctx: ContextDep,
    session: SessionDep,
    date_value: Annotated[str | None, Query(alias="date")] = None,
) -> HTMLResponse:
    """Шаг 2: календарь свободного времени выбранного дня."""
    settings = get_settings()
    selected_type = await get_event_type(session, event_type)
    if selected_type is None:
        return await _format_unavailable(request, ctx, session, event_type)

    rules = await load_rules(session)
    # Границы Окна записи считает сервис; маршрут только называет их Гостю.
    window = booking_window(now=ctx["now"], settings=settings)
    min_date = window.first_day
    max_date = window.last_day
    error: str | None = None

    if date_value:
        try:
            selected_date = parse_date(date_value)
        except ValueError:
            selected_date, error = min_date, "Некорректная дата — показываем ближайшую подходящую."
    else:
        selected_date = nearest_open_day(min_date, window=window, rules=rules) or min_date

    if selected_date < min_date:
        selected_date = nearest_open_day(min_date, window=window, rules=rules) or min_date
        error = (
            f"Эта дата уже прошла — показываем ближайшую подходящую дату в окне записи: "
            f"{selected_date} ({weekday_name(selected_date)})."
        )
    elif selected_date > max_date:
        error = (
            f"Окно записи — ближайшие {settings.booking_horizon_days} календарных дней, "
            f"до {max_date} включительно. Эта дата уже за его границей."
        )

    slots = await free_slots(session, selected_type, selected_date, now=ctx["now"])
    if not slots:
        # Выходной или день вне часов приёма: подсказываем ближайший день внутри окна записи.
        nearest = nearest_open_day(selected_date + timedelta(days=1), window=window, rules=rules)
        if nearest is not None:
            hint = (
                f"На {selected_date} ({weekday_name(selected_date)}) свободного времени нет. "
                f"Ближайшая дата в окне записи — {nearest} ({weekday_name(nearest)})."
            )
            error = f"{error} {hint}" if error else hint
    return render(
        request,
        "book/calendar.html",
        {
            **ctx,
            "selected_type": selected_type,
            "selected_date": selected_date,
            "min_date": min_date,
            "max_date": max_date,
            "slots": slots,
            "error": error,
        },
    )


@router.get("/confirm", response_class=HTMLResponse)
async def confirm_page(
    request: Request,
    event_type: Annotated[str, Query()],
    starts_at: Annotated[str, Query()],
    ctx: ContextDep,
    session: SessionDep,
) -> HTMLResponse:
    """Шаг 3: подтверждение выбранного времени."""
    settings = get_settings()
    selected_type = await get_event_type(session, event_type)
    if selected_type is None:
        return await _format_unavailable(request, ctx, session, event_type)

    slot_start = _attempted_start(starts_at, settings.timezone)
    if slot_start is None:
        return await _confirm_error(
            request,
            ctx,
            session,
            selected_type,
            [BAD_TIME_MESSAGE],
            409,
            event_type_slug=event_type,
            starts_at_value=starts_at,
        )

    try:
        slot = await ensure_slot_free(session, selected_type, slot_start, now=ctx["now"])
    except (SlotUnavailableError, BookingWindowError) as error:
        return await _confirm_error(
            request,
            ctx,
            session,
            selected_type,
            [str(error)],
            409,
            event_type_slug=event_type,
            attempted=slot_start,
            starts_at_value=starts_at,
        )
    except BookingError:
        return await _confirm_error(
            request,
            ctx,
            session,
            selected_type,
            [BAD_TIME_MESSAGE],
            409,
            event_type_slug=event_type,
            starts_at_value=starts_at,
        )

    return render(
        request,
        "book/confirm.html",
        {
            **ctx,
            "selected_type": selected_type,
            "slot": slot,
            "attempted_slot": None,
            "other_starts": [],
            "selected_date": date_local(slot.starts_at, settings.timezone),
            "refused": False,
            "errors": [],
            "rules": FORM_RULES,
            "form_event_type": selected_type.slug,
            "form_name": "",
            "form_email": "",
            "form_comment": "",
            "form_starts_at": "",
        },
    )


@router.post("", response_class=HTMLResponse)
async def create_booking_page(
    request: Request,
    event_type: Annotated[str, Form()],
    starts_at: Annotated[str, Form()],
    guest_name: Annotated[str, Form()],
    guest_email: Annotated[str, Form()],
    ctx: ContextDep,
    session: SessionDep,
    guest_comment: Annotated[str | None, Form()] = None,
) -> HTMLResponse:
    """Шаг 4: сохраняем запись и показываем подтверждение."""
    settings = get_settings()

    try:
        payload = BookingForm.model_validate(
            {
                "event_type": event_type,
                "starts_at": starts_at,
                "guest_name": guest_name,
                "guest_email": guest_email,
                "guest_comment": guest_comment,
            }
        )
    except ValidationError as error:
        selected_type = await get_event_type(session, event_type)
        return await _confirm_error(
            request,
            ctx,
            session,
            selected_type,
            humanize_errors(error, FORM_RULES),
            422,
            guest_name=guest_name,
            guest_email=guest_email,
            guest_comment=guest_comment,
            event_type_slug=event_type,
            attempted=_attempted_start(starts_at, settings.timezone),
            starts_at_value=starts_at,
            refused=False,
        )

    selected_type = await get_event_type(session, payload.event_type)
    if selected_type is None:
        return await _format_unavailable(request, ctx, session, payload.event_type)

    slot_start = _attempted_start(payload.starts_at, settings.timezone)
    if slot_start is None:
        return await _confirm_error(
            request,
            ctx,
            session,
            selected_type,
            [BAD_TIME_MESSAGE],
            409,
            guest_name=guest_name,
            guest_email=guest_email,
            guest_comment=guest_comment,
            event_type_slug=payload.event_type,
            starts_at_value=payload.starts_at,
        )

    try:
        booking = await create_booking(
            session,
            event_type=selected_type,
            starts_at=slot_start,
            guest_name=payload.guest_name,
            guest_email=payload.guest_email,
            guest_comment=payload.guest_comment,
            now=ctx["now"],
        )
    except BookingError as error:
        # Гонка двух Гостей, занятое время или дата вне Окна записи: текст отказа
        # уже человеческий и называет, что именно не так.
        return await _confirm_error(
            request,
            ctx,
            session,
            selected_type,
            [str(error) or "Проверьте выбранное время."],
            409,
            guest_name=guest_name,
            guest_email=guest_email,
            guest_comment=guest_comment,
            event_type_slug=payload.event_type,
            attempted=slot_start,
            starts_at_value=payload.starts_at,
        )
    except ValueError:
        return await _confirm_error(
            request,
            ctx,
            session,
            selected_type,
            [BAD_TIME_MESSAGE],
            409,
            guest_name=guest_name,
            guest_email=guest_email,
            guest_comment=guest_comment,
            event_type_slug=payload.event_type,
            starts_at_value=payload.starts_at,
        )

    return RedirectResponse(url=url("booking_personal", booking_id=booking.id), status_code=303)


@router.get("/{booking_id}", response_class=HTMLResponse)
async def booking_page(
    request: Request,
    booking_id: Annotated[uuid.UUID, Path()],
    ctx: ContextDep,
    session: SessionDep,
) -> HTMLResponse:
    """Готово: запись подтверждена."""
    booking = await get_booking(session, booking_id)
    if booking is None:
        return render(request, "404.html", ctx, status_code=404)
    return render(request, "book/success.html", {**ctx, "booking": booking})
