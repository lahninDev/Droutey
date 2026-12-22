"""Proxy rate/concurrency limiters and budget checks (ARCHITECTURE §4.2, §8.1-§8.2).

Limiters are process-local (ADR-002) and synchronous: check-and-record and acquire have no
``await`` points, so their check-and-update steps are atomic within the single asyncio event loop.
Budgets are soft and read committed ``usage_counters`` before the request is forwarded, plus the
in-memory ``PendingUsage`` overlay of admitted requests whose usage is not persisted yet (ADR-032),
so enforcement does not depend on how far the usage writer lags behind.
"""

import logging
import math
from collections import deque
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Final
from uuid import UUID

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.errors import DrouteyError, ErrorCode
from droutey.models import LocalKey, ModelPrice, UsageCounter, UsagePeriod
from droutey.providers.base import Usage
from droutey.proxy.accounting import PendingEntry, PendingUsage, UsageRecord
from droutey.proxy.authz import AuthContext
from droutey.services.prices import estimate_cost, resolve_price

logger = logging.getLogger(__name__)

RATE_WINDOW_SECONDS: Final = 60.0
_SERVICE_UNAVAILABLE_MESSAGE: Final = "Service temporarily unavailable."


class RateLimiter:
    """Sliding 60-second window of accepted requests per key (ARCHITECTURE §8.1)."""

    def __init__(self) -> None:
        self._hits: dict[UUID, deque[float]] = {}

    def check_and_record(self, key_id: UUID, limit: int | None, now: float) -> int | None:
        """Check the window and record accepted requests; return Retry-After seconds on reject."""
        if limit is None:
            return None
        hits = self._hits.setdefault(key_id, deque())
        cutoff = now - RATE_WINDOW_SECONDS
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if len(hits) >= limit:
            if not hits:
                return max(1, math.ceil(RATE_WINDOW_SECONDS))
            return max(1, math.ceil(RATE_WINDOW_SECONDS - (now - hits[0])))
        hits.append(now)
        return None


class ConcurrencyLimiter:
    """Non-queuing per-key active request counter (ARCHITECTURE §8.1)."""

    def __init__(self) -> None:
        self._active: dict[UUID, int] = {}

    def try_acquire(self, key_id: UUID, limit: int | None) -> bool:
        """Atomically check and increment; return ``False`` when the limit is full."""
        if limit is None:
            return True
        active = self._active.get(key_id, 0)
        if active >= limit:
            return False
        self._active[key_id] = active + 1
        return True

    def release(self, key_id: UUID) -> None:
        """Decrement the active count without ever going below zero."""
        active = self._active.get(key_id, 0)
        if active <= 1:
            self._active.pop(key_id, None)
        else:
            self._active[key_id] = active - 1


def _has_cost_limit(ctx: AuthContext) -> bool:
    return (
        ctx.limits.daily_cost_limit is not None
        or ctx.limits.monthly_cost_limit is not None
        or ctx.provider_limits.daily_cost_limit is not None
        or ctx.provider_limits.monthly_cost_limit is not None
    )


def _utc_period_bounds(now: datetime) -> tuple[date, date]:
    current = now.astimezone(UTC)
    day = current.date()
    return day, date(day.year, day.month, 1)


async def _load_usage(
    session: AsyncSession,
    key_id: UUID,
    provider_id: UUID,
    day: date,
    month: date,
) -> tuple[int, Decimal, Decimal, Decimal, Decimal]:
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


def _pending_cost(record: UsageRecord | None, price: ModelPrice | None) -> Decimal:
    """Estimated cost of a finished-but-unpersisted request; 0 while in flight or without a price."""
    if record is None or price is None:
        return Decimal(0)
    usage = Usage(
        input_tokens=record.input_tokens,
        output_tokens=record.output_tokens,
        cache_read_tokens=record.cache_read_tokens,
        cache_write_tokens=record.cache_write_tokens,
        complete=record.usage_complete,
    )
    return estimate_cost(price, usage).amount


async def check_budgets(
    session: AsyncSession,
    ctx: AuthContext,
    now: datetime | ModelPrice | None,
    *,
    pending: PendingUsage | None = None,
) -> None:
    """Enforce request and cost budgets for billable endpoints (ARCHITECTURE §4.2 step 5, §8.2).

    ``now`` is the current UTC datetime per T-302; for callers following ARCHITECTURE §8.2 the
    third argument may instead be a pre-resolved ``ModelPrice`` (or ``None`` when unresolved), in
    which case ``clock.utcnow()`` supplies the period.
    """
    if not ctx.endpoint.billable:
        return
    cost_limit_applies = _has_cost_limit(ctx)
    request_limit = ctx.limits.daily_request_limit
    if not cost_limit_applies and request_limit is None:
        return

    if isinstance(now, datetime):
        current = now
        price: ModelPrice | None = None
        resolve_here = True
    else:
        current = clock.utcnow()
        price = now
        resolve_here = False

    if cost_limit_applies and resolve_here:
        try:
            price = (
                await resolve_price(session, ctx.provider_id, ctx.model) if ctx.model is not None else None
            )
        except Exception as exc:
            logger.warning(
                "budget price lookup failed",
                extra={"error_type": type(exc).__name__},
            )
            raise DrouteyError(ErrorCode.SERVICE_UNAVAILABLE, _SERVICE_UNAVAILABLE_MESSAGE) from None
    if cost_limit_applies and price is None:
        raise DrouteyError(ErrorCode.PRICE_UNKNOWN, "No price is configured for this model.")

    day, month = _utc_period_bounds(current)
    key_has_limits = request_limit is not None or (
        ctx.limits.daily_cost_limit is not None or ctx.limits.monthly_cost_limit is not None
    )
    provider_has_limits = (
        ctx.provider_limits.daily_cost_limit is not None or ctx.provider_limits.monthly_cost_limit is not None
    )

    start_seq = pending.release_seq if pending is not None else 0

    def _overlay() -> dict[UUID, PendingEntry]:
        """Pending entries plus those released since this check started (they may not be in the
        counters read below yet). Synchronous: no await between this and the comparison."""
        if pending is None:
            return {}
        key_filter = ctx.key_id if key_has_limits else None
        provider_filter = ctx.provider_id if provider_has_limits else None
        return {
            **pending.released_since(start_seq, key_id=key_filter, provider_id=provider_filter),
            **pending.snapshot(key_id=key_filter, provider_id=provider_filter),
        }

    try:
        (
            key_day_requests,
            key_day_cost,
            key_month_cost,
            provider_day_cost,
            provider_month_cost,
        ) = await _load_usage(session, ctx.key_id, ctx.provider_id, day, month)
    except Exception as exc:
        logger.warning(
            "budget counters lookup failed",
            extra={"error_type": type(exc).__name__},
        )
        raise DrouteyError(ErrorCode.SERVICE_UNAVAILABLE, _SERVICE_UNAVAILABLE_MESSAGE) from None

    prices: dict[tuple[UUID, str], ModelPrice | None] = {}
    if price is not None and ctx.model is not None:
        prices[(ctx.provider_id, ctx.model)] = price
    entries = _overlay()
    if cost_limit_applies:
        # Resolve a price for every pending model; entries can appear while we await, so repeat a
        # few times. The final overlay is taken after the last await.
        try:
            for _ in range(3):
                missing = {
                    (entry.provider_id, entry.record.model)
                    for entry in entries.values()
                    if entry.record is not None
                    and entry.record.model is not None
                    and (entry.provider_id, entry.record.model) not in prices
                }
                if not missing:
                    break
                for provider_id, model in missing:
                    prices[(provider_id, model)] = await resolve_price(session, provider_id, model)
                entries = _overlay()
        except Exception as exc:
            logger.warning("budget price lookup failed", extra={"error_type": type(exc).__name__})
            raise DrouteyError(ErrorCode.SERVICE_UNAVAILABLE, _SERVICE_UNAVAILABLE_MESSAGE) from None

    # From here to the caller's reservation there is no await, so concurrent checks see each other.
    entries = _overlay()
    for entry in entries.values():
        same_key = entry.key_id == ctx.key_id
        in_day = entry.day == day
        in_month = (entry.day.year, entry.day.month) == (month.year, month.month)
        if same_key and in_day:
            key_day_requests += 1
        cost = _pending_cost(
            entry.record, prices.get((entry.provider_id, entry.record.model or "")) if entry.record else None
        )
        if cost == 0:
            continue
        if same_key and in_day:
            key_day_cost += cost
        if same_key and in_month:
            key_month_cost += cost
        if entry.provider_id == ctx.provider_id and in_day:
            provider_day_cost += cost
        if entry.provider_id == ctx.provider_id and in_month:
            provider_month_cost += cost

    if request_limit is not None and key_day_requests >= request_limit:
        raise DrouteyError(ErrorCode.BUDGET_EXCEEDED, "Daily request limit reached.")
    key_daily_limit = ctx.limits.daily_cost_limit
    if key_daily_limit is not None and key_day_cost >= key_daily_limit:
        raise DrouteyError(ErrorCode.BUDGET_EXCEEDED, "Daily cost limit reached.")
    key_monthly_limit = ctx.limits.monthly_cost_limit
    if key_monthly_limit is not None and key_month_cost >= key_monthly_limit:
        raise DrouteyError(ErrorCode.BUDGET_EXCEEDED, "Monthly cost limit reached.")
    provider_daily_limit = ctx.provider_limits.daily_cost_limit
    if provider_daily_limit is not None and provider_day_cost >= provider_daily_limit:
        raise DrouteyError(ErrorCode.BUDGET_EXCEEDED, "Provider daily cost limit reached.")
    provider_monthly_limit = ctx.provider_limits.monthly_cost_limit
    if provider_monthly_limit is not None and provider_month_cost >= provider_monthly_limit:
        raise DrouteyError(ErrorCode.BUDGET_EXCEEDED, "Provider monthly cost limit reached.")
