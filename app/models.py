from __future__ import annotations

import uuid
from datetime import datetime, time

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Time,
    TypeDecorator,
    func,
    types,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from .time_utils import to_utc

STATUS_CONFIRMED = "confirmed"
STATUS_CANCELLED = "cancelled"
STATUSES = (STATUS_CONFIRMED, STATUS_CANCELLED)


class GUID(TypeDecorator):
    """UUID, который работает и на PostgreSQL (uuid), и на SQLite (char(32))."""

    impl = types.CHAR(32)
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PGUUID(as_uuid=True))
        return dialect.type_descriptor(types.CHAR(32))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if not isinstance(value, uuid.UUID):
            value = uuid.UUID(str(value))
        return value if dialect.name == "postgresql" else str(value)

    def process_result_value(self, value, dialect):
        if value is None or isinstance(value, uuid.UUID):
            return value
        return uuid.UUID(str(value))


class UTCDateTime(TypeDecorator):
    """Всегда отдаёт aware-datetime в UTC.

    На PostgreSQL используется TIMESTAMP WITH TIME ZONE, на других СУБД значения
    хранятся как naive UTC.
    """

    impl = DateTime
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(DateTime(timezone=True))
        return dialect.type_descriptor(DateTime())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        value = to_utc(value)
        return value if dialect.name == "postgresql" else value.replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return to_utc(value)


class Base(DeclarativeBase):
    pass


class EventType(Base):
    """Формат звонка: например «Звонок на 15 минут» или «Звонок на 30 минут»."""

    __tablename__ = "event_types"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    label: Mapped[str] = mapped_column(String(120))
    # Описание для витрины Гостя: до 500 знаков, объясняет, для чего формат.
    description: Mapped[str | None] = mapped_column(String(500))
    duration_minutes: Mapped[int] = mapped_column(Integer)
    # «Формат в продаже»: снятый с продажи Формат (is_active=False) Гость не видит ни в
    # выборе Формата, ни в календаре, ни в ближайшем Свободном моменте. Его Записи не меняются.
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )

    def __repr__(self) -> str:  # pragma: no cover - для отладки
        return f"<EventType {self.slug} {self.duration_minutes}min>"


class AvailabilityRule(Base):
    """Окно доступности владельца: день недели + промежуток времени в локальном часовом поясе."""

    __tablename__ = "availability_rules"
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="chk_availability_window"),
        CheckConstraint("weekday >= 0 AND weekday <= 6", name="chk_availability_weekday"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    weekday: Mapped[int] = mapped_column(Integer, index=True)
    starts_at: Mapped[time] = mapped_column(Time)
    ends_at: Mapped[time] = mapped_column(Time)

    def __repr__(self) -> str:  # pragma: no cover - для отладки
        return f"<AvailabilityRule weekday={self.weekday} {self.starts_at}-{self.ends_at}>"


class Booking(Base):
    """Запись на звонок."""

    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="chk_booking_span"),
        CheckConstraint("status IN ('confirmed', 'cancelled')", name="chk_booking_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    event_type_id: Mapped[int] = mapped_column(
        ForeignKey("event_types.id", ondelete="RESTRICT"), index=True
    )
    starts_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    ends_at: Mapped[datetime] = mapped_column(UTCDateTime())
    # Подпись Записи — снимок названия Формата на момент создания (миграция 0005):
    # правка справочника не переписывает уже сделанные Звонки. Nullable — снимок
    # заполняет код создания и миграция, сырые вставки тестов живут и без него.
    format_label: Mapped[str | None] = mapped_column(String(120))
    guest_name: Mapped[str] = mapped_column(String(120))
    guest_email: Mapped[str] = mapped_column(String(255), index=True)
    # Необязательный комментарий Гостя (до 500 знаков): его видит только Владелец.
    guest_comment: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default=STATUS_CONFIRMED, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), server_default=func.now())

    event_type: Mapped[EventType] = relationship(lazy="selectin")

    @property
    def duration_minutes(self) -> int:
        return (self.ends_at - self.starts_at).seconds // 60

    def __repr__(self) -> str:  # pragma: no cover - для отладки
        return f"<Booking {self.id} {self.starts_at.isoformat()} {self.guest_email}>"
