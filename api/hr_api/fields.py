"""Input rules shared by request models, the same as web/src/lib/validation/common.ts.

Each rule cleans a raw value and may report several messages at once. Requests
come from forms, so numbers may be strings and blank optional fields are null.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any, NoReturn

from pydantic import BeforeValidator, PlainSerializer, WithJsonSchema, model_validator
from pydantic_core import PydanticCustomError

from hr_api.clock import to_iso_instant
from hr_api.schema import ApiModel

MAX_INT32 = 2_147_483_647
MIN_INPUT_DATE = date(1900, 1, 1)
MAX_INPUT_DATE = date(2100, 12, 31)

# What String.prototype.trim removes. str.strip() differs, e.g. for U+FEFF.
_WHITESPACE = (
    "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
    "\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
)
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

# Instants in responses always have milliseconds and end in Z (ADR-0007).
Instant = Annotated[
    datetime,
    PlainSerializer(to_iso_instant, return_type=str),
    WithJsonSchema({"type": "string", "format": "date-time"}),
]


class FormModel(ApiModel):
    """A request body whose missing fields get their own message, not "Field required"."""

    @model_validator(mode="before")
    @classmethod
    def _missing_is_null(cls, data: Any) -> Any:
        if not isinstance(data, Mapping):
            return data
        missing = {
            field.alias: None
            for name, field in cls.model_fields.items()
            if field.is_required() and field.alias not in data and name not in data
        }
        return missing | dict(data)


def fail(*messages: str) -> NoReturn:
    raise PydanticCustomError("field", "Invalid value", {"messages": list(messages)})


def trim(value: str) -> str:
    return value.strip(_WHITESPACE)


def length(value: str) -> int:
    """In UTF-16 units, as JavaScript and Keycloak count. The field rules count characters."""
    return len(value.encode("utf-16-le", "surrogatepass")) // 2


def is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and trim(value) == "")


def _check(value: str, max_length: int, label: str, rules: Sequence[Rule]) -> str:
    messages = []
    if len(value) > max_length:
        messages.append(f"{label} must be at most {max_length} characters")
    messages += [message for test, message in rules if not test(value)]
    if messages:
        fail(*messages)
    return value


Rule = tuple[Callable[[str], bool], str]


def required_text(label: str, max_length: int, *rules: Rule) -> BeforeValidator:
    def validate(value: Any) -> str:
        if not isinstance(value, str) or is_blank(value):
            fail(f"{label} is required")
        return _check(trim(value), max_length, label, rules)

    return BeforeValidator(validate)


def optional_text(label: str, max_length: int) -> BeforeValidator:
    def validate(value: Any) -> str | None:
        if is_blank(value):
            return None
        if not isinstance(value, str):
            fail(f"{label} must be text")
        return _check(trim(value), max_length, label, ())

    return BeforeValidator(validate)


def required_id(message: str) -> BeforeValidator:
    def validate(value: Any) -> int:
        if isinstance(value, str) and re.fullmatch(r"[0-9]+", trim(value)):
            # Longer ones are out of range, and int() refuses very long ones.
            value = int(trim(value)[:4000])
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= MAX_INT32:
            fail(message)
        return value

    return BeforeValidator(validate)


EntityId = Annotated[int, required_id("Invalid id")]


def _iso_date(label: str, value: Any, rules: Sequence[tuple[Callable[[date], bool], str]]) -> date:
    # A service may pass a date it already has.
    text = value.isoformat() if isinstance(value, date) else value
    if not isinstance(text, str) or is_blank(text):
        fail(f"{label} is required")
    text = trim(text)
    try:
        parsed = date.fromisoformat(text) if _ISO_DATE.fullmatch(text) else None
    except ValueError:
        parsed = None
    if parsed is None:
        fail(f"{label} must be a valid date (YYYY-MM-DD)")
    if not MIN_INPUT_DATE <= parsed <= MAX_INPUT_DATE:
        fail(f"{label} must be between 1900 and 2100")
    messages = [message for test, message in rules if not test(parsed)]
    if messages:
        fail(*messages)
    return parsed


def required_date(label: str, *rules: tuple[Callable[[date], bool], str]) -> BeforeValidator:
    return BeforeValidator(lambda value: _iso_date(label, value, rules))


def optional_date(label: str) -> BeforeValidator:
    return BeforeValidator(lambda value: None if is_blank(value) else _iso_date(label, value, ()))


def required_choice(choices: type[StrEnum], message: str) -> BeforeValidator:
    def validate(value: Any) -> StrEnum:
        if not isinstance(value, str) or value not in list(choices):
            fail(message)
        return choices(value)

    return BeforeValidator(validate)


def optional_choice(choices: type[StrEnum], message: str) -> BeforeValidator:
    def validate(value: Any) -> StrEnum | None:
        if is_blank(value):
            return None
        if not isinstance(value, str) or value not in list(choices):
            fail(message)
        return choices(value)

    return BeforeValidator(validate)
