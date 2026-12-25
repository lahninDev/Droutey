"""Provider request and response models."""

from decimal import Decimal
from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    Field,
    field_validator,
)

from droutey.api.schemas import MoneyOut, RequestModel, UtcTimestamp
from droutey.db.models import (
    Provider,
    ProviderKind,
)

ProviderName = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
MoneyIn = Annotated[
    Decimal,
    Field(ge=0, max_digits=18, decimal_places=6, allow_inf_nan=False),
]


class ProviderCreate(RequestModel):
    name: ProviderName = Field(
        description="Unique name. Lowercase letters, digits and hyphens.", examples=["anthropic-main"]
    )
    kind: ProviderKind = Field(
        description="Which API the provider speaks: `openai` or `anthropic`.", examples=["anthropic"]
    )
    base_url: str = Field(
        min_length=1,
        max_length=512,
        description="Address of the upstream API, without the endpoint path.",
        examples=["https://api.anthropic.com"],
    )
    credential: str = Field(
        min_length=1,
        max_length=4096,
        description="The upstream API key. It is stored encrypted and never returned.",
        examples=["your-provider-api-key"],
    )
    enabled: bool = Field(
        default=True, description="Whether the provider's keys may send requests.", examples=[True]
    )
    daily_cost_limit: MoneyIn | None = Field(
        default=None,
        description="Budget in USD per UTC day for this provider. `null` means no limit.",
        examples=["20.000000"],
    )
    monthly_cost_limit: MoneyIn | None = Field(
        default=None,
        description="Budget in USD per UTC month for this provider. `null` means no limit.",
        examples=["300.000000"],
    )


class ProviderUpdate(RequestModel):
    name: ProviderName | None = Field(
        default=None,
        description="Unique name. Lowercase letters, digits and hyphens.",
        examples=["anthropic-main"],
    )
    base_url: str | None = Field(
        default=None,
        min_length=1,
        max_length=512,
        description="Address of the upstream API, without the endpoint path.",
        examples=["https://api.anthropic.com"],
    )
    enabled: bool | None = Field(
        default=None, description="Whether the provider's keys may send requests.", examples=[True]
    )
    daily_cost_limit: MoneyIn | None = Field(
        default=None,
        description="Budget in USD per UTC day for this provider. `null` means no limit.",
        examples=["20.000000"],
    )
    monthly_cost_limit: MoneyIn | None = Field(
        default=None,
        description="Budget in USD per UTC month for this provider. `null` means no limit.",
        examples=["300.000000"],
    )

    @field_validator("name", "base_url", "enabled", mode="before")
    @classmethod
    def _reject_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("must not be null")
        return value


class ProviderCredentialUpdate(RequestModel):
    credential: str = Field(
        min_length=1,
        max_length=4096,
        description="The upstream API key. It is stored encrypted and never returned.",
        examples=["your-provider-api-key"],
    )


class ProviderOut(BaseModel):
    id: UUID = Field(description="The provider's id.")
    name: str = Field(
        description="Unique name. Lowercase letters, digits and hyphens.", examples=["anthropic-main"]
    )
    kind: ProviderKind = Field(
        description="Which API the provider speaks: `openai` or `anthropic`.", examples=["anthropic"]
    )
    base_url: str = Field(
        description="Address of the upstream API, without the endpoint path.",
        examples=["https://api.anthropic.com"],
    )
    credential_hint: str = Field(
        description=(
            "The last four characters of the credential after `…`. "
            "Only `…` if it is shorter than 12 characters."
        ),
        examples=["…a1B2"],
    )
    enabled: bool = Field(description="Whether the provider's keys may send requests.", examples=[True])
    daily_cost_limit: MoneyOut | None = Field(
        description="Budget in USD per UTC day for this provider. `null` means no limit.",
        examples=["20.000000"],
    )
    monthly_cost_limit: MoneyOut | None = Field(
        description="Budget in USD per UTC month for this provider. `null` means no limit.",
        examples=["300.000000"],
    )
    key_count: int = Field(
        description="How many keys belong to this provider, revoked ones included.", examples=[3]
    )
    created_at: UtcTimestamp = Field(
        description="When the provider was created.", examples=["2026-12-17T10:30:00.000Z"]
    )
    updated_at: UtcTimestamp = Field(
        description="When the provider was last changed.", examples=["2026-12-17T10:30:00.000Z"]
    )

    @classmethod
    def from_model(cls, provider: Provider, key_count: int) -> Self:
        return cls(
            id=provider.id,
            name=provider.name,
            kind=provider.kind,
            base_url=provider.base_url,
            credential_hint=provider.credential_hint,
            enabled=provider.enabled,
            daily_cost_limit=provider.daily_cost_limit,
            monthly_cost_limit=provider.monthly_cost_limit,
            key_count=key_count,
            created_at=provider.created_at,
            updated_at=provider.updated_at,
        )


class ProviderPatchOut(ProviderOut):
    aborted_requests: int = Field(description="Running requests that this change stopped.", examples=[0])

    @classmethod
    def from_model(cls, provider: Provider, key_count: int, *, aborted_requests: int = 0) -> Self:
        return cls(
            id=provider.id,
            name=provider.name,
            kind=provider.kind,
            base_url=provider.base_url,
            credential_hint=provider.credential_hint,
            enabled=provider.enabled,
            daily_cost_limit=provider.daily_cost_limit,
            monthly_cost_limit=provider.monthly_cost_limit,
            key_count=key_count,
            created_at=provider.created_at,
            updated_at=provider.updated_at,
            aborted_requests=aborted_requests,
        )


class ProviderTestOut(BaseModel):
    ok: bool = Field(description="Whether the provider answered with a success status.", examples=[True])
    upstream_status: int | None = Field(
        description="HTTP status from the provider. `null` if no response arrived.", examples=[200]
    )
    latency_ms: int = Field(description="How long the request took, in milliseconds.", examples=[240])
    message: str = Field(
        description="Short result for a person.", examples=["Upstream connection successful."]
    )
    model_count: int | None = Field(
        description="Number of models in the reply. `null` if the test failed or there was no model list.",
        examples=[12],
    )
