"""Usage summaries, time series and activity (docs/API.md §3.7, ARCHITECTURE §5, §7.4).

Services never commit; routes own transactions.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Final
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.db.models import KeyStatus, UsageCounter, UsagePeriod
from droutey.db.queries import usage as usage_queries
from droutey.db.queries.keys import get_key_names, list_unrevoked_keys
from droutey.db.queries.providers import list_providers
from droutey.db.queries.usage import RequestLogView, TimeseriesTotals
from droutey.proxy.accounting import Outcome
from droutey.proxy.registry import ActiveRequestRegistry

OUTCOME_NAMES: Final[tuple[str, ...]] = tuple(outcome.value for outcome in Outcome)

_ZERO_COST: Final[Decimal] = Decimal("0")


class UsageRange(StrEnum):
    DAY = "24h"
    WEEK = "7d"
    MONTH = "30d"


@dataclass(frozen=True, slots=True)
class UsageTotals:
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    estimated_cost: Decimal = _ZERO_COST


@dataclass(frozen=True, slots=True)
class KeyUsage:
    key_id: UUID
    key_name: str
    provider_id: UUID
    status: KeyStatus
    totals: UsageTotals
    daily_cost_limit: Decimal | None
    monthly_cost_limit: Decimal | None


@dataclass(frozen=True, slots=True)
class ProviderUsage:
    provider_id: UUID
    provider_name: str
    totals: UsageTotals
    daily_cost_limit: Decimal | None
    monthly_cost_limit: Decimal | None


@dataclass(frozen=True, slots=True)
class UsageSummaryData:
    period: UsagePeriod
    period_start: date
    totals: UsageTotals
    by_key: list[KeyUsage]
    by_provider: list[ProviderUsage]
    outcomes: dict[str, int]


@dataclass(frozen=True, slots=True)
class RequestLogPage:
    items: list[RequestLogView]
    next_cursor: tuple[datetime, UUID] | None


@dataclass(frozen=True, slots=True)
class ActiveRequestView:
    request_id: UUID
    key_id: UUID
    key_name: str | None
    provider_id: UUID
    model: str | None
    stream: bool
    started_at: datetime
    age_ms: int


def _period_bounds(period: UsagePeriod, now: datetime) -> tuple[date, datetime, datetime]:
    today = now.astimezone(UTC).date()
    period_start = date(today.year, today.month, 1) if period is UsagePeriod.MONTH else today
    start = datetime(period_start.year, period_start.month, period_start.day, tzinfo=UTC)
    if period is UsagePeriod.MONTH:
        if period_start.month == 12:
            end = start.replace(year=period_start.year + 1, month=1)
        else:
            end = start.replace(month=period_start.month + 1)
    else:
        end = start + timedelta(days=1)
    return period_start, start, end


def _totals_from_counter(counter: UsageCounter) -> UsageTotals:
    return UsageTotals(
        requests=counter.requests,
        input_tokens=counter.input_tokens,
        output_tokens=counter.output_tokens,
        cache_read_tokens=counter.cache_read_tokens,
        cache_write_tokens=counter.cache_write_tokens,
        estimated_cost=counter.estimated_cost,
    )


def _sum_counters(counters: list[UsageCounter]) -> UsageTotals:
    totals = UsageTotals()
    for counter in counters:
        totals = UsageTotals(
            requests=totals.requests + counter.requests,
            input_tokens=totals.input_tokens + counter.input_tokens,
            output_tokens=totals.output_tokens + counter.output_tokens,
            cache_read_tokens=totals.cache_read_tokens + counter.cache_read_tokens,
            cache_write_tokens=totals.cache_write_tokens + counter.cache_write_tokens,
            estimated_cost=totals.estimated_cost + counter.estimated_cost,
        )
    return totals


@dataclass(frozen=True, slots=True)
class TimeseriesPoint:
    start: datetime
    totals: TimeseriesTotals


@dataclass(frozen=True, slots=True)
class UsageTimeseriesData:
    range: UsageRange
    bucket: str
    start: datetime
    end: datetime
    points: list[TimeseriesPoint]
    previous: TimeseriesTotals
    previous_complete: bool


def _timeseries_window(range_: UsageRange, now: datetime) -> tuple[str, timedelta, int, datetime]:
    """Return (bucket unit, bucket size, bucket count, window end) for a range, UTC-aligned."""
    current = now.astimezone(UTC)
    if range_ is UsageRange.DAY:
        end = current.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        return "hour", timedelta(hours=1), 24, end
    end = current.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    return "day", timedelta(days=1), (7 if range_ is UsageRange.WEEK else 30), end


async def get_usage_timeseries(
    session: AsyncSession,
    range_: UsageRange,
    *,
    key_id: UUID | None,
    provider_id: UUID | None,
    now: datetime,
    retention_days: int,
) -> UsageTimeseriesData:
    """Zero-filled usage buckets from request_logs plus totals for the preceding equal window."""
    unit, step, count, end = _timeseries_window(range_, now)
    start = end - step * count
    previous_start = start - step * count

    by_bucket = await usage_queries.get_log_totals_by_bucket(
        session,
        unit,
        start=start,
        end=end,
        key_id=key_id,
        provider_id=provider_id,
        success=Outcome.SUCCESS.value,
        rejected=Outcome.REJECTED.value,
    )
    points = [
        TimeseriesPoint(start=bucket_start, totals=by_bucket.get(bucket_start, TimeseriesTotals()))
        for bucket_start in (start + step * index for index in range(count))
    ]

    # Past log retention the previous window is (partly) deleted; a comparison would mislead, so skip it.
    previous_complete = previous_start >= now.astimezone(UTC) - timedelta(days=retention_days)
    previous = TimeseriesTotals()
    if previous_complete:
        previous = await usage_queries.get_log_totals(
            session,
            start=previous_start,
            end=start,
            key_id=key_id,
            provider_id=provider_id,
            success=Outcome.SUCCESS.value,
            rejected=Outcome.REJECTED.value,
        )

    return UsageTimeseriesData(
        range=range_,
        bucket=unit,
        start=start,
        end=end,
        points=points,
        previous=previous,
        previous_complete=previous_complete,
    )


async def get_usage_summary(session: AsyncSession, period: UsagePeriod) -> UsageSummaryData:
    """Build the usage summary for the current UTC day or month."""
    period_start, start, end = _period_bounds(period, clock.utcnow())

    counter_rows = await usage_queries.list_period_counters(session, period, period_start)

    counters_by_key: dict[UUID, UsageCounter] = {}
    counters_by_provider: dict[UUID, list[UsageCounter]] = {}
    all_counters: list[UsageCounter] = []
    for row_counter, row_provider_id in counter_rows:
        counters_by_key[row_counter.local_key_id] = row_counter
        counters_by_provider.setdefault(row_provider_id, []).append(row_counter)
        all_counters.append(row_counter)

    keys = await list_unrevoked_keys(session)
    providers = await list_providers(session)

    by_key: list[KeyUsage] = []
    for key in keys:
        key_counter = counters_by_key.get(key.id)
        by_key.append(
            KeyUsage(
                key_id=key.id,
                key_name=key.name,
                provider_id=key.provider_id,
                status=key.status,
                totals=_totals_from_counter(key_counter) if key_counter is not None else UsageTotals(),
                daily_cost_limit=key.daily_cost_limit,
                monthly_cost_limit=key.monthly_cost_limit,
            )
        )

    by_provider: list[ProviderUsage] = []
    for provider in providers:
        provider_counters = counters_by_provider.get(provider.id, [])
        by_provider.append(
            ProviderUsage(
                provider_id=provider.id,
                provider_name=provider.name,
                totals=_sum_counters(provider_counters) if provider_counters else UsageTotals(),
                daily_cost_limit=provider.daily_cost_limit,
                monthly_cost_limit=provider.monthly_cost_limit,
            )
        )

    outcome_counts = await usage_queries.count_logs_by_outcome(session, start, end)
    outcomes: dict[str, int] = {name: 0 for name in OUTCOME_NAMES}
    extras: list[tuple[str, int]] = []
    for outcome, count in outcome_counts.items():
        if outcome in outcomes:
            outcomes[outcome] = count
        else:
            extras.append((outcome, count))
    for outcome, count in sorted(extras):
        outcomes[outcome] = count

    return UsageSummaryData(
        period=period,
        period_start=period_start,
        totals=_sum_counters(all_counters),
        by_key=by_key,
        by_provider=by_provider,
        outcomes=outcomes,
    )


async def list_request_logs(
    session: AsyncSession,
    *,
    limit: int,
    before: tuple[datetime, UUID] | None = None,
    key_id: UUID | None = None,
    provider_id: UUID | None = None,
    outcome: Outcome | None = None,
) -> RequestLogPage:
    """Return one newest-first page of request logs with key and provider names."""
    rows = await usage_queries.list_request_logs(
        session,
        limit=limit + 1,
        before=before,
        key_id=key_id,
        provider_id=provider_id,
        outcome=outcome.value if outcome is not None else None,
    )
    items = rows[:limit]
    next_cursor: tuple[datetime, UUID] | None = None
    if len(rows) > limit and items:
        last_log = items[-1].log
        next_cursor = (last_log.started_at, last_log.id)
    return RequestLogPage(items=items, next_cursor=next_cursor)


async def list_active_requests(
    session: AsyncSession, registry: ActiveRequestRegistry
) -> list[ActiveRequestView]:
    """Combine the in-flight registry snapshot with a single key-name lookup."""
    infos = registry.snapshot()
    if not infos:
        return []
    key_ids = {info.key_id for info in infos}
    names = await get_key_names(session, key_ids)
    return [
        ActiveRequestView(
            request_id=info.request_id,
            key_id=info.key_id,
            key_name=names.get(info.key_id),
            provider_id=info.provider_id,
            model=info.model,
            stream=info.stream,
            started_at=info.started_at,
            age_ms=info.age_ms,
        )
        for info in infos
    ]
