"""Раздел Владельца: закрытая парой из окружения часть сервиса (ADR-0002).

Роутер подключён всегда, а решает зависимость `require_owner`: нет пары в окружении —
404 (раздела нет, входа наружу не видно), есть пара, но учётные данные не подошли —
401 с подсказкой авторизации. Сессий, cookies и ролей здесь нет.
"""

from __future__ import annotations

import binascii
from base64 import b64decode
from secrets import compare_digest
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Header, HTTPException, Path, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from ..config import get_settings
from ..models import EventType
from ..schemas import FormatEditForm, FormatForm
from ..services import (
    SlugAlreadyUsedError,
    create_event_type,
    get_event_type,
    humanize_errors,
    load_rules,
    longest_window_minutes,
    rules_of,
    set_on_sale,
    summarize_rules,
    upcoming_bookings,
    update_event_type,
)
from ..templating import render, url
from .pages import MomentDep, SessionDep, page_context

AUTHENTICATION_HINT = 'Basic charset="UTF-8"'


async def owner_context(session: SessionDep, now: MomentDep) -> dict:
    """Контекст раздела Владельца: тот же, что видит Гость, плюс его Окна доступности.

    `on_sale_only=False`: снятые с продажи Форматы Владельцу нужны — их он возвращает
    в продажу, и их Записи остаются в его повестке.
    """
    return {
        **await page_context(session, now, on_sale_only=False),
        "availability_windows": summarize_rules(await load_rules(session)),
    }


ContextDep = Annotated[dict, Depends(owner_context)]


def _basic_pair(authorization: str | None) -> tuple[str, str] | None:
    """Логин и пароль из заголовка Authorization или None, если корректной Basic-пары там нет.

    Разбираем сами: `fastapi.security.HTTPBasic` декодирует пару как ASCII и ответил бы
    401 даже там, где раздела Владельца нет (и не пустил бы пароль не на латинице).
    """
    if not authorization:
        return None
    scheme, _, parameter = authorization.partition(" ")
    if scheme.lower() != "basic" or not parameter:
        return None
    try:
        # RFC 7617: кодировку пароля выбирает клиент, по умолчанию UTF-8.
        login, separator, password = b64decode(parameter).decode("utf-8").partition(":")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    if not separator:
        return None
    return login, password


def _matches(credentials: tuple[str, str], pair: tuple[str, str]) -> bool:
    """Сравнение постоянное по времени; байты, потому что пароль не обязан быть ASCII."""
    login, password = credentials
    owner_login, owner_password = pair
    return compare_digest(login.encode("utf-8"), owner_login.encode("utf-8")) and compare_digest(
        password.encode("utf-8"), owner_password.encode("utf-8")
    )


async def require_owner(
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> None:
    """Пропускает только владельца общей пары: без пары в окружении — 404, иначе 401."""
    pair = get_settings().owner_pair
    if pair is None:
        raise HTTPException(status_code=404, detail="Страница не найдена")

    credentials = _basic_pair(authorization)
    if credentials is None or not _matches(credentials, pair):
        raise HTTPException(
            status_code=401,
            detail="Нужна учётная пара Владельца.",
            headers={"WWW-Authenticate": AUTHENTICATION_HINT},
        )


router = APIRouter(prefix="/owner", dependencies=[Depends(require_owner)])

# Правила форм Владельца — из `app/schemas.py`: русские имена полей и пределы значений
# читаются из моделей схем, второй список лимитов в маршрутах и шаблонах не заводится.
FORM_RULES = rules_of(FormatForm, FormatEditForm)

# Пустая форма: те же имена полей, что и у заполненной, чтобы страницу рисовать одним способом.
EMPTY_FORM = {"slug": "", "label": "", "description": "", "duration_minutes": ""}

# Кнопки продажи в списке Форматов: значение кнопки = новое состояние Формата.
SALE_STATES = {"1": True, "0": False}
SALE_FIELD_MESSAGE = (
    "Продажа: выберите, что сделать с Форматом — снять с продажи или вернуть в продажу."
)


async def formats_context(session: SessionDep, ctx: dict) -> dict:
    """Список Форматов плюс предупреждение: какие из них ничего не предложат Гостю.

    Длительность больше самого длинного Окна доступности — значит Свободного времени у
    такого Формата не будет никогда. Это предупреждение, а не отказ: Формат сохранён.
    Список Владельца — весь справочник, снятые с продажи Форматы в нём тоже есть.
    """
    capacity = await longest_window_minutes(session, first_day=ctx["today"])
    return {
        **ctx,
        "window_capacity": capacity,
        "formats_without_offer": [
            event_type
            for event_type in ctx["event_types"]
            if event_type.duration_minutes > capacity
        ],
    }


async def _formats_home(
    request: Request,
    ctx: dict,
    session: SessionDep,
    *,
    errors: list[str] | None = None,
    form: dict[str, str] | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    """Страница Форматов: список, форма создания и предупреждения.

    Отказ возвращает Владельцу его заполненную форму — править нужно только то поле,
    о котором говорит ошибка.
    """
    return render(
        request,
        "owner/home.html",
        {
            **await formats_context(session, ctx),
            "errors": errors or [],
            "form": form or EMPTY_FORM,
            "rules": FORM_RULES,
        },
        status_code=status_code,
    )


@router.get("", response_class=HTMLResponse)
async def home_page(
    request: Request,
    ctx: ContextDep,
    session: SessionDep,
) -> HTMLResponse:
    """Начало раздела Владельца: Форматы звонка, какие он ведёт."""
    return await _formats_home(request, ctx, session)


@router.post("/formats", response_class=HTMLResponse)
async def create_format(
    request: Request,
    ctx: ContextDep,
    session: SessionDep,
    slug: Annotated[str, Form()] = "",
    label: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    duration_minutes: Annotated[str, Form()] = "",
) -> HTMLResponse:
    """Владелец создаёт Формат звонка: свой slug, название, описание, длительность.

    Успех — 303 на список Форматов, где новый Формат уже виден Гостю. Занятый slug и
    прочие ошибки проверки — 422 с текстом, который называет поле.
    """
    raw = {
        "slug": slug,
        "label": label,
        "description": description,
        "duration_minutes": duration_minutes,
    }

    try:
        payload = FormatForm.model_validate(raw)
    except ValidationError as error:
        return await _formats_home(
            request,
            ctx,
            session,
            errors=humanize_errors(error, FORM_RULES),
            form=raw,
            status_code=422,
        )

    try:
        await create_event_type(session, **payload.model_dump())
    except SlugAlreadyUsedError as refusal:
        # slug занят: текст отказа человеческий, имена ограничений базы Владельцу не видны.
        return await _formats_home(
            request,
            ctx,
            session,
            errors=[f"{FORM_RULES['slug'].label}: {refusal}"],
            form=raw,
            status_code=422,
        )

    return RedirectResponse(url=url("owner"), status_code=303)


def _edit_form_of(event_type: EventType) -> dict[str, str]:
    """Заполненная форма правки: значения Формата как текст, чтобы рисовать одну форму."""
    return {
        "label": event_type.label,
        "description": event_type.description or "",
        "duration_minutes": str(event_type.duration_minutes),
    }


def _format_not_found(request: Request, ctx: dict) -> HTMLResponse:
    """Формата с таким адресом нет: 404 и никаких изменений в справочнике."""
    return render(request, "404.html", ctx, status_code=404)


def _edit_format_page(
    request: Request,
    ctx: dict,
    *,
    event_type: EventType,
    form: dict[str, str],
    errors: list[str],
    status_code: int,
) -> HTMLResponse:
    """Страница правки Формата: slug назван, но полем формы не является."""
    return render(
        request,
        "owner/format_edit.html",
        {**ctx, "edited": event_type, "form": form, "errors": errors, "rules": FORM_RULES},
        status_code=status_code,
    )


@router.get("/formats/{slug}", response_class=HTMLResponse)
async def edit_format_page(
    request: Request,
    slug: Annotated[str, Path()],
    ctx: ContextDep,
    session: SessionDep,
) -> HTMLResponse:
    """Владелец правит Формат звонка: адрес правки — его slug, он неизменен."""
    event_type = await get_event_type(session, slug, on_sale_only=False)
    if event_type is None:
        return _format_not_found(request, ctx)

    return _edit_format_page(
        request,
        ctx,
        event_type=event_type,
        form=_edit_form_of(event_type),
        errors=[],
        status_code=200,
    )


@router.post("/formats/{slug}", response_class=HTMLResponse)
async def update_format(
    request: Request,
    slug: Annotated[str, Path()],
    ctx: ContextDep,
    session: SessionDep,
    label: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    duration_minutes: Annotated[str, Form()] = "",
) -> HTMLResponse:
    """Сохраняет правку Формата: название, описание, длительность.

    Slug берут из адреса, а не из формы: править адрес Гостя нельзя, поэтому случайное поле
    `slug` в этих данных просто не читается. Длительность меняет только новые предложения
    Свободного времени — интервалы уже сделанных Записей этого Формата остаются своими.
    """
    event_type = await get_event_type(session, slug, on_sale_only=False)
    if event_type is None:
        return _format_not_found(request, ctx)

    raw = {"label": label, "description": description, "duration_minutes": duration_minutes}

    try:
        payload = FormatEditForm.model_validate(raw)
    except ValidationError as error:
        return _edit_format_page(
            request,
            ctx,
            event_type=event_type,
            form=raw,
            errors=humanize_errors(error, FORM_RULES),
            status_code=422,
        )

    await update_event_type(session, event_type, **payload.model_dump())
    return RedirectResponse(url=url("owner"), status_code=303)


@router.post("/formats/{slug}/sale", response_class=HTMLResponse)
async def change_sale(
    request: Request,
    slug: Annotated[str, Path()],
    ctx: ContextDep,
    session: SessionDep,
    on_sale: Annotated[str, Form()] = "",
) -> HTMLResponse:
    """Снимает Формат с продажи или возвращает его в продажу — одна операция в обе стороны.

    Снятие не удаляет ни Формат, ни его Записи: Гость перестаёт его видеть, повестка
    Владельца остаётся. Поэтому возврат в продажу — этот же путь с другим значением кнопки.
    """
    event_type = await get_event_type(session, slug, on_sale_only=False)
    if event_type is None:
        return _format_not_found(request, ctx)

    state = SALE_STATES.get(on_sale)
    if state is None:
        return await _formats_home(
            request, ctx, session, errors=[SALE_FIELD_MESSAGE], status_code=422
        )

    await set_on_sale(session, event_type, on_sale=state)
    return RedirectResponse(url=url("owner"), status_code=303)


@router.get("/bookings", response_class=HTMLResponse)
async def bookings_page(
    request: Request,
    session: SessionDep,
    ctx: ContextDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> HTMLResponse:
    """Предстоящие Звонки: подтверждённые и ещё не завершившиеся, по времени начала."""
    return render(
        request,
        "owner/bookings.html",
        {**ctx, "bookings": await upcoming_bookings(session, moment=ctx["now"], limit=limit)},
    )
