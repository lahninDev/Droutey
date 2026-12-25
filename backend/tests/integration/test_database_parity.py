"""Behaviour that must be identical on PostgreSQL and SQLite: exact money, UTC times, usage buckets (ADR-034).

Run the suite once per database; the hard-coded expectations are what make the two runs comparable.
"""

import uuid
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from functools import reduce
from operator import add

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from droutey.db import session_factory
from droutey.db.models import LocalKey, RequestLog, UsageCounter, UsagePeriod
from droutey.db.queries.usage import get_budget_totals
from droutey.errors import DrouteyError, ErrorCode
from droutey.proxy.accounting import Outcome, UsageRecord, _write_batch, _write_record
from droutey.proxy.limits import check_budgets
from droutey.services.usage import UsageRange, get_usage_timeseries
from tests.conftest import FrozenClock
from tests.factories import make_key, make_price, make_provider, make_request_log
from tests.integration.test_budgets import _context

LARGEST = Decimal("999999999999.999999")  # 18 digits; a float keeps about 16


def _record(key: LocalKey, started_at: datetime, input_tokens: int) -> UsageRecord:
    return UsageRecord(
        id=uuid.uuid4(),
        started_at=started_at,
        outcome=Outcome.SUCCESS,
        local_key_id=key.id,
        provider_id=key.provider_id,
        model="gpt-4o",
        input_tokens=input_tokens,
        output_tokens=0,
        usage_complete=True,
        forwarded=True,
        billable=True,
    )


async def test_repeated_cost_additions_stay_exact(
    db_engine: AsyncEngine, db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    assert reduce(add, [0.1] * 10) != 1.0  # what a float column would do
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    await make_price(db_session, provider, model_pattern="gpt-4o", input_per_mtok=Decimal("0.1"))
    await db_session.commit()

    factory = session_factory(db_engine)
    records = [_record(key, frozen_clock.now, 1_000_000) for _ in range(10)]
    for record in records[:5]:
        await _write_record(factory, record)
    await _write_batch(factory, records[5:8])
    await _write_batch(factory, records[8:])

    counters = (await db_session.scalars(select(UsageCounter))).all()
    assert [(counter.requests, counter.estimated_cost) for counter in counters] == [(10, Decimal("1"))] * 2
    assert await db_session.scalar(select(func.sum(RequestLog.estimated_cost))) == Decimal("1")


async def test_largest_money_value_survives_storage_and_sum(db_session: AsyncSession) -> None:
    provider = await make_provider(db_session, daily_cost_limit=LARGEST)
    await make_request_log(db_session, estimated_cost=LARGEST - 1)
    await make_request_log(db_session, estimated_cost=Decimal("0.000001"))
    await db_session.commit()
    db_session.expire_all()

    await db_session.refresh(provider)
    assert provider.daily_cost_limit == LARGEST
    total = await db_session.scalar(select(func.sum(RequestLog.estimated_cost)))
    assert total == Decimal("999999999999.000000")


@pytest.mark.parametrize(("limit", "blocked"), [("0.300000", True), ("0.300001", False), ("0.299999", True)])
async def test_budget_blocks_exactly_at_the_limit(
    db_session: AsyncSession, frozen_clock: FrozenClock, limit: str, blocked: bool
) -> None:
    assert 0.1 + 0.2 != 0.3
    provider = await make_provider(db_session, daily_cost_limit=Decimal(limit))
    first, _ = await make_key(db_session, provider)
    second, _ = await make_key(db_session, provider)
    await make_price(db_session, provider, model_pattern="gpt-4o")
    for key, cost in ((first, "0.1"), (second, "0.2")):
        db_session.add(
            UsageCounter(
                local_key_id=key.id,
                period=UsagePeriod.DAY,
                period_start=frozen_clock.now.date(),
                estimated_cost=Decimal(cost),
            )
        )
    await db_session.commit()

    if blocked:
        with pytest.raises(DrouteyError) as exc_info:
            await check_budgets(db_session, _context(first, provider), frozen_clock.now)
        assert exc_info.value.code is ErrorCode.BUDGET_EXCEEDED
    else:
        await check_budgets(db_session, _context(first, provider), frozen_clock.now)


async def test_budget_query_returns_dollars_not_storage_units(
    db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    """A missed type conversion in this query would scale every limit by a million on SQLite."""
    provider = await make_provider(db_session)
    first, _ = await make_key(db_session, provider)
    second, _ = await make_key(db_session, provider)
    day = frozen_clock.now.date()
    month = day.replace(day=1)
    for key, day_cost, month_cost in ((first, "0.1", "1.1"), (second, "0.2", "2.2")):
        for period, start, cost in ((UsagePeriod.DAY, day, day_cost), (UsagePeriod.MONTH, month, month_cost)):
            db_session.add(
                UsageCounter(
                    local_key_id=key.id,
                    period=period,
                    period_start=start,
                    requests=3,
                    estimated_cost=Decimal(cost),
                )
            )
    await db_session.commit()

    assert await get_budget_totals(db_session, first.id, provider.id, day, month) == (
        3,
        Decimal("0.1"),
        Decimal("1.1"),
        Decimal("0.3"),
        Decimal("3.3"),
    )
    empty = await get_budget_totals(db_session, uuid.uuid4(), uuid.uuid4(), day, month)
    assert empty == (0, Decimal(0), Decimal(0), Decimal(0), Decimal(0))


async def test_datetimes_come_back_aware_and_compare_across_offsets(db_session: AsyncSession) -> None:
    started = datetime(2026, 1, 15, 1, 30, 0, 123456, tzinfo=timezone(timedelta(hours=2)))
    log_id = (await make_request_log(db_session, started_at=started)).id
    await db_session.commit()
    db_session.expire_all()

    stored = (await db_session.execute(select(RequestLog.started_at))).scalar_one()
    assert stored == started
    assert stored.utcoffset() == timedelta(0)
    # The same instant written with another offset must match, and one microsecond later must not.
    for bound, expected in ((started, log_id), (started + timedelta(microseconds=1), None)):
        found = await db_session.scalar(select(RequestLog.id).where(RequestLog.started_at >= bound))
        assert found == expected


async def test_timeseries_buckets_at_microsecond_edges(db_session: AsyncSession) -> None:
    now = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    rows = {
        datetime(2026, 1, 14, 23, 59, 59, 999999, tzinfo=UTC): "0.1",
        datetime(2026, 1, 15, 0, 0, tzinfo=UTC): "0.2",
        datetime(2026, 1, 15, 0, 59, 59, 999999, tzinfo=UTC): "0.000001",
        # 03:30+05:30 is 22:00 UTC the previous day
        datetime(2026, 1, 15, 3, 30, tzinfo=timezone(timedelta(hours=5, minutes=30))): "0.7",
    }
    for started_at, cost in rows.items():
        await make_request_log(db_session, started_at=started_at, estimated_cost=Decimal(cost))
    await db_session.commit()

    async def buckets(range_: UsageRange) -> dict[str, tuple[int, str]]:
        data = await get_usage_timeseries(
            db_session, range_, key_id=None, provider_id=None, now=now, retention_days=30
        )
        return {
            point.start.isoformat(): (point.totals.requests, f"{point.totals.estimated_cost:.6f}")
            for point in data.points
            if point.totals.requests
        }

    assert await buckets(UsageRange.DAY) == {
        "2026-01-14T22:00:00+00:00": (1, "0.700000"),
        "2026-01-14T23:00:00+00:00": (1, "0.100000"),
        "2026-01-15T00:00:00+00:00": (2, "0.200001"),
    }
    assert await buckets(UsageRange.WEEK) == {
        "2026-01-14T00:00:00+00:00": (2, "0.800000"),
        "2026-01-15T00:00:00+00:00": (2, "0.200001"),
    }


@pytest.mark.parametrize(
    "hex_id",
    [
        "12345678901234567890123456789012",  # all digits
        "00000000000000000000000000000001",
        "123456789012345678901234567890e1",  # reads as a float in scientific notation
    ],
)
async def test_ids_that_look_like_numbers_survive(db_session: AsyncSession, hex_id: str) -> None:
    provider = await make_provider(db_session, id=uuid.UUID(hex_id))
    key, _ = await make_key(db_session, provider)
    await make_request_log(db_session, id=uuid.UUID(hex_id), local_key_id=key.id, provider_id=provider.id)
    await db_session.commit()
    db_session.expire_all()
    row = (await db_session.execute(select(RequestLog.id, RequestLog.provider_id))).one()
    assert row == (uuid.UUID(hex_id), uuid.UUID(hex_id))
