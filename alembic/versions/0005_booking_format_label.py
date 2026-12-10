"""booking format label snapshot

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-05

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Подпись Записи: снимок названия Формата на момент создания. Колонка оставлена
    # необязательной осознанно: приложение заполняет снимок всегда (`create_booking`),
    # но сырые строки без снимка должны жить и молчать (проверка на HTTP-шве), а
    # NOT NULL потребовал бы перестройки таблицы bookings и сломал сырые вставки
    # существующих тестов. Существующие Записи получают название своего Формата из
    # справочника — подстановка одним correlated-запросом, без второй таблицы.
    op.add_column(
        "bookings",
        sa.Column("format_label", sa.String(length=120), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE bookings SET format_label = ("
            "SELECT event_types.label FROM event_types "
            "WHERE event_types.id = bookings.event_type_id"
            ") WHERE format_label IS NULL"
        )
    )


def downgrade() -> None:
    op.drop_column("bookings", "format_label")
