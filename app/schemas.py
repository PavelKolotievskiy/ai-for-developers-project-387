from __future__ import annotations

from pydantic import BaseModel, EmailStr, Field, field_validator

# Slug Формата звонка — адрес Формата в ссылке Гостя: строчные латинские буквы,
# цифры и дефис, от 2 до 32 знаков, первый знак не дефис.
SLUG_PATTERN = r"^[a-z0-9][a-z0-9-]{1,31}$"


class BookingForm(BaseModel):
    """Форма подтверждения записи."""

    event_type: str = Field(min_length=1, max_length=32)
    starts_at: str = Field(min_length=10, max_length=40)
    guest_name: str = Field(min_length=2, max_length=120)
    guest_email: EmailStr = Field(max_length=255)
    # Комментарий необязателен: Гость оставляет его по желанию, до 500 знаков.
    guest_comment: str | None = Field(default=None, max_length=500)


class FormatEditForm(BaseModel):
    """Форма правки Формата звонка.

    Slug здесь отсутствует намеренно: адрес Формата в ссылке Гостя не редактируется,
    он приходит из адреса страницы правки.
    """

    label: str = Field(min_length=2, max_length=120)
    description: str = Field(min_length=1, max_length=500)
    duration_minutes: int = Field(ge=1, le=480)

    @field_validator("label", "description", mode="before")
    @classmethod
    def _trim(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class FormatForm(BaseModel):
    """Форма раздела Владельца: новый Формат звонка.

    Slug Владелец выбирает сам и позже не меняет: по нему уже живут ссылки Гостя.
    """

    slug: str = Field(max_length=32, pattern=SLUG_PATTERN)
    label: str = Field(min_length=2, max_length=120)
    # Описание нужно витрине: без него Гость не понимает, зачем нужен формат.
    description: str = Field(min_length=1, max_length=500)
    duration_minutes: int = Field(ge=1, le=480)

    @field_validator("slug", "label", "description", mode="before")
    @classmethod
    def _trim(cls, value: object) -> object:
        """Пробелы по краям формы не считаются содержанием поля."""
        return value.strip() if isinstance(value, str) else value
