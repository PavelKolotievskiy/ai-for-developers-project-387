from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from . import __version__
from .config import get_settings
from .db import create_engine, get_session
from .models import Base
from .paths import STATIC_DIR
from .routes import bookings_router, owner_router, pages_router
from .seed import seed_defaults


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    engine = create_engine(settings.database_url, echo=settings.debug)
    app.state.engine = engine
    app.state.session_factory = async_sessionmaker(engine, expire_on_commit=False)

    if settings.auto_migrate:
        # Удобно для разработки и демо: схемы и справочники поднимаются сами.
        # Для продакшена используйте `make migrate` (alembic) и AUTO_MIGRATE=false.
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with app.state.session_factory() as session:
            await seed_defaults(session)

    yield
    await engine.dispose()


app = FastAPI(
    title="Календарь звонков",
    description="Сервис бронирования встреч: владелец публикует доступное время, "
    "гость выбирает свободный слот и записывается на звонок.",
    version=__version__,
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.include_router(pages_router)
app.include_router(bookings_router)
app.include_router(owner_router)


@app.get("/healthz", tags=["service"])
async def healthz(session: AsyncSession = Depends(get_session)) -> dict[str, str]:
    await session.execute(text("SELECT 1"))
    # Версия в ответе: по ней видно, какой релиз отвечает на запрос (на Render или в контейнере).
    return {"status": "ok", "version": __version__}
