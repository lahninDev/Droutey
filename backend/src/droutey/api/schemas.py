"""Types shared by several admin areas. Each area keeps its own models in ``routes/<area>/schemas.py``."""

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, model_validator


def _is_storable(text: str) -> bool:
    """Whether every supported database can store ``text``: no NUL and no unpaired surrogate."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return "\x00" not in text


class RequestModel(BaseModel):
    """Base of every request body: unknown fields and text that cannot be stored are refused."""

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _check_text(cls, data: Any) -> Any:
        pending = [data]
        while pending:
            value = pending.pop()
            if isinstance(value, str) and not _is_storable(value):
                raise ValueError("text must not contain NUL characters or unpaired surrogates")
            if isinstance(value, dict):
                pending += [*value.keys(), *value.values()]
            elif isinstance(value, list):
                pending += value
        return data


def _format_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


UtcTimestamp = Annotated[datetime, PlainSerializer(_format_timestamp, return_type=str, when_used="json")]

_MONEY_QUANTUM = Decimal("0.000001")


def format_money(value: Decimal) -> str:
    return format(value.quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_UP), "f")


MoneyOut = Annotated[Decimal, PlainSerializer(format_money, return_type=str, when_used="json")]


class Page[T](BaseModel):
    items: list[T] = Field(description="The entries of this page, newest first.")
    next_cursor: str | None = Field(
        description="Pass it as `cursor` to get the next page. `null` means this is the last page."
    )
