"""event type description

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.seed import EVENT_TYPE_DESCRIPTIONS

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "event_types",
        sa.Column("description", sa.String(length=500), nullable=True),
    )

    # Колонка появляется в уже заполненной таблице, поэтому описания засеянных
    # форматов проставляем здесь. Источник текста один для всех: app/seed.py.
    event_types = sa.table(
        "event_types",
        sa.column("slug", sa.String),
        sa.column("description", sa.String),
    )
    for slug, description in EVENT_TYPE_DESCRIPTIONS.items():
        op.execute(
            event_types.update().where(event_types.c.slug == slug).values(description=description)
        )


def downgrade() -> None:
    op.drop_column("event_types", "description")
