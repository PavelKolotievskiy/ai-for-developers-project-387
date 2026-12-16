from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_session
from ..services import (
    list_event_types,
    load_rules,
    nearest_free_time,
    summarize_rules,
    today_schedule,
)
from ..templating import render
from ..time_utils import date_local, now_utc

router = APIRouter()

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def current_moment() -> datetime:
    """Шов текущего момента для HTTP-слоя: по умолчанию — настоящие часы.

    Маршруты не вызывают `now_utc()` сами: момент приходит зависимостью один раз на запрос
    и дальше передаётся в сервисы (`ctx["now"]`). Тесты ставят на место часов фиксированный
    момент (`tests/conftest.py`).
    """
    return now_utc()


MomentDep = Annotated[datetime, Depends(current_moment)]


async def page_context(session: SessionDep, now: MomentDep, *, on_sale_only: bool = True) -> dict:
    """Общий контекст всех страниц: меню, часовой пояс, форматы звонка.

    `on_sale_only` по умолчанию True — Гость видит только Форматы в продаже. Раздел
    Владельца передаёт False: снятые с продажи Форматы ему нужны, чтобы вернуть их в продажу.
    """
    settings = get_settings()
    return {
        "now": now,
        "timezone": settings.timezone,
        "today": date_local(now, settings.timezone),
        "horizon_days": settings.booking_horizon_days,
        "lead_minutes": settings.slot_lead_minutes,
        "event_types": await list_event_types(session, on_sale_only=on_sale_only),
    }


@router.get("/", response_class=HTMLResponse)
async def index_page(
    request: Request,
    session: SessionDep,
    ctx: Annotated[dict, Depends(page_context)],
) -> HTMLResponse:
    """Страница с описанием сервиса и кнопкой «Записаться»."""
    return render(
        request,
        "index.html",
        {
            **ctx,
            "nearest_free": await nearest_free_time(session, ctx["event_types"], moment=ctx["now"]),
            "day_schedule": await today_schedule(session, ctx["event_types"], moment=ctx["now"]),
            "availability_windows": summarize_rules(await load_rules(session)),
        },
    )
