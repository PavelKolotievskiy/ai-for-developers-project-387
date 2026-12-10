"""Запасная база контейнера должна выживать в образе (см. #22).

Когда PostgreSQL недоступна и `MIGRATE_STRICT` не задан, `docker-entrypoint.sh`
переключает `DATABASE_URL` на SQLite-файл. Три места связаны и ломаются поодиночке:
драйвер `aiosqlite` должен быть runtime-зависимостью (иначе в образе его нет и миграции
падают на ModuleNotFoundError), URL запасной базы — async-схемой, а каталог файла —
создан сборкой, потому что в `/app` пользователь `app` не пишет.
"""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _text(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def test_sqlite_driver_is_a_runtime_dependency():
    dependencies = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "dependencies"
    ]

    assert any(name.startswith("aiosqlite") for name in dependencies), (
        "entrypoint уходит на SQLite: aiosqlite нужен в project.dependencies, "
        "ведь образ собирает requirements.txt именно из них"
    )


def test_entrypoint_falls_back_to_an_async_sqlite_url():
    entrypoint = _text("docker-entrypoint.sh")

    assert "sqlite+aiosqlite:" in entrypoint
    assert "SQLITE_FALLBACK_URL" in entrypoint
    # Строгость миграций остаётся включаемой: Render и compose полагаются на остановку.
    assert "MIGRATE_STRICT" in entrypoint


def test_image_creates_the_directory_of_the_fallback_file():
    dockerfile = _text("Dockerfile")

    assert "mkdir -p /app/data" in dockerfile
