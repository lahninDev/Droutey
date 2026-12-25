"""Usage and activity request and response models."""

from datetime import date
from typing import Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    Field,
)

from droutey.api.schemas import MoneyOut, UtcTimestamp
from droutey.db.models import (
    KeyStatus,
    RequestLog,
    UsagePeriod,
)
from droutey.services.usage import UsageRange


class UsageTotalsOut(BaseModel):
    requests: int = Field(description="Billable requests sent to a provider in the period.", examples=[120])
    input_tokens: int = Field(
        description="Input tokens used in the period, not counting cached ones.", examples=[15230]
    )
    output_tokens: int = Field(description="Output tokens produced in the period.", examples=[4210])
    cache_read_tokens: int = Field(
        description="Input tokens read from the provider's cache in the period.", examples=[8000]
    )
    cache_write_tokens: int = Field(
        description="Input tokens written to the provider's cache in the period.", examples=[1200]
    )
    estimated_cost: MoneyOut = Field(
        description=(
            "Estimated cost in USD in the period, from the model prices. Requests without a known price add"
            " nothing."
        ),
        examples=["0.412000"],
    )


class UsageByKeyOut(BaseModel):
    key_id: UUID = Field(description="The key's id.")
    key_name: str = Field(description="The key's name.", examples=["hermes-agent"])
    provider_id: UUID = Field(description="The provider the key belongs to.")
    status: KeyStatus = Field(
        description="The key's current status. Revoked keys are not listed.", examples=["active"]
    )
    requests: int = Field(
        description="Billable requests sent to a provider by this key in the period.", examples=[120]
    )
    input_tokens: int = Field(
        description="Input tokens used by this key in the period, not counting cached ones.", examples=[15230]
    )
    output_tokens: int = Field(
        description="Output tokens produced by this key in the period.", examples=[4210]
    )
    cache_read_tokens: int = Field(
        description="Input tokens read from the provider's cache by this key in the period.", examples=[8000]
    )
    cache_write_tokens: int = Field(
        description="Input tokens written to the provider's cache by this key in the period.", examples=[1200]
    )
    estimated_cost: MoneyOut = Field(
        description=(
            "Estimated cost in USD by this key in the period, from the model prices. Requests without a "
            "known price add nothing."
        ),
        examples=["0.412000"],
    )
    daily_cost_limit: MoneyOut | None = Field(
        description="The key's budget in USD per UTC day. `null` means no limit.", examples=["5.000000"]
    )
    monthly_cost_limit: MoneyOut | None = Field(
        description="The key's budget in USD per UTC month. `null` means no limit.", examples=["100.000000"]
    )


class UsageByProviderOut(BaseModel):
    provider_id: UUID = Field(description="The provider's id.")
    provider_name: str = Field(description="The provider's name.", examples=["anthropic-main"])
    requests: int = Field(
        description="Billable requests sent through this provider in the period.",
        examples=[120],
    )
    input_tokens: int = Field(
        description="Input tokens used through this provider in the period, not counting cached ones.",
        examples=[15230],
    )
    output_tokens: int = Field(
        description="Output tokens produced through this provider in the period.", examples=[4210]
    )
    cache_read_tokens: int = Field(
        description="Input tokens read from the provider's cache through this provider in the period.",
        examples=[8000],
    )
    cache_write_tokens: int = Field(
        description="Input tokens written to the provider's cache through this provider in the period.",
        examples=[1200],
    )
    estimated_cost: MoneyOut = Field(
        description=(
            "Estimated cost in USD through this provider in the period, from the model prices. Requests "
            "without a known price add nothing."
        ),
        examples=["0.412000"],
    )
    daily_cost_limit: MoneyOut | None = Field(
        description="The provider's budget in USD per UTC day. `null` means no limit.", examples=["5.000000"]
    )
    monthly_cost_limit: MoneyOut | None = Field(
        description="The provider's budget in USD per UTC month. `null` means no limit.",
        examples=["100.000000"],
    )


class UsageSummary(BaseModel):
    period: UsagePeriod = Field(description="The kind of period that was asked for.", examples=["day"])
    period_start: date = Field(description="First UTC date of the period.", examples=["2026-12-17"])
    totals: UsageTotalsOut = Field(
        description="Usage of all keys together, including revoked keys that have not been deleted."
    )
    by_key: list[UsageByKeyOut] = Field(
        description="One entry for every key that is not revoked, also with no usage."
    )
    by_provider: list[UsageByProviderOut] = Field(
        description="One entry for every provider, also with no usage."
    )
    outcomes: dict[str, int] = Field(
        description=(
            "Number of logged requests in the period for each outcome. Known outcomes are listed even when "
            "zero."
        ),
        examples=[{"success": 118, "rejected": 2, "upstream_error": 0}],
    )


class UsageTimeseriesTotals(BaseModel):
    requests: int = Field(
        description="Logged requests in this span of time, including rejected and failed ones.", examples=[12]
    )
    success: int = Field(description="Requests in this span of time with outcome `success`.", examples=[10])
    rejected: int = Field(
        description="Requests in this span of time that Droutey refused, with outcome `rejected`.",
        examples=[1],
    )
    failed: int = Field(
        description="Requests in this span of time with any outcome other than `success` and `rejected`.",
        examples=[1],
    )
    input_tokens: int = Field(
        description="Input tokens logged in this span of time, not counting cached ones.", examples=[15230]
    )
    output_tokens: int = Field(description="Output tokens logged in this span of time.", examples=[4210])
    cache_read_tokens: int = Field(
        description="Cache read tokens logged in this span of time.", examples=[8000]
    )
    cache_write_tokens: int = Field(
        description="Cache write tokens logged in this span of time.", examples=[1200]
    )
    estimated_cost: MoneyOut = Field(
        description="Estimated cost in USD in this span of time. Unknown costs count as zero.",
        examples=["0.004100"],
    )


class UsageTimeseriesPoint(UsageTimeseriesTotals):
    start: UtcTimestamp = Field(
        description="When the bucket starts, in UTC.", examples=["2026-12-17T10:30:00.000Z"]
    )


class UsageTimeseries(BaseModel):
    range: UsageRange = Field(description="The range that was asked for.", examples=["24h"])
    bucket: Literal["hour", "day"] = Field(
        description="Size of each point: an hour for `24h`, a day for `7d` and `30d`.", examples=["hour"]
    )
    start: UtcTimestamp = Field(
        description="Start of the first bucket.", examples=["2026-12-16T11:00:00.000Z"]
    )
    end: UtcTimestamp = Field(
        description="End of the last bucket. It can be in the future.", examples=["2026-12-17T11:00:00.000Z"]
    )
    points: list[UsageTimeseriesPoint] = Field(
        description="One point per bucket, oldest first: 24, 7 or 30 of them. Empty buckets hold zeros."
    )
    previous: UsageTimeseriesTotals = Field(
        description=(
            "Totals of the period of the same length just before `start`. All zeros when "
            "`previous_complete` is `false`."
        ),
    )
    previous_complete: bool = Field(
        description=(
            "`false` when the period before starts earlier than request logs are kept. Do not compare with "
            "`previous` then."
        ),
        examples=[True],
    )


class RequestLogOut(BaseModel):
    id: UUID = Field(description="The request's id.")
    started_at: UtcTimestamp = Field(
        description="When Droutey received the request.", examples=["2026-12-17T10:30:00.000Z"]
    )
    key_id: UUID | None = Field(
        description="The key used. `null` if no known key was recognised, or the key was deleted."
    )
    key_name: str | None = Field(
        description="The key's current name. `null` when `key_id` is `null`.", examples=["hermes-agent"]
    )
    provider_id: UUID | None = Field(description="The key's provider. `null` if no known key was recognised.")
    provider_name: str | None = Field(
        description="The provider's current name. `null` when `provider_id` is `null`.",
        examples=["anthropic-main"],
    )
    client_ip: str | None = Field(
        description="Network address the request came from, if known.", examples=["127.0.0.1"]
    )
    endpoint: str | None = Field(
        description="The proxy endpoint called. `null` if the key or the endpoint was not recognised.",
        examples=["anthropic.messages"],
    )
    model: str | None = Field(
        description="The model named in the request, cut to 128 characters. `null` if none was read.",
        examples=["claude-sonnet-4-5"],
    )
    stream: bool = Field(
        description="`true` for a streamed request. Requests refused by key or access checks show `false`.",
        examples=[True],
    )
    outcome: str = Field(
        description=(
            "How the request ended. `success`: a 2xx answer from the provider was passed on to the end. "
            "`rejected`: Droutey refused the request. Other values are failures."
        ),
        examples=["success"],
    )
    error_code: str | None = Field(
        description=(
            "Droutey's error code. `null` if Droutey reported no error, also when a provider's error was "
            "passed on."
        ),
        examples=["rate_limited"],
    )
    http_status: int | None = Field(
        description="Status code sent to the client. A stream that fails after starting keeps 200.",
        examples=[200],
    )
    upstream_status: int | None = Field(
        description="Status code the provider answered with. `null` if no answer was received.",
        examples=[200],
    )
    duration_ms: int | None = Field(
        description="Time from receiving the request to finishing it, in milliseconds.", examples=[2350]
    )
    ttfb_ms: int | None = Field(
        description=(
            "Time until the first piece of a streamed answer, in milliseconds. `null` when nothing was "
            "streamed."
        ),
        examples=[420],
    )
    input_tokens: int | None = Field(
        description="Input tokens of this request, not counting cached ones. `null` if not reported.",
        examples=[1520],
    )
    output_tokens: int | None = Field(
        description="Output tokens of this request. `null` if not reported.", examples=[310]
    )
    cache_read_tokens: int | None = Field(
        description="Tokens this request read from the provider's cache. `null` if not reported.",
        examples=[800],
    )
    cache_write_tokens: int | None = Field(
        description="Tokens this request wrote to the provider's cache. `null` if not reported.",
        examples=[120],
    )
    usage_complete: bool = Field(
        description=(
            "`true` when the final answer or usage report was read: an OpenAI answer with a `usage` object,"
            " an Anthropic JSON answer, or an Anthropic stream that reached its end. When `false`, token "
            "counts and cost may be missing or partial."
        ),
        examples=[True],
    )
    estimated_cost: MoneyOut | None = Field(
        description=(
            "Estimated cost in USD from the model's price. `null` if there is no price or no token counts."
        ),
        examples=["0.004100"],
    )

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
    request_id: UUID = Field(description="The request's id. Its log entry gets the same id.")
    key_id: UUID = Field(description="The key that made the request.")
    key_name: str | None = Field(
        description="Name of that key. `null` if it no longer exists.", examples=["hermes-agent"]
    )
    provider_id: UUID = Field(description="The provider the request is sent to.")
    model: str | None = Field(
        description="The model named in the request. `null` if the request names none.",
        examples=["claude-sonnet-4-5"],
    )
    stream: bool = Field(description="Whether the request asked for a streamed answer.", examples=[True])
    started_at: UtcTimestamp = Field(
        description="When Droutey received this request.", examples=["2026-12-17T10:30:00.000Z"]
    )
    age_ms: int = Field(
        description="How long the request has been running, in milliseconds.", examples=[5400]
    )


class MetaOut(BaseModel):
    version: str = Field(description="Droutey version.", examples=["1.0.1"])
    public_base_url: str | None = Field(
        description="Public address of this server, from `DROUTEY_PUBLIC_BASE_URL`. `null` if not set.",
        examples=["https://droutey.example.com"],
    )
    proxy_enabled: bool = Field(
        description="`false` when the kill switch has turned the proxy off.", examples=[True]
    )
    dropped_usage_records: int = Field(
        description="Usage records lost because the write queue was full, since the server started.",
        examples=[0],
    )
    log_retention_days: int = Field(
        description="Request logs older than this many days are deleted.", examples=[30]
    )
    revoked_key_retention_days: int = Field(
        description="Revoked keys are deleted this many days after being revoked. `0` means they are kept.",
        examples=[30],
    )
