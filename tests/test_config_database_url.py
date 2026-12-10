"""DATABASE_URL от хостинга приходит со схемой хостинга, а не asyncpg.

Render (render.yaml, свойство `connectionString`) подставляет `postgresql://…`.
Приложение и Alembic работают только async-движками, поэтому схема поднимается
до `postgresql+asyncpg://`. Уже готовые URL остаются как есть.
"""

from app.config import Settings


def test_hosting_url_gets_asyncpg_scheme():
    settings = Settings(database_url="postgresql://user:pass@host:5432/call_calendar")

    assert settings.database_url == "postgresql+asyncpg://user:pass@host:5432/call_calendar"


def test_ready_urls_stay_as_they_are():
    for url in (
        "postgresql+asyncpg://user:pass@host:5432/call_calendar",
        "sqlite+aiosqlite:///pytest.db",
    ):
        assert Settings(database_url=url).database_url == url
