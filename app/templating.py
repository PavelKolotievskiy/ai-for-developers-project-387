from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.templating import Jinja2Templates

from . import __version__
from .config import get_settings
from .paths import TEMPLATES_DIR
from .time_utils import iso_utc, to_local, weekday_name

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

# Пути заданы явно: в FastAPI 0.165 обратная генерация URL (url_for) не работает для
# маршрутов, добавленных через include_router. Держим адреса в одном месте.
#
# Адрес, которому нужны части (id Записи, slug Формата), описывает их именем в списке
# `parts`: `url("booking_personal", booking_id=...)` собирает путь из реестра, и ни
# шаблон, ни маршрут не склеивают адрес строками — иначе адрес жил бы в двух местах.
URLS: dict[str, tuple[str, tuple[str, ...]]] = {
    "home": ("/", ()),
    "booking": ("/book", ()),
    "calendar": ("/book/calendar", ()),
    "confirm": ("/book/confirm", ()),
    "booking_personal": ("/book", ("booking_id",)),
    "owner": ("/owner", ()),
    "owner_bookings": ("/owner/bookings", ()),
    "owner_formats": ("/owner/formats", ()),
    "owner_format": ("/owner/formats", ("slug",)),
    "owner_format_sale": ("/owner/formats", ("slug", "sale")),
}

# Общий порядок частей для адресов с частями: owner_format_sale = "/{slug}/sale".
_PART_ORDER = ("booking_id", "slug", "sale")


def url(name: str, **parts: Any) -> str:
    """Собирает адрес из реестра `URLS`; части приходят только именованными аргументами."""
    path, needed = URLS[name]
    if set(parts) != set(needed):
        raise ValueError(f"адресу {name!r} нужны части {needed}, пришли {tuple(sorted(parts))}")
    for key in _PART_ORDER:
        if key not in parts:
            continue
        value = str(parts[key])
        # Часть адреса не может нести разделитель: тогда путь снова склеивается руками.
        if "/" in value:
            raise ValueError(f"часть {key!r} адреса {name!r} не может содержать '/'")
        path = f"{path}/{value}"
    return path


templates.env.globals["url"] = url
templates.env.globals["static_url"] = lambda path: f"/static/{path}"
# Версия для подвала всех страниц: та же `app.__version__`, что отвечает /healthz.
templates.env.globals["app_version"] = __version__


def _local(value):
    return to_local(value, get_settings().timezone)


templates.env.filters["iso"] = iso_utc
templates.env.filters["weekday"] = weekday_name
templates.env.filters["local_date"] = lambda value: _local(value).strftime("%d.%m.%Y")
templates.env.filters["local_time"] = lambda value: _local(value).strftime("%H:%M")
templates.env.filters["local_datetime"] = lambda value: _local(value).strftime("%d.%m.%Y %H:%M")
templates.env.filters["local_weekday"] = lambda value: weekday_name(_local(value).date())
templates.env.filters["duration"] = lambda minutes: f"{minutes} мин"


def render(request: Request, name: str, context: dict[str, Any], status_code: int = 200):
    return templates.TemplateResponse(request, name, context, status_code=status_code)
