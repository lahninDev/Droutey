"""Queries on ``request_logs`` and ``usage_counters``."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Final, cast
from uuid import UUID

from sqlalchemy import DateTime, String, and_, case, delete, func, insert, or_, select, type_coerce
from sqlalchemy.dialects.postgresql import Insert as PostgresInsert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import Insert as SqliteInsert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from droutey.db.models import LocalKey, Provider, RequestLog, UsageCounter, UsagePeriod

_ZERO_COST: Final[Decimal] = Decimal("0")

# --- budgets (request path) ---


async def get_budget_totals(
    session: AsyncSession,
    key_id: UUID,
    provider_id: UUID,
    day: date,
    month: date,
) -> tuple[int, Decimal, Decimal, Decimal, Decimal]:
    """The key's requests today, its cost today and this month, then its provider's cost today and this
    month, from the committed counters."""
    key_day = and_(
        UsageCounter.local_key_id == key_id,
        UsageCounter.period == UsagePeriod.DAY,
        UsageCounter.period_start == day,
    )
    key_month = and_(
        UsageCounter.local_key_id == key_id,
        UsageCounter.period == UsagePeriod.MONTH,
        UsageCounter.period_start == month,
    )
    provider_day = and_(
        LocalKey.provider_id == provider_id,
        UsageCounter.period == UsagePeriod.DAY,
        UsageCounter.period_start == day,
    )
    provider_month = and_(
        LocalKey.provider_id == provider_id,
        UsageCounter.period == UsagePeriod.MONTH,
        UsageCounter.period_start == month,
    )
    statement = (
        select(
            func.coalesce(func.sum(case((key_day, UsageCounter.requests), else_=0)), 0).label(
                "key_day_requests"
            ),
            func.coalesce(func.sum(case((key_day, UsageCounter.estimated_cost), else_=0)), 0).label(
                "key_day_cost"
            ),
            func.coalesce(func.sum(case((key_month, UsageCounter.estimated_cost), else_=0)), 0).label(
                "key_month_cost"
            ),
            func.coalesce(func.sum(case((provider_day, UsageCounter.estimated_cost), else_=0)), 0).label(
                "provider_day_cost"
            ),
            func.coalesce(func.sum(case((provider_month, UsageCounter.estimated_cost), else_=0)), 0).label(
                "provider_month_cost"
            ),
        )
        .select_from(UsageCounter)
        .join(LocalKey, LocalKey.id == UsageCounter.local_key_id)
        .where(
            or_(
                UsageCounter.local_key_id == key_id,
                LocalKey.provider_id == provider_id,
            ),
            or_(
                and_(
                    UsageCounter.period == UsagePeriod.DAY,
                    UsageCounter.period_start == day,
                ),
                and_(
                    UsageCounter.period == UsagePeriod.MONTH,
                    UsageCounter.period_start == month,
                ),
            ),
        )
    )
    row = (await session.execute(statement)).one()
    return (
        int(row.key_day_requests),
        Decimal(row.key_day_cost),
        Decimal(row.key_month_cost),
        Decimal(row.provider_day_cost),
        Decimal(row.provider_month_cost),
    )


# --- usage writer ---


async def insert_request_logs(session: AsyncSession, rows: Sequence[dict[str, Any]]) -> None:
    await session.execute(insert(RequestLog), rows)


def _counter_insert(session: AsyncSession) -> PostgresInsert | SqliteInsert:
    """The dialect's INSERT, which supports ``ON CONFLICT DO UPDATE``."""
    if session.get_bind().dialect.name == "sqlite":
        return sqlite_insert(UsageCounter)
    return pg_insert(UsageCounter)


async def add_request_to_counter(
    session: AsyncSession,
    key_id: UUID,
    period: UsagePeriod,
    period_start: date,
    *,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int,
    cache_write_tokens: int,
    estimated_cost: Decimal,
) -> None:
    """Add one request to one counter, creating the counter if needed."""
    statement = (
        _counter_insert(session)
        .values(
            local_key_id=key_id,
            period=period,
            period_start=period_start,
            requests=1,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
            estimated_cost=estimated_cost,
        )
        .on_conflict_do_update(
            index_elements=["local_key_id", "period", "period_start"],
            set_={
                "requests": UsageCounter.requests + 1,
                "input_tokens": UsageCounter.input_tokens + input_tokens,
                "output_tokens": UsageCounter.output_tokens + output_tokens,
                "cache_read_tokens": UsageCounter.cache_read_tokens + cache_read_tokens,
                "cache_write_tokens": UsageCounter.cache_write_tokens + cache_write_tokens,
                "estimated_cost": UsageCounter.estimated_cost + estimated_cost,
            },
        )
    )
    await session.execute(statement)


async def add_to_counters(session: AsyncSession, rows: Sequence[dict[str, Any]]) -> None:
    """Add each row's totals to its counter in one statement. A counter may appear only once."""
    statement = _counter_insert(session).values(rows)
    excluded = statement.excluded
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=["local_key_id", "period", "period_start"],
            set_={
                "requests": UsageCounter.requests + excluded.requests,
                "input_tokens": UsageCounter.input_tokens + excluded.input_tokens,
                "output_tokens": UsageCounter.output_tokens + excluded.output_tokens,
                "cache_read_tokens": UsageCounter.cache_read_tokens + excluded.cache_read_tokens,
                "cache_write_tokens": UsageCounter.cache_write_tokens + excluded.cache_write_tokens,
                "estimated_cost": UsageCounter.estimated_cost + excluded.estimated_cost,
            },
        )
    )


# --- dashboard and activity ---


@dataclass(frozen=True, slots=True)
class TimeseriesTotals:
    requests: int = 0
    success: int = 0
    rejected: int = 0
    failed: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    estimated_cost: Decimal = _ZERO_COST


@dataclass(frozen=True, slots=True)
class RequestLogView:
    log: RequestLog
    key_name: str | None
    provider_name: str | None


def _timeseries_columns(success: str, rejected: str) -> list[Any]:
    def tokens(column: Any) -> Any:
        return func.coalesce(func.sum(column), 0)

    return [
        func.count().label("requests"),
        func.count().filter(RequestLog.outcome == success).label("success"),
        func.count().filter(RequestLog.outcome == rejected).label("rejected"),
        func.count().filter(RequestLog.outcome.notin_((success, rejected))).label("failed"),
        tokens(RequestLog.input_tokens).label("input_tokens"),
        tokens(RequestLog.output_tokens).label("output_tokens"),
        tokens(RequestLog.cache_read_tokens).label("cache_read_tokens"),
        tokens(RequestLog.cache_write_tokens).label("cache_write_tokens"),
        func.coalesce(func.sum(RequestLog.estimated_cost), 0).label("estimated_cost"),
    ]


def _bucket_start(session: AsyncSession, unit: str) -> Any:
    """SQL for the naive UTC start of the hour or day that contains ``started_at``."""
    if session.get_bind().dialect.name != "sqlite":
        return func.date_trunc(unit, func.timezone("UTC", RequestLog.started_at))
    # SQLite stores fixed-width UTC text, so cutting it is exact. strftime() rounds to milliseconds and
    # would move 23:59:59.9996 into the next bucket.
    length, rest = (13, ":00:00") if unit == "hour" else (10, " 00:00:00")
    return type_coerce(func.substr(RequestLog.started_at, 1, length, type_=String) + rest, DateTime)


def _totals_from_row(row: Any) -> TimeseriesTotals:
    return TimeseriesTotals(
        requests=int(row.requests),
        success=int(row.success),
        rejected=int(row.rejected),
        failed=int(row.failed),
        input_tokens=int(row.input_tokens),
        output_tokens=int(row.output_tokens),
        cache_read_tokens=int(row.cache_read_tokens),
        cache_write_tokens=int(row.cache_write_tokens),
        estimated_cost=Decimal(row.estimated_cost),
    )


def _log_filters(start: datetime, end: datetime, key_id: UUID | None, provider_id: UUID | None) -> list[Any]:
    filters: list[Any] = [RequestLog.started_at >= start, RequestLog.started_at < end]
    if key_id is not None:
        filters.append(RequestLog.local_key_id == key_id)
    if provider_id is not None:
        filters.append(RequestLog.provider_id == provider_id)
    return filters


async def get_log_totals(
    session: AsyncSession,
    *,
    start: datetime,
    end: datetime,
    key_id: UUID | None,
    provider_id: UUID | None,
    success: str,
    rejected: str,
) -> TimeseriesTotals:
    """Totals of ``[start, end)``. Outcomes other than ``success`` and ``rejected`` count as failed."""
    statement = select(*_timeseries_columns(success, rejected)).where(
        *_log_filters(start, end, key_id, provider_id)
    )
    return _totals_from_row((await session.execute(statement)).one())


async def get_log_totals_by_bucket(
    session: AsyncSession,
    unit: str,
    *,
    start: datetime,
    end: datetime,
    key_id: UUID | None,
    provider_id: UUID | None,
    success: str,
    rejected: str,
) -> dict[datetime, TimeseriesTotals]:
    """As ``get_log_totals``, per UTC ``hour`` or ``day``. Buckets without requests are absent."""
    bucket = _bucket_start(session, unit).label("bucket")
    statement = (
        select(bucket, *_timeseries_columns(success, rejected))
        .where(*_log_filters(start, end, key_id, provider_id))
        .group_by(bucket)
    )
    rows = (await session.execute(statement)).all()
    return {row.bucket.replace(tzinfo=UTC): _totals_from_row(row) for row in rows}


async def list_period_counters(
    session: AsyncSession, period: UsagePeriod, period_start: date
) -> list[tuple[UsageCounter, UUID]]:
    """Every key's counter for one day or month, with the key's provider id."""
    result = await session.execute(
        select(UsageCounter, LocalKey.provider_id)
        .join(LocalKey, UsageCounter.local_key_id == LocalKey.id)
        .where(UsageCounter.period == period, UsageCounter.period_start == period_start)
    )
    return [(counter, provider_id) for counter, provider_id in result.all()]


async def count_logs_by_outcome(session: AsyncSession, start: datetime, end: datetime) -> dict[str, int]:
    result = await session.execute(
        select(RequestLog.outcome, func.count())
        .where(RequestLog.started_at >= start, RequestLog.started_at < end)
        .group_by(RequestLog.outcome)
    )
    return {outcome: int(count) for outcome, count in result.all()}


async def list_request_logs(
    session: AsyncSession,
    *,
    limit: int,
    before: tuple[datetime, UUID] | None = None,
    key_id: UUID | None = None,
    provider_id: UUID | None = None,
    outcome: str | None = None,
) -> list[RequestLogView]:
    """Up to ``limit`` logs, newest first, optionally only those older than ``before`` (time, id)."""
    statement = (
        select(RequestLog, LocalKey.name, Provider.name)
        .outerjoin(LocalKey, RequestLog.local_key_id == LocalKey.id)
        .outerjoin(Provider, RequestLog.provider_id == Provider.id)
    )
    if before is not None:
        before_at, before_id = before
        statement = statement.where(
            or_(
                RequestLog.started_at < before_at,
                and_(RequestLog.started_at == before_at, RequestLog.id < before_id),
            )
        )
    if key_id is not None:
        statement = statement.where(RequestLog.local_key_id == key_id)
    if provider_id is not None:
        statement = statement.where(RequestLog.provider_id == provider_id)
    if outcome is not None:
        statement = statement.where(RequestLog.outcome == outcome)
    statement = statement.order_by(RequestLog.started_at.desc(), RequestLog.id.desc()).limit(limit)
    return [
        RequestLogView(log=log, key_name=key_name, provider_name=provider_name)
        for log, key_name, provider_name in (await session.execute(statement)).all()
    ]


# --- retention ---


async def delete_request_logs_before(session: AsyncSession, cutoff: datetime) -> int:
    result = await session.execute(delete(RequestLog).where(RequestLog.started_at < cutoff))
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def delete_counters_before(session: AsyncSession, cutoff: date) -> int:
    result = await session.execute(delete(UsageCounter).where(UsageCounter.period_start < cutoff))
    return int(cast(CursorResult[Any], result).rowcount or 0)
