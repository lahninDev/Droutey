"""Model price request and response models."""

from decimal import Decimal
from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    Field,
    PlainSerializer,
    WithJsonSchema,
    model_validator,
)

from droutey.api.schemas import RequestModel, UtcTimestamp, format_money
from droutey.db.models import (
    ModelPrice,
)

_PRICE_REQUIRED_FIELDS = ("model_pattern", "input_per_mtok", "output_per_mtok")


def _require_decimal_string(value: object) -> object:
    if not isinstance(value, (str, Decimal)):
        raise ValueError("must be a decimal string")
    return value


PriceMoney = Annotated[
    Decimal,
    BeforeValidator(_require_decimal_string),
    Field(ge=0, max_digits=18, decimal_places=6, allow_inf_nan=False),
    PlainSerializer(format_money, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string"}),
]


class PriceOut(BaseModel):
    id: UUID = Field(description="The price's id.")
    provider_id: UUID = Field(description="The provider this price belongs to.")
    model_pattern: str = Field(
        description="A model name, or a pattern with `*`, `?` or `[...]`.", examples=["claude-sonnet-*"]
    )
    input_per_mtok: PriceMoney = Field(
        description="Price in USD per million input tokens.", examples=["3.000000"]
    )
    output_per_mtok: PriceMoney = Field(
        description="Price in USD per million output tokens.", examples=["15.000000"]
    )
    cache_read_per_mtok: PriceMoney | None = Field(
        description="Price in USD per million tokens read from cache. `null` means the input price is used.",
        examples=["0.300000"],
    )
    cache_write_per_mtok: PriceMoney | None = Field(
        description="Price in USD per million tokens written to cache. `null` means the input price is used.",
        examples=["3.750000"],
    )
    created_at: UtcTimestamp = Field(
        description="When the price was created.", examples=["2026-12-17T10:30:00.000Z"]
    )
    updated_at: UtcTimestamp = Field(
        description="When the price was last changed.", examples=["2026-12-17T10:30:00.000Z"]
    )

    @classmethod
    def from_model(cls, price: ModelPrice) -> Self:
        return cls(
            id=price.id,
            provider_id=price.provider_id,
            model_pattern=price.model_pattern,
            input_per_mtok=price.input_per_mtok,
            output_per_mtok=price.output_per_mtok,
            cache_read_per_mtok=price.cache_read_per_mtok,
            cache_write_per_mtok=price.cache_write_per_mtok,
            created_at=price.created_at,
            updated_at=price.updated_at,
        )


class ResolvedPriceOut(BaseModel):
    model: str = Field(description="The model name you asked about.", examples=["claude-sonnet-4-5"])
    price: PriceOut | None = Field(description="The price that applies. `null` if no pattern matches.")


class PriceCreate(RequestModel):
    model_pattern: str = Field(
        min_length=1,
        max_length=128,
        description="A model name, or a pattern with `*`, `?` or `[...]`.",
        examples=["claude-sonnet-*"],
    )
    input_per_mtok: PriceMoney = Field(
        description="Price in USD per million input tokens.", examples=["3.000000"]
    )
    output_per_mtok: PriceMoney = Field(
        description="Price in USD per million output tokens.", examples=["15.000000"]
    )
    cache_read_per_mtok: PriceMoney | None = Field(
        default=None,
        description="Price in USD per million tokens read from cache. `null` means the input price is used.",
        examples=["0.300000"],
    )
    cache_write_per_mtok: PriceMoney | None = Field(
        default=None,
        description="Price in USD per million tokens written to cache. `null` means the input price is used.",
        examples=["3.750000"],
    )


class PriceUpdate(RequestModel):
    model_pattern: Annotated[str, Field(min_length=1, max_length=128)] | None = Field(
        default=None,
        description="A model name, or a pattern with `*`, `?` or `[...]`.",
        examples=["claude-sonnet-*"],
    )
    input_per_mtok: PriceMoney | None = Field(
        default=None, description="Price in USD per million input tokens.", examples=["3.000000"]
    )
    output_per_mtok: PriceMoney | None = Field(
        default=None, description="Price in USD per million output tokens.", examples=["15.000000"]
    )
    cache_read_per_mtok: PriceMoney | None = Field(
        default=None,
        description="Price in USD per million tokens read from cache. `null` means the input price is used.",
        examples=["0.300000"],
    )
    cache_write_per_mtok: PriceMoney | None = Field(
        default=None,
        description="Price in USD per million tokens written to cache. `null` means the input price is used.",
        examples=["3.750000"],
    )

    @model_validator(mode="after")
    def _reject_null_non_nullable(self) -> Self:
        for field_name in _PRICE_REQUIRED_FIELDS:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")
        return self
