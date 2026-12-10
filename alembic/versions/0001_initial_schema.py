"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-02

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.models import GUID, UTCDateTime
from app.seed import AVAILABILITY_ROWS, EVENT_TYPE_ROWS

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "event_types",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("slug", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.UniqueConstraint("slug", name="uq_event_types_slug"),
    )
    op.create_index("ix_event_types_slug", "event_types", ["slug"])

    op.create_table(
        "availability_rules",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("weekday", sa.Integer(), nullable=False),
        sa.Column("starts_at", sa.Time(), nullable=False),
        sa.Column("ends_at", sa.Time(), nullable=False),
        sa.CheckConstraint("ends_at > starts_at", name="chk_availability_window"),
        sa.CheckConstraint("weekday >= 0 AND weekday <= 6", name="chk_availability_weekday"),
    )
    op.create_index("ix_availability_rules_weekday", "availability_rules", ["weekday"])

    op.create_table(
        "bookings",
        sa.Column("id", GUID(), nullable=False),
        sa.Column("event_type_id", sa.Integer(), nullable=False),
        sa.Column("starts_at", UTCDateTime(), nullable=False),
        sa.Column("ends_at", UTCDateTime(), nullable=False),
        sa.Column("guest_name", sa.String(length=120), nullable=False),
        sa.Column("guest_email", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_at", UTCDateTime(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["event_type_id"],
            ["event_types.id"],
            name="fk_bookings_event_type",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("ends_at > starts_at", name="chk_booking_span"),
        sa.CheckConstraint("status IN ('confirmed', 'cancelled')", name="chk_booking_status"),
        sa.PrimaryKeyConstraint("id", name="pk_bookings"),
    )
    op.create_index("ix_bookings_event_type_id", "bookings", ["event_type_id"])
    op.create_index("ix_bookings_starts_at", "bookings", ["starts_at"])
    op.create_index("ix_bookings_status", "bookings", ["status"])
    op.create_index("ix_bookings_guest_email", "bookings", ["guest_email"])

    if op.get_bind().dialect.name == "postgresql":
        # Защита от гонки двух пользователей: подтверждённые записи не должны пересекаться.
        op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
        op.execute(
            "ALTER TABLE bookings ADD CONSTRAINT bookings_no_overlap "
            "EXCLUDE USING gist (tstzrange(starts_at, ends_at) WITH &&) "
            "WHERE (status = 'confirmed')"
        )

    event_types = sa.table(
        "event_types",
        sa.column("slug", sa.String),
        sa.column("label", sa.String),
        sa.column("duration_minutes", sa.Integer),
    )
    op.bulk_insert(event_types, EVENT_TYPE_ROWS)

    availability_rules = sa.table(
        "availability_rules",
        sa.column("weekday", sa.Integer),
        sa.column("starts_at", sa.Time),
        sa.column("ends_at", sa.Time),
    )
    op.bulk_insert(availability_rules, AVAILABILITY_ROWS)


def downgrade() -> None:
    op.drop_index("ix_bookings_guest_email", table_name="bookings")
    op.drop_index("ix_bookings_status", table_name="bookings")
    op.drop_index("ix_bookings_starts_at", table_name="bookings")
    op.drop_index("ix_bookings_event_type_id", table_name="bookings")
    op.drop_table("bookings")
    op.drop_index("ix_availability_rules_weekday", table_name="availability_rules")
    op.drop_table("availability_rules")
    op.drop_index("ix_event_types_slug", table_name="event_types")
    op.drop_table("event_types")
