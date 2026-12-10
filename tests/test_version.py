"""Версия приложения должна следовать за pyproject.toml.

Release-please поднимает версию релиза в pyproject.toml (release-type: python) и в
app/__init__.py (extra-files + аннотация `x-release-please-version`). Если одну из двух
поправить вручную, тест падает: запущенный сервис начал бы рапортовать не ту версию, которую
собрал релиз, и по `/healthz` нельзя было бы понять, какой релиз отвечает на запрос.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import app
from app.main import app as fastapi_app

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def test_app_version_matches_pyproject() -> None:
    pyproject = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))

    assert app.__version__ == pyproject["project"]["version"]


def test_openapi_docs_use_the_same_version() -> None:
    assert fastapi_app.version == app.__version__
