"""Человеческие отказы форм: один справочник имён полей и правил на оба шва.

Гостевая форма записи и формы раздела Владельца называют поля по-русски и показывают
пределы значений из `app/schemas.py`: правила читаются прямо из полей моделей, поэтому
в тексте отказа и в атрибутах формы нет второго списка лимитов, который пришлось бы
синхронизировать руками.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import BaseModel, ValidationError

__all__ = [
    "FieldRule",
    "humanize_errors",
    "rules_of",
]

#: Имена полей для человека — словарь Гостя и Владельца, не технические имена формы.
FIELD_LABELS = {
    "event_type": "Формат звонка",
    "starts_at": "Дата и время",
    "guest_name": "Имя",
    "guest_email": "Email",
    "guest_comment": "Комментарий",
    "slug": "Slug",
    "label": "Название",
    "description": "Описание",
    "duration_minutes": "Длительность",
}

#: Границы этих полей — про значение, а не про длину текста: объясняет правило поля.
_VALUE_RULE_FIELDS = frozenset({"starts_at", "duration_minutes", "guest_email", "slug"})

_SIZE_KINDS = frozenset({"string_too_short", "string_too_long", "too_short", "too_long"})

_KIND_MESSAGES = {
    "missing": "значение обязательно",
    "int_parsing": "нужно целое число",
    "string_type": "нужен текст",
    "extra_forbidden": "это поле не принимает значений",
}


@dataclass(frozen=True, slots=True)
class FieldRule:
    """Правило поля для человека: имя, русская подпись и пределы из схемы."""

    name: str
    label: str
    min_length: int | None
    max_length: int | None
    pattern: str | None = None

    @property
    def size_rule(self) -> str:
        if self.min_length is not None and self.max_length is not None:
            return f"от {self.min_length} до {self.max_length} знаков"
        if self.max_length is not None:
            return f"не длиннее {self.max_length} знаков"
        return f"не короче {self.min_length} знаков"

    def describe(self) -> str:
        """Что поле принимает — человеческими словами, из пределов схемы."""
        if self.name == "guest_email":
            return "нужен адрес вида имя@домен.рф"
        if self.name == "slug":
            return (
                "нужны строчные латинские буквы, цифры и дефис, "
                f"первый знак не дефис, не длиннее {self.max_length} знаков"
            )
        if self.name == "duration_minutes":
            return f"нужно целое число минут от {self.min_length} до {self.max_length}"
        if self.name == "starts_at":
            return "нужно значение, выбранное в календаре"
        return f"нужно {self.size_rule}"


def _limits(field) -> tuple[int | None, int | None, str | None]:
    """Пределы поля из метаданных схемы: min/max длины или числа и шаблон."""
    low = high = pattern = None
    for meta in field.metadata:
        low = getattr(meta, "min_length", None) or getattr(meta, "ge", None) or low
        high = getattr(meta, "max_length", None) or getattr(meta, "le", None) or high
        pattern = getattr(meta, "pattern", None) or pattern
    return (
        int(low) if low is not None else None,
        int(high) if high is not None else None,
        str(pattern) if pattern is not None else None,
    )


def rules_of(*models: type[BaseModel]) -> dict[str, FieldRule]:
    """Справочник правил по моделям схем: пределы берутся из полей моделей."""
    rules: dict[str, FieldRule] = {}
    for model in models:
        for name, field in model.model_fields.items():
            min_length, max_length, pattern = _limits(field)
            rules[name] = FieldRule(
                name=name,
                label=FIELD_LABELS[name],
                min_length=min_length,
                max_length=max_length,
                pattern=pattern,
            )
    return rules


def _violation_text(error: dict, rule: FieldRule) -> str:
    kind = str(error.get("type", ""))
    label = rule.label
    if kind in _KIND_MESSAGES:
        return f"{label}: {_KIND_MESSAGES[kind]}"
    if kind in _SIZE_KINDS and rule.name not in _VALUE_RULE_FIELDS:
        return f"{label}: {rule.size_rule}"
    return f"{label}: {rule.describe()}"


def humanize_errors(error: ValidationError, rules: Mapping[str, FieldRule]) -> list[str]:
    """Отказы проверки формы русским текстом, который называет поле."""
    messages: list[str] = []
    for item in error.errors():
        name = ".".join(str(part) for part in item["loc"]) or ""
        rule = rules.get(name)
        if rule is None:
            continue
        text = _violation_text(item, rule)
        if text not in messages:
            messages.append(text)
    return messages
