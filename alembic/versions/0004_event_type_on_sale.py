"""event type on sale flag

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Признак «Формат в продаже». Дефолт — «в продаже», поэтому существующие строки
    # справочника и сиды остаются доступны Гостю: снятие всегда решает Владелец.
    op.add_column(
        "event_types",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )


def downgrade() -> None:
    # Откат один в один с правкой Гостя: у снятого Формата не остаётся следа,
    # его Записи при откате не трогаются (интервал Записи — собственное значение Записи).
    op.drop_column("event_types", "is_active")
