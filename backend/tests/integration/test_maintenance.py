"""Integration tests for retention maintenance (T-303, ARCHITECTURE §8.4)."""

import asyncio
import logging
import uuid
from datetime import date, timedelta
from typing import cast

import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from droutey.config import Settings
from droutey.db import session_factory
from droutey.db.models import AdminSession, RequestLog, UsageCounter, UsagePeriod
from droutey.security.keys import hash_secret
from droutey.services import maintenance
from tests.conftest import FrozenClock, make_settings
from tests.factories import make_key, make_provider, make_request_log


def _admin_session(expires_at: object) -> AdminSession:
    return AdminSession(
        id=uuid.uuid4(),
        token_hash=hash_secret(str(uuid.uuid4())),
        expires_at=expires_at,  # type: ignore[arg-type]
    )


async def test_cleanup_retention_deletes_only_rows_past_retention_without_committing(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    now = frozen_clock.now
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)

    old_log = await make_request_log(db_session, started_at=now - timedelta(days=30, seconds=1))
    boundary_log = await make_request_log(db_session, started_at=now - timedelta(days=30))
    new_log = await make_request_log(db_session, started_at=now - timedelta(days=1))

    expired_session = _admin_session(now - timedelta(seconds=1))
    boundary_session = _admin_session(now)
    valid_session = _admin_session(now + timedelta(seconds=1))
    db_session.add_all([expired_session, boundary_session, valid_session])

    counter_cutoff = now.date() - timedelta(days=maintenance.USAGE_COUNTER_RETENTION_DAYS)
    old_day = UsageCounter(
        local_key_id=key.id,
        period=UsagePeriod.DAY,
        period_start=counter_cutoff - timedelta(days=1),
        requests=1,
    )
    old_month = UsageCounter(
        local_key_id=key.id,
        period=UsagePeriod.MONTH,
        period_start=counter_cutoff - timedelta(days=35),
        requests=1,
    )
    boundary_day = UsageCounter(
        local_key_id=key.id,
        period=UsagePeriod.DAY,
        period_start=counter_cutoff,
        requests=1,
    )
    new_day = UsageCounter(
        local_key_id=key.id,
        period=UsagePeriod.DAY,
        period_start=now.date(),
        requests=1,
    )
    new_month = UsageCounter(
        local_key_id=key.id,
        period=UsagePeriod.MONTH,
        period_start=date(now.year, now.month, 1),
        requests=1,
    )
    db_session.add_all([old_day, old_month, boundary_day, new_day, new_month])
    await db_session.commit()
    old_log_id = old_log.id
    boundary_log_id = boundary_log.id
    new_log_id = new_log.id
    valid_session_id = valid_session.id

    stats = await maintenance.cleanup_retention(
        db_session,
        now=now,
        log_retention_days=30,
    )

    assert stats.request_logs == 1
    assert stats.admin_sessions == 2
    assert stats.usage_counters == 2

    async with session_factory(db_engine)() as other_session:
        assert await other_session.get(RequestLog, old_log_id) is not None

    await db_session.commit()
    db_session.expire_all()
    remaining_logs = set((await db_session.scalars(select(RequestLog.id))).all())
    assert remaining_logs == {boundary_log_id, new_log_id}

    remaining_sessions = set((await db_session.scalars(select(AdminSession.id))).all())
    assert remaining_sessions == {valid_session_id}

    remaining_counters = {
        (row.period, row.period_start) for row in (await db_session.scalars(select(UsageCounter))).all()
    }
    assert remaining_counters == {
        (UsagePeriod.DAY, counter_cutoff),
        (UsagePeriod.DAY, now.date()),
        (UsagePeriod.MONTH, date(now.year, now.month, 1)),
    }


async def test_run_cleanup_cycle_uses_settings_and_commits(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    now = frozen_clock.now
    old_log = await make_request_log(db_session, started_at=now - timedelta(days=8))
    new_log = await make_request_log(db_session, started_at=now - timedelta(days=6))
    await db_session.commit()
    old_log_id = old_log.id
    new_log_id = new_log.id
    settings = make_settings(log_retention_days=7)

    stats = await maintenance.run_cleanup_cycle(
        session_factory(db_engine),
        settings,
        now=now,
    )

    assert stats.request_logs == 1
    db_session.expire_all()
    remaining = set((await db_session.scalars(select(RequestLog.id))).all())
    assert remaining == {new_log_id}
    assert old_log_id not in remaining


async def test_maintenance_loop_runs_at_startup_and_stops_when_cancelled(
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    started = asyncio.Event()

    async def fake_cleanup(
        factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        now: object = None,
    ) -> maintenance.CleanupStats:
        nonlocal calls
        calls += 1
        started.set()
        return maintenance.CleanupStats()

    monkeypatch.setattr(maintenance, "run_cleanup_cycle", fake_cleanup)
    task = asyncio.create_task(
        maintenance.maintenance_loop(
            cast(async_sessionmaker[AsyncSession], session_factory(db_engine)),
            make_settings(),
            interval_seconds=3600,
        )
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=0.1)
    finally:
        task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls == 1


async def test_maintenance_loop_logs_failure_and_continues(
    db_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR)
    calls = 0
    recovered = asyncio.Event()

    async def flaky_cleanup(
        factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        now: object = None,
    ) -> maintenance.CleanupStats:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("database temporarily unavailable")
        recovered.set()
        await asyncio.Event().wait()
        return maintenance.CleanupStats()

    monkeypatch.setattr(maintenance, "run_cleanup_cycle", flaky_cleanup)
    task = asyncio.create_task(
        maintenance.maintenance_loop(
            cast(async_sessionmaker[AsyncSession], session_factory(db_engine)),
            make_settings(),
            interval_seconds=0,
        )
    )
    try:
        await asyncio.wait_for(recovered.wait(), timeout=0.1)
    finally:
        task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls == 2
    assert "retention cleanup failed" in caplog.text


async def test_lifespan_runs_startup_cleanup_before_serving(
    app: FastAPI,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    old_log = await make_request_log(db_session, started_at=frozen_clock.now - timedelta(days=31))
    new_log = await make_request_log(db_session, started_at=frozen_clock.now - timedelta(days=1))
    await db_session.commit()
    old_log_id = old_log.id
    new_log_id = new_log.id

    async with app.router.lifespan_context(app):
        db_session.expire_all()
        assert await db_session.get(RequestLog, old_log_id) is None
        assert await db_session.get(RequestLog, new_log_id) is not None
