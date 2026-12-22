"""Admin API Pydantic schemas (docs/API.md §3).

One section per resource; later tasks append their schemas below. Request models forbid extra fields.
"""

from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    WithJsonSchema,
    field_validator,
    model_validator,
)

from droutey.models import (
    AdminSession,
    AuditEvent,
    KeyStatus,
    LocalKey,
    ModelPrice,
    Provider,
    ProviderKind,
    RequestLog,
    RouterSettings,
    UsagePeriod,
)
from droutey.services.usage import UsageRange


def _format_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


UtcTimestamp = Annotated[datetime, PlainSerializer(_format_timestamp, return_type=str, when_used="json")]

_MONEY_QUANTUM = Decimal("0.000001")


def _format_money(value: Decimal) -> str:
    return format(value.quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_UP), "f")


MoneyOut = Annotated[Decimal, PlainSerializer(_format_money, return_type=str, when_used="json")]

# --- auth (T-201) ---


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str
    new_password: str = Field(min_length=12, max_length=256)


class SessionOut(BaseModel):
    expires_at: UtcTimestamp

    @classmethod
    def from_model(cls, admin_session: AdminSession) -> Self:
        return cls(expires_at=admin_session.expires_at)


# --- settings (T-202) ---


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proxy_enabled: bool


class SettingsOut(BaseModel):
    proxy_enabled: bool
    updated_at: UtcTimestamp
    aborted_requests: int = 0

    @classmethod
    def from_model(cls, row: RouterSettings, *, aborted_requests: int = 0) -> Self:
        return cls(
            proxy_enabled=row.proxy_enabled,
            updated_at=row.updated_at,
            aborted_requests=aborted_requests,
        )


# --- providers (T-203) ---

ProviderName = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
MoneyIn = Annotated[
    Decimal,
    Field(ge=0, max_digits=18, decimal_places=6, allow_inf_nan=False),
]


class ProviderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ProviderName
    kind: ProviderKind
    base_url: str = Field(min_length=1, max_length=512)
    credential: str = Field(min_length=1, max_length=4096)
    enabled: bool = True
    daily_cost_limit: MoneyIn | None = None
    monthly_cost_limit: MoneyIn | None = None


class ProviderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ProviderName | None = None
    base_url: str | None = Field(default=None, min_length=1, max_length=512)
    enabled: bool | None = None
    daily_cost_limit: MoneyIn | None = None
    monthly_cost_limit: MoneyIn | None = None

    @field_validator("name", "base_url", "enabled", mode="before")
    @classmethod
    def _reject_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("must not be null")
        return value


class ProviderCredentialUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    credential: str = Field(min_length=1, max_length=4096)


class ProviderOut(BaseModel):
    id: UUID
    name: str
    kind: ProviderKind
    base_url: str
    credential_hint: str
    enabled: bool
    daily_cost_limit: MoneyOut | None
    monthly_cost_limit: MoneyOut | None
    key_count: int
    created_at: UtcTimestamp
    updated_at: UtcTimestamp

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
    aborted_requests: int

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
    ok: bool
    upstream_status: int | None
    latency_ms: int
    message: str
    model_count: int | None


# --- audit (T-202) ---


class AuditEventOut(BaseModel):
    id: UUID
    at: UtcTimestamp
    actor: str
    action: str
    target_type: str | None
    target_id: UUID | None
    details: dict[str, Any]

    @classmethod
    def from_model(cls, event: AuditEvent) -> Self:
        return cls(
            id=event.id,
            at=event.at,
            actor=str(event.actor),
            action=event.action,
            target_type=event.target_type,
            target_id=event.target_id,
            details=event.details,
        )


# --- pagination (T-202) ---


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None


# --- prices (T-205) ---

_PRICE_REQUIRED_FIELDS = ("model_pattern", "input_per_mtok", "output_per_mtok")


def _require_decimal_string(value: object) -> object:
    if not isinstance(value, (str, Decimal)):
        raise ValueError("must be a decimal string")
    return value


PriceMoney = Annotated[
    Decimal,
    BeforeValidator(_require_decimal_string),
    Field(ge=0, max_digits=18, decimal_places=6, allow_inf_nan=False),
    PlainSerializer(_format_money, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string"}),
]


class PriceOut(BaseModel):
    id: UUID
    provider_id: UUID
    model_pattern: str
    input_per_mtok: PriceMoney
    output_per_mtok: PriceMoney
    cache_read_per_mtok: PriceMoney | None
    cache_write_per_mtok: PriceMoney | None
    created_at: UtcTimestamp
    updated_at: UtcTimestamp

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
    model: str
    price: PriceOut | None


class PriceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_pattern: str = Field(min_length=1, max_length=128)
    input_per_mtok: PriceMoney
    output_per_mtok: PriceMoney
    cache_read_per_mtok: PriceMoney | None = None
    cache_write_per_mtok: PriceMoney | None = None


class PriceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_pattern: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    input_per_mtok: PriceMoney | None = None
    output_per_mtok: PriceMoney | None = None
    cache_read_per_mtok: PriceMoney | None = None
    cache_write_per_mtok: PriceMoney | None = None

    @model_validator(mode="after")
    def _reject_null_non_nullable(self) -> Self:
        for field_name in _PRICE_REQUIRED_FIELDS:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null")
        return self


# --- keys (T-204) ---

KeyName = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
ModelPattern = Annotated[str, Field(min_length=1, max_length=128)]
# request_logs/local_keys limit columns are INTEGER (int32); a larger value passes Pydantic but
# overflows the DB INSERT. Bound it so an out-of-range limit is a clean 422, not a 500.
_INT32_MAX = 2_147_483_647
PositiveLimit = Annotated[int, Field(gt=0, le=_INT32_MAX)]
NonNegativeMoney = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=6)]


class KeyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: KeyName
    provider_id: UUID
    allowed_models: list[ModelPattern] = Field(default_factory=list, max_length=50)
    rpm_limit: PositiveLimit | None = None
    max_concurrency: PositiveLimit | None = None
    daily_request_limit: PositiveLimit | None = None
    daily_cost_limit: NonNegativeMoney | None = None
    monthly_cost_limit: NonNegativeMoney | None = None
    max_request_seconds: PositiveLimit | None = None
    expires_at: AwareDatetime | None = None


class KeyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: KeyName | None = None
    allowed_models: list[ModelPattern] | None = Field(default=None, max_length=50)
    status: Literal["active", "disabled"] | None = None
    rpm_limit: PositiveLimit | None = None
    max_concurrency: PositiveLimit | None = None
    daily_request_limit: PositiveLimit | None = None
    daily_cost_limit: NonNegativeMoney | None = None
    monthly_cost_limit: NonNegativeMoney | None = None
    max_request_seconds: PositiveLimit | None = None
    expires_at: AwareDatetime | None = None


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
    id: UUID
    name: str
    provider_id: UUID
    provider_name: str
    key_prefix: str
    status: KeyStatus
    allowed_models: list[str]
    rpm_limit: int | None
    max_concurrency: int | None
    daily_request_limit: int | None
    daily_cost_limit: MoneyOut | None
    monthly_cost_limit: MoneyOut | None
    max_request_seconds: int | None
    expires_at: UtcTimestamp | None
    created_at: UtcTimestamp
    updated_at: UtcTimestamp
    last_used_at: UtcTimestamp | None
    revoked_at: UtcTimestamp | None

    @classmethod
    def from_model(cls, key: LocalKey, provider_name: str) -> Self:
        return cls(**_key_out_fields(key, provider_name))


class KeyMutationOut(KeyOut):
    aborted_requests: int = 0

    @classmethod
    def from_view(cls, key: LocalKey, provider_name: str, *, aborted_requests: int = 0) -> Self:
        return cls(**_key_out_fields(key, provider_name), aborted_requests=aborted_requests)


class PurgeRevokedOut(BaseModel):
    deleted: int


class KeyCreatedOut(BaseModel):
    key: KeyOut
    secret: str


# --- templates (model templates) ---


class ModelTemplateOut(BaseModel):
    id: str
    name: str
    input_per_mtok: MoneyOut
    output_per_mtok: MoneyOut
    cache_read_per_mtok: MoneyOut | None
    cache_write_per_mtok: MoneyOut | None
    context_window: int | None
    max_output_tokens: int | None


class ProviderTemplateOut(BaseModel):
    id: str
    name: str
    kind: ProviderKind
    base_url: str
    docs_url: str
    models: list[ModelTemplateOut]


class TemplatesOut(BaseModel):
    source: str
    source_url: str
    snapshot_date: str
    stale_notice: str
    providers: list[ProviderTemplateOut]


# --- usage (T-206) ---


class UsageTotalsOut(BaseModel):
    requests: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    estimated_cost: MoneyOut


class UsageByKeyOut(BaseModel):
    key_id: UUID
    key_name: str
    provider_id: UUID
    status: KeyStatus
    requests: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    estimated_cost: MoneyOut
    daily_cost_limit: MoneyOut | None
    monthly_cost_limit: MoneyOut | None


class UsageByProviderOut(BaseModel):
    provider_id: UUID
    provider_name: str
    requests: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    estimated_cost: MoneyOut
    daily_cost_limit: MoneyOut | None
    monthly_cost_limit: MoneyOut | None


class UsageSummary(BaseModel):
    period: UsagePeriod
    period_start: date
    totals: UsageTotalsOut
    by_key: list[UsageByKeyOut]
    by_provider: list[UsageByProviderOut]
    outcomes: dict[str, int]


class UsageTimeseriesTotals(BaseModel):
    requests: int
    success: int
    rejected: int
    failed: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    estimated_cost: MoneyOut


class UsageTimeseriesPoint(UsageTimeseriesTotals):
    start: UtcTimestamp


class UsageTimeseries(BaseModel):
    range: UsageRange
    bucket: Literal["hour", "day"]
    start: UtcTimestamp
    end: UtcTimestamp
    points: list[UsageTimeseriesPoint]
    previous: UsageTimeseriesTotals
    previous_complete: bool


class RequestLogOut(BaseModel):
    id: UUID
    started_at: UtcTimestamp
    key_id: UUID | None
    key_name: str | None
    provider_id: UUID | None
    provider_name: str | None
    client_ip: str | None
    endpoint: str | None
    model: str | None
    stream: bool
    outcome: str
    error_code: str | None
    http_status: int | None
    upstream_status: int | None
    duration_ms: int | None
    ttfb_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_write_tokens: int | None
    usage_complete: bool
    estimated_cost: MoneyOut | None

    @classmethod
    def from_model(cls, log: RequestLog, key_name: str | None, provider_name: str | None) -> Self:
        return cls(
            id=log.id,
            started_at=log.started_at,
            key_id=log.local_key_id,
            key_name=key_name,
            provider_id=log.provider_id,
            provider_name=provider_name,
            client_ip=log.client_ip,
            endpoint=log.endpoint,
            model=log.model,
            stream=log.stream,
            outcome=log.outcome,
            error_code=log.error_code,
            http_status=log.http_status,
            upstream_status=log.upstream_status,
            duration_ms=log.duration_ms,
            ttfb_ms=log.ttfb_ms,
            input_tokens=log.input_tokens,
            output_tokens=log.output_tokens,
            cache_read_tokens=log.cache_read_tokens,
            cache_write_tokens=log.cache_write_tokens,
            usage_complete=log.usage_complete,
            estimated_cost=log.estimated_cost,
        )


class ActiveRequestOut(BaseModel):
    request_id: UUID
    key_id: UUID
    key_name: str | None
    provider_id: UUID
    model: str | None
    stream: bool
    started_at: UtcTimestamp
    age_ms: int


class MetaOut(BaseModel):
    version: str
    public_base_url: str | None
    proxy_enabled: bool
    dropped_usage_records: int
    log_retention_days: int
    revoked_key_retention_days: int
