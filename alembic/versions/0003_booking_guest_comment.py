"""booking guest comment

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-04

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Колонка необязательная: существующие Записи остаются без комментария.
    op.add_column(
        "bookings",
        sa.Column("guest_comment", sa.String(length=500), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("bookings", "guest_comment")
