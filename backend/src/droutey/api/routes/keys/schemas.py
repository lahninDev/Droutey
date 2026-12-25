"""Local key request and response models."""

from decimal import Decimal
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
)

from droutey.api.schemas import MoneyOut, RequestModel, UtcTimestamp
from droutey.db.models import (
    KeyStatus,
    LocalKey,
)

KeyName = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
ModelPattern = Annotated[str, Field(min_length=1, max_length=128)]
# request_logs/local_keys limit columns are INTEGER (int32); a larger value passes Pydantic but
# overflows the DB INSERT. Bound it so an out-of-range limit is a clean 422, not a 500.
_INT32_MAX = 2_147_483_647
PositiveLimit = Annotated[int, Field(gt=0, le=_INT32_MAX)]
NonNegativeMoney = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=6)]


class KeyCreate(RequestModel):
    name: KeyName = Field(
        description="Unique name. Lowercase letters, digits and hyphens.", examples=["hermes-agent"]
    )
    provider_id: UUID = Field(
        description="The provider this key sends requests to. It cannot be changed later."
    )
    allowed_models: list[ModelPattern] = Field(
        default_factory=list,
        max_length=50,
        description="Models the key may use. `*` matches any text. An empty list allows every model.",
        examples=[["claude-sonnet-*"]],
    )
    rpm_limit: PositiveLimit | None = Field(
        default=None, description="Requests allowed per minute. `null` means no limit.", examples=[30]
    )
    max_concurrency: PositiveLimit | None = Field(
        default=None, description="Requests allowed at the same time. `null` means no limit.", examples=[2]
    )
    daily_request_limit: PositiveLimit | None = Field(
        default=None, description="Requests allowed per UTC day. `null` means no limit.", examples=[1000]
    )
    daily_cost_limit: NonNegativeMoney | None = Field(
        default=None, description="Budget in USD per UTC day. `null` means no limit.", examples=["5.000000"]
    )
    monthly_cost_limit: NonNegativeMoney | None = Field(
        default=None,
        description="Budget in USD per UTC month. `null` means no limit.",
        examples=["100.000000"],
    )
    max_request_seconds: PositiveLimit | None = Field(
        default=None,
        description="Longest time one request may take, in seconds. `null` means no limit.",
        examples=[600],
    )
    expires_at: AwareDatetime | None = Field(
        default=None,
        description="When the key stops working. It must be in the future. `null` means never.",
        examples=["2027-06-30T00:00:00Z"],
    )


class KeyUpdate(RequestModel):
    name: KeyName | None = Field(
        default=None,
        description="Unique name. Lowercase letters, digits and hyphens.",
        examples=["hermes-agent"],
    )
    allowed_models: list[ModelPattern] | None = Field(
        default=None,
        max_length=50,
        description="Models the key may use. `*` matches any text. An empty list allows every model.",
        examples=[["claude-sonnet-*"]],
    )
    status: Literal["active", "disabled"] | None = Field(
        default=None,
        description="Enable or disable the key. To revoke it, use the revoke endpoint.",
        examples=["disabled"],
    )
    rpm_limit: PositiveLimit | None = Field(
        default=None, description="Requests allowed per minute. `null` means no limit.", examples=[30]
    )
    max_concurrency: PositiveLimit | None = Field(
        default=None, description="Requests allowed at the same time. `null` means no limit.", examples=[2]
    )
    daily_request_limit: PositiveLimit | None = Field(
        default=None, description="Requests allowed per UTC day. `null` means no limit.", examples=[1000]
    )
    daily_cost_limit: NonNegativeMoney | None = Field(
        default=None, description="Budget in USD per UTC day. `null` means no limit.", examples=["5.000000"]
    )
    monthly_cost_limit: NonNegativeMoney | None = Field(
        default=None,
        description="Budget in USD per UTC month. `null` means no limit.",
        examples=["100.000000"],
    )
    max_request_seconds: PositiveLimit | None = Field(
        default=None,
        description="Longest time one request may take, in seconds. `null` means no limit.",
        examples=[600],
    )
    expires_at: AwareDatetime | None = Field(
        default=None,
        description="When the key stops working. A past time expires it now. `null` means never.",
        examples=["2027-06-30T00:00:00Z"],
    )


def _key_out_fields(key: LocalKey, provider_name: str) -> dict[str, Any]:
    return {
        "id": key.id,
        "name": key.name,
        "provider_id": key.provider_id,
        "provider_name": provider_name,
        "key_prefix": key.key_prefix,
        "status": key.status,
        "allowed_models": list(key.allowed_models),
        "rpm_limit": key.rpm_limit,
        "max_concurrency": key.max_concurrency,
        "daily_request_limit": key.daily_request_limit,
        "daily_cost_limit": key.daily_cost_limit,
        "monthly_cost_limit": key.monthly_cost_limit,
        "max_request_seconds": key.max_request_seconds,
        "expires_at": key.expires_at,
        "created_at": key.created_at,
        "updated_at": key.updated_at,
        "last_used_at": key.last_used_at,
        "revoked_at": key.revoked_at,
    }


class KeyOut(BaseModel):
    id: UUID = Field(description="The key's id.")
    name: str = Field(
        description="Unique name. Lowercase letters, digits and hyphens.", examples=["hermes-agent"]
    )
    provider_id: UUID = Field(description="The provider this key sends requests to.")
    provider_name: str = Field(description="The provider's name.", examples=["anthropic-main"])
    key_prefix: str = Field(
        description="Start of the secret, to recognise the key.", examples=["drt_8kQ2xYz1"]
    )
    status: KeyStatus = Field(
        description="`disabled` can be undone. `revoked` is permanent.", examples=["active"]
    )
    allowed_models: list[str] = Field(
        description="Models the key may use. `*` matches any text. An empty list allows every model.",
        examples=[["claude-sonnet-*"]],
    )
    rpm_limit: int | None = Field(
        description="Requests allowed per minute. `null` means no limit.", examples=[30]
    )
    max_concurrency: int | None = Field(
        description="Requests allowed at the same time. `null` means no limit.", examples=[2]
    )
    daily_request_limit: int | None = Field(
        description="Requests allowed per UTC day. `null` means no limit.", examples=[1000]
    )
    daily_cost_limit: MoneyOut | None = Field(
        description="Budget in USD per UTC day. `null` means no limit.", examples=["5.000000"]
    )
    monthly_cost_limit: MoneyOut | None = Field(
        description="Budget in USD per UTC month. `null` means no limit.", examples=["100.000000"]
    )
    max_request_seconds: int | None = Field(
        description="Longest time one request may take, in seconds. `null` means no limit.", examples=[600]
    )
    expires_at: UtcTimestamp | None = Field(
        description="When the key stops working. `null` means never.", examples=["2027-06-30T00:00:00.000Z"]
    )
    created_at: UtcTimestamp = Field(
        description="When the key was created.", examples=["2026-12-17T10:30:00.000Z"]
    )
    updated_at: UtcTimestamp = Field(
        description="When the key was last changed.", examples=["2026-12-17T10:30:00.000Z"]
    )
    last_used_at: UtcTimestamp | None = Field(
        description="When the key last made a request. `null` means never.",
        examples=["2026-12-20T08:15:00.000Z"],
    )
    revoked_at: UtcTimestamp | None = Field(
        description="When the key was revoked. `null` means it is not revoked."
    )

    @classmethod
    def from_model(cls, key: LocalKey, provider_name: str) -> Self:
        return cls(**_key_out_fields(key, provider_name))


class KeyMutationOut(KeyOut):
    aborted_requests: int = Field(
        default=0, description="Running requests that this change stopped.", examples=[0]
    )

    @classmethod
    def from_view(cls, key: LocalKey, provider_name: str, *, aborted_requests: int = 0) -> Self:
        return cls(**_key_out_fields(key, provider_name), aborted_requests=aborted_requests)


class PurgeRevokedOut(BaseModel):
    deleted: int = Field(description="How many keys were deleted.", examples=[3])


class KeyCreatedOut(BaseModel):
    key: KeyOut = Field(description="The new key.")
    secret: str = Field(
        description="The full key. It is shown only once and cannot be recovered.", examples=["drt_8kQ2xYz1…"]
    )
