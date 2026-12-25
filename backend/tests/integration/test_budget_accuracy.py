"""Budgets stay accurate while the usage writer lags behind (ADR-032, T-906)."""

import asyncio
import logging
import uuid
from datetime import UTC
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from droutey.db import session_factory
from droutey.db.models import RequestLog, UsageCounter, UsagePeriod
from droutey.errors import DrouteyError, ErrorCode
from droutey.proxy.accounting import Outcome, PendingUsage, UsageRecord, UsageRecorder
from droutey.proxy.limits import check_budgets
from tests.conftest import FrozenClock
from tests.factories import make_key, make_price, make_provider
from tests.integration.test_budgets import _context
from tests.integration.test_proxy_non_stream import (  # noqa: F401 - fixtures reused
    ProxyEnv,
    _auth_headers,
    _setup,
    proxy_env,
    settings,
)


async def test_burst_cannot_exceed_daily_request_limit_while_writer_is_stalled(
    proxy_env: ProxyEnv,  # noqa: F811 - fixture imported from test_proxy_non_stream
) -> None:
    _, key, secret = await _setup(
        proxy_env.db_session, proxy_env.settings, key_overrides={"daily_request_limit": 5}
    )
    key_id = key.id
    recorder: UsageRecorder = proxy_env.app.state.usage_recorder
    gate = asyncio.Event()
    original = recorder._persist

    async def stalled(batch: list[UsageRecord]) -> None:
        await gate.wait()
        await original(batch)

    recorder._persist = stalled  # type: ignore[method-assign]
    responses = await asyncio.gather(
        *(
            proxy_env.client.post(
                "/v1/chat/completions", json={"model": "gpt-4o"}, headers=_auth_headers(secret)
            )
            for _ in range(20)
        )
    )
    statuses = sorted(response.status_code for response in responses)
    assert statuses.count(200) == 5
    assert statuses.count(403) == 15
    assert all(r.headers["x-droutey-error"] == "budget_exceeded" for r in responses if r.status_code == 403)
    assert proxy_env.upstream.call_count == 5

    gate.set()
    await recorder.drain(5.0)
    assert len(recorder.pending) == 0
    proxy_env.db_session.expire_all()
    today = proxy_env.frozen_clock.now.astimezone(UTC).date()
    counter = await proxy_env.db_session.scalar(
        select(UsageCounter.requests).where(
            UsageCounter.local_key_id == key_id,
            UsageCounter.period == UsagePeriod.DAY,
            UsageCounter.period_start == today,
        )
    )
    assert counter == 5
    logs = await proxy_env.db_session.scalar(select(func.count()).select_from(RequestLog))
    assert logs == 20


async def test_request_reserved_and_released_during_the_db_read_is_counted(
    db_session: AsyncSession, frozen_clock: FrozenClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    import droutey.db.queries.usage as usage_queries

    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider, daily_request_limit=1)
    await db_session.commit()
    pending = PendingUsage()
    original = usage_queries.get_budget_totals

    async def slow_load(*args: object, **kwargs: object) -> object:
        result = await original(*args, **kwargs)  # type: ignore[arg-type]
        # Another request is admitted and its record persisted after our counters snapshot.
        rid = uuid.uuid4()
        pending.reserve(rid, key.id, provider.id, frozen_clock.now)
        pending.release(rid)
        return result

    monkeypatch.setattr(usage_queries, "get_budget_totals", slow_load)
    with pytest.raises(DrouteyError) as exc_info:
        await check_budgets(db_session, _context(key, provider), frozen_clock.now, pending=pending)
    assert exc_info.value.code is ErrorCode.BUDGET_EXCEEDED


async def test_pending_cost_counts_toward_cost_limits(
    db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    provider = await make_provider(db_session)
    await make_price(db_session, provider, model_pattern="gpt-4o", input_per_mtok=Decimal("1000000"))
    key, _ = await make_key(db_session, provider, daily_cost_limit=Decimal("5"))
    await db_session.commit()
    ctx = _context(key, provider)
    pending = PendingUsage()
    await check_budgets(db_session, ctx, frozen_clock.now, pending=pending)  # nothing spent yet

    rid = uuid.uuid4()
    pending.reserve(rid, key.id, provider.id, frozen_clock.now)
    pending.attach(
        UsageRecord(
            id=rid,
            started_at=frozen_clock.now,
            outcome=Outcome.SUCCESS,
            local_key_id=key.id,
            provider_id=provider.id,
            model="gpt-4o",
            input_tokens=10,
            forwarded=True,
            billable=True,
        )
    )  # $10 at $1/token, not yet in usage_counters
    with pytest.raises(DrouteyError) as exc_info:
        await check_budgets(db_session, ctx, frozen_clock.now, pending=pending)
    assert exc_info.value.code is ErrorCode.BUDGET_EXCEEDED
    await check_budgets(db_session, ctx, frozen_clock.now)  # the DB alone does not know about it


async def test_provider_cost_limit_counts_other_keys_pending_usage(
    db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    provider = await make_provider(db_session, daily_cost_limit=Decimal("5"))
    await make_price(db_session, provider, model_pattern="gpt-4o", input_per_mtok=Decimal("1000000"))
    key_a, _ = await make_key(db_session, provider)
    key_b, _ = await make_key(db_session, provider)
    await db_session.commit()
    pending = PendingUsage()
    rid = uuid.uuid4()
    pending.reserve(rid, key_a.id, provider.id, frozen_clock.now)
    pending.attach(
        UsageRecord(
            id=rid,
            started_at=frozen_clock.now,
            outcome=Outcome.SUCCESS,
            local_key_id=key_a.id,
            provider_id=provider.id,
            model="gpt-4o",
            input_tokens=10,
            forwarded=True,
            billable=True,
        )
    )
    with pytest.raises(DrouteyError):
        await check_budgets(db_session, _context(key_b, provider), frozen_clock.now, pending=pending)


async def test_batch_write_aggregates_counters_and_falls_back_per_record(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    provider = await make_provider(db_session)
    await make_price(db_session, provider, model_pattern="gpt-4o")
    key_a, _ = await make_key(db_session, provider)
    key_b, _ = await make_key(db_session, provider)
    await db_session.commit()
    key_a_id, key_b_id, provider_id = key_a.id, key_b.id, provider.id
    recorder = UsageRecorder(session_factory(db_engine))

    def rec(key_id: uuid.UUID, **extra: object) -> UsageRecord:
        values: dict[str, object] = {
            "id": uuid.uuid4(),
            "started_at": frozen_clock.now,
            "outcome": Outcome.SUCCESS,
            "local_key_id": key_id,
            "provider_id": provider_id,
            "model": "gpt-4o",
            "input_tokens": 1000,
            "output_tokens": 500,
            "usage_complete": True,
            "forwarded": True,
            "billable": True,
        }
        values.update(extra)
        return UsageRecord(**values)  # type: ignore[arg-type]

    batch = (
        [rec(key_a_id) for _ in range(30)]
        + [rec(key_b_id) for _ in range(10)]
        + [rec(key_a_id, billable=False)]
    )
    await recorder._persist(batch)
    db_session.expire_all()
    rows = {
        (c.local_key_id, c.period): (c.requests, c.input_tokens, c.output_tokens)
        for c in (await db_session.scalars(select(UsageCounter))).all()
    }
    assert rows[(key_a_id, UsagePeriod.DAY)] == (30, 30_000, 15_000)
    assert rows[(key_a_id, UsagePeriod.MONTH)] == (30, 30_000, 15_000)
    assert rows[(key_b_id, UsagePeriod.DAY)] == (10, 10_000, 5_000)
    assert await db_session.scalar(select(func.count()).select_from(RequestLog)) == 41
    costs = (await db_session.scalars(select(RequestLog.estimated_cost))).all()
    assert all(cost is not None and cost > 0 for cost in costs)

    # A record that cannot be stored (unknown key) fails the batch; the others are still written one by one.
    good = rec(key_b_id)
    await recorder._persist([rec(uuid.uuid4()), good])
    assert (
        await db_session.scalar(select(func.count()).select_from(RequestLog).where(RequestLog.id == good.id))
        == 1
    )
    assert "usage batch write failed" in caplog.text
