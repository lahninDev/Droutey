"""Integration tests for the asynchronous usage recorder (T-303, ARCHITECTURE §8.3)."""

import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from droutey import clock
from droutey.db import session_factory
from droutey.db.models import LocalKey, Provider, RequestLog, UsageCounter, UsagePeriod
from droutey.proxy.accounting import Outcome, UsageRecord, UsageRecorder
from tests.conftest import FrozenClock
from tests.factories import make_key, make_price, make_provider


def _record(
    key: LocalKey | None = None,
    provider: Provider | None = None,
    **overrides: object,
) -> UsageRecord:
    values: dict[str, object] = {
        "id": uuid.uuid4(),
        "started_at": clock.utcnow(),
        "outcome": Outcome.SUCCESS,
        "local_key_id": key.id if key is not None else None,
        "provider_id": provider.id if provider is not None else None,
        "client_ip": "203.0.113.5",
        "endpoint": "openai.chat_completions",
        "model": "gpt-priced",
        "stream": False,
        "error_code": None,
        "http_status": 200,
        "upstream_status": 200,
        "duration_ms": 123,
        "ttfb_ms": 45,
        "input_tokens": None,
        "output_tokens": None,
        "cache_read_tokens": None,
        "cache_write_tokens": None,
        "usage_complete": False,
        "forwarded": True,
        "billable": True,
    }
    values.update(overrides)
    return UsageRecord(**values)  # type: ignore[arg-type]


@asynccontextmanager
async def _running_recorder(engine: AsyncEngine) -> AsyncIterator[UsageRecorder]:
    recorder = UsageRecorder(session_factory(engine))
    recorder.start()
    try:
        yield recorder
    finally:
        await recorder.drain(2.0)


async def _counters(session: AsyncSession) -> list[UsageCounter]:
    session.expire_all()
    return list((await session.scalars(select(UsageCounter))).all())


async def test_recorder_writes_log_counters_and_last_used(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    provider = await make_provider(db_session)
    key, secret = await make_key(db_session, provider)
    key_id = key.id
    provider_id = provider.id
    credential_ciphertext = provider.credential_ciphertext
    old_updated_at = frozen_clock.now - timedelta(days=2)
    key.updated_at = old_updated_at
    await make_price(
        db_session,
        provider,
        model_pattern="gpt-priced",
        input_per_mtok=Decimal("3"),
        output_per_mtok=Decimal("15"),
        cache_read_per_mtok=Decimal("0.3"),
        cache_write_per_mtok=Decimal("3.75"),
    )
    await db_session.commit()

    record = _record(
        key,
        provider,
        model="gpt-priced",
        input_tokens=1000,
        output_tokens=500,
        cache_read_tokens=200,
        cache_write_tokens=100,
        usage_complete=True,
        duration_ms=321,
        ttfb_ms=99,
        endpoint="openai.chat_completions",
        stream=True,
    )
    async with _running_recorder(db_engine) as recorder:
        recorder.submit(record)
        await recorder.drain(2.0)

    db_session.expire_all()
    log = await db_session.get(RequestLog, record.id)
    assert log is not None
    assert log.started_at == frozen_clock.now
    assert log.local_key_id == key_id
    assert log.provider_id == provider_id
    assert log.client_ip == "203.0.113.5"
    assert log.endpoint == "openai.chat_completions"
    assert log.model == "gpt-priced"
    assert log.stream is True
    assert log.outcome == "success"
    assert log.error_code is None
    assert log.http_status == 200
    assert log.upstream_status == 200
    assert log.duration_ms == 321
    assert log.ttfb_ms == 99
    assert log.input_tokens == 1000
    assert log.output_tokens == 500
    assert log.cache_read_tokens == 200
    assert log.cache_write_tokens == 100
    assert log.usage_complete is True
    assert log.estimated_cost == Decimal("0.010935")

    counters = {counter.period: counter for counter in await _counters(db_session)}
    assert set(counters) == {UsagePeriod.DAY, UsagePeriod.MONTH}
    day = counters[UsagePeriod.DAY]
    month = counters[UsagePeriod.MONTH]
    assert day.period_start == date(2026, 1, 15)
    assert month.period_start == date(2026, 1, 1)
    for counter in (day, month):
        assert counter.local_key_id == key_id
        assert counter.requests == 1
        assert counter.input_tokens == 1000
        assert counter.output_tokens == 500
        assert counter.cache_read_tokens == 200
        assert counter.cache_write_tokens == 100
        assert counter.estimated_cost == Decimal("0.010935")

    await db_session.refresh(key)
    assert key.last_used_at == frozen_clock.now
    assert key.updated_at == old_updated_at
    assert secret not in caplog.text
    assert credential_ciphertext not in caplog.text


async def test_rejected_record_writes_log_without_counters_or_last_used(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    key_id = key.id
    await make_price(
        db_session,
        provider,
        model_pattern="gpt-priced",
        input_per_mtok=Decimal("3"),
        output_per_mtok=Decimal("15"),
    )
    await db_session.commit()

    record = _record(
        key,
        provider,
        model="gpt-priced",
        outcome=Outcome.REJECTED,
        error_code="key_disabled",
        forwarded=False,
        billable=True,
        http_status=403,
        upstream_status=None,
        duration_ms=2,
        ttfb_ms=None,
    )
    async with _running_recorder(db_engine) as recorder:
        recorder.submit(record)
        await recorder.drain(2.0)

    db_session.expire_all()
    log = await db_session.get(RequestLog, record.id)
    assert log is not None
    assert log.outcome == "rejected"
    assert log.error_code == "key_disabled"
    assert log.http_status == 403
    assert log.upstream_status is None
    assert log.estimated_cost is None
    assert log.usage_complete is False
    assert await _counters(db_session) == []
    await db_session.refresh(key)
    assert key.id == key_id
    assert key.last_used_at is None


async def test_rejected_record_without_key_writes_log_only(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    record = _record(
        None,
        None,
        outcome=Outcome.REJECTED,
        error_code="missing_api_key",
        forwarded=False,
        billable=False,
        endpoint=None,
        model=None,
        client_ip="198.51.100.7",
        http_status=401,
        upstream_status=None,
        duration_ms=1,
        ttfb_ms=None,
    )
    async with _running_recorder(db_engine) as recorder:
        recorder.submit(record)
        await recorder.drain(2.0)

    db_session.expire_all()
    log = await db_session.get(RequestLog, record.id)
    assert log is not None
    assert log.local_key_id is None
    assert log.provider_id is None
    assert log.endpoint is None
    assert log.model is None
    assert log.outcome == "rejected"
    assert log.error_code == "missing_api_key"
    assert log.http_status == 401
    assert log.estimated_cost is None
    assert await _counters(db_session) == []


async def test_unknown_price_sets_null_cost_and_zero_cost_counters(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    await db_session.commit()

    record = _record(
        key,
        provider,
        model="unpriced-model",
        input_tokens=100,
        output_tokens=50,
        usage_complete=True,
    )
    async with _running_recorder(db_engine) as recorder:
        recorder.submit(record)
        await recorder.drain(2.0)

    db_session.expire_all()
    log = await db_session.get(RequestLog, record.id)
    assert log is not None
    assert log.estimated_cost is None
    assert log.input_tokens == 100

    counters = await _counters(db_session)
    assert len(counters) == 2
    for counter in counters:
        assert counter.requests == 1
        assert counter.input_tokens == 100
        assert counter.output_tokens == 50
        assert counter.estimated_cost == Decimal("0")

    await db_session.refresh(key)
    assert key.last_used_at == frozen_clock.now


async def test_forwarded_billable_records_accumulate_both_periods(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    await make_price(
        db_session,
        provider,
        model_pattern="accum-model",
        input_per_mtok=Decimal("1"),
        output_per_mtok=Decimal("2"),
    )
    await db_session.commit()

    first = _record(
        key,
        provider,
        model="accum-model",
        input_tokens=10,
        output_tokens=5,
        usage_complete=True,
    )
    second = _record(
        key,
        provider,
        model="accum-model",
        input_tokens=20,
        output_tokens=10,
        usage_complete=True,
    )
    async with _running_recorder(db_engine) as recorder:
        recorder.submit(first)
        recorder.submit(second)
        await recorder.drain(2.0)

    db_session.expire_all()
    first_log = await db_session.get(RequestLog, first.id)
    second_log = await db_session.get(RequestLog, second.id)
    assert first_log is not None and second_log is not None
    assert first_log.estimated_cost == Decimal("0.000020")
    assert second_log.estimated_cost == Decimal("0.000040")

    counters = await _counters(db_session)
    assert len(counters) == 2
    for counter in counters:
        assert counter.requests == 2
        assert counter.input_tokens == 30
        assert counter.output_tokens == 15
        assert counter.estimated_cost == Decimal("0.000060")


async def test_forwarded_non_billable_updates_last_used_but_no_counters(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    await db_session.commit()

    record = _record(
        key,
        provider,
        model=None,
        endpoint="openai.models",
        billable=False,
        forwarded=True,
    )
    async with _running_recorder(db_engine) as recorder:
        recorder.submit(record)
        await recorder.drain(2.0)

    db_session.expire_all()
    log = await db_session.get(RequestLog, record.id)
    assert log is not None
    assert log.endpoint == "openai.models"
    assert log.outcome == "success"
    assert log.estimated_cost is None
    assert await _counters(db_session) == []
    await db_session.refresh(key)
    assert key.last_used_at == frozen_clock.now


async def test_db_failure_is_logged_and_worker_keeps_running(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    provider = await make_provider(db_session)
    key, secret = await make_key(db_session, provider)
    credential_ciphertext = provider.credential_ciphertext
    await make_price(
        db_session,
        provider,
        model_pattern="gpt-priced",
        input_per_mtok=Decimal("1"),
        output_per_mtok=Decimal("2"),
    )
    await db_session.commit()

    bad = _record(
        key,
        provider,
        duration_ms=2**70,  # does not fit the column, so the write fails
        model="gpt-priced",
        input_tokens=5,
        output_tokens=5,
        usage_complete=True,
    )
    good = _record(
        key,
        provider,
        model="gpt-priced",
        input_tokens=10,
        output_tokens=5,
        usage_complete=True,
    )
    async with _running_recorder(db_engine) as recorder:
        recorder.submit(bad)
        recorder.submit(good)
        await recorder.drain(2.0)

    db_session.expire_all()
    assert await db_session.get(RequestLog, bad.id) is None
    good_log = await db_session.get(RequestLog, good.id)
    assert good_log is not None
    assert good_log.estimated_cost == Decimal("0.000020")

    failures = [r for r in caplog.records if "failed to write usage record" in r.getMessage()]
    assert len(failures) == 1
    assert getattr(failures[0], "request_id", None) == str(bad.id)
    assert secret not in caplog.text
    assert credential_ciphertext not in caplog.text
    await db_session.refresh(key)
    assert key.last_used_at == frozen_clock.now


async def test_queue_full_drops_record_and_increments_dropped(
    db_engine: AsyncEngine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    recorder = UsageRecorder(session_factory(db_engine), maxsize=1)
    first = _record(model="first")
    second = _record(model="second")

    recorder.submit(first)
    assert recorder.dropped == 0
    recorder.submit(second)

    assert recorder.dropped == 1
    assert "queue full" in caplog.text
    warnings = [r for r in caplog.records if "queue full" in r.getMessage()]
    assert len(warnings) == 1
    assert getattr(warnings[0], "request_id", None) == str(second.id)


async def test_drain_flushes_records_queued_before_start(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    await make_price(
        db_session,
        provider,
        model_pattern="bulk-model",
        input_per_mtok=Decimal("1"),
        output_per_mtok=Decimal("0"),
    )
    await db_session.commit()

    records = [
        _record(
            key,
            provider,
            model="bulk-model",
            input_tokens=1,
            output_tokens=0,
            usage_complete=True,
        )
        for _ in range(25)
    ]
    recorder = UsageRecorder(session_factory(db_engine))
    for record in records:
        recorder.submit(record)
    recorder.start()
    await recorder.drain(2.0)

    db_session.expire_all()
    count = await db_session.scalar(
        select(func.count()).select_from(RequestLog).where(RequestLog.id.in_([r.id for r in records]))
    )
    assert count == 25
    counters = await _counters(db_session)
    assert len(counters) == 2
    for counter in counters:
        assert counter.requests == 25
        assert counter.input_tokens == 25
    await db_session.refresh(key)
    assert key.last_used_at == frozen_clock.now


async def test_lifespan_wires_recorder_and_drains_on_shutdown(
    app: FastAPI,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    await db_session.commit()
    record = _record(key, provider, model="unpriced", billable=False)

    async with app.router.lifespan_context(app):
        recorder = app.state.usage_recorder
        assert isinstance(recorder, UsageRecorder)
        assert recorder.dropped == 0
        recorder.submit(record)

    db_session.expire_all()
    log = await db_session.get(RequestLog, record.id)
    assert log is not None
    assert log.estimated_cost is None
    await db_session.refresh(key)
    assert key.last_used_at == frozen_clock.now


@pytest.mark.parametrize("delete_provider", [False, True])
async def test_request_finishing_after_its_key_is_deleted_is_still_logged(
    db_engine: AsyncEngine,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
    caplog: pytest.LogCaptureFixture,
    delete_provider: bool,
) -> None:
    gone_provider = await make_provider(db_session)
    gone_key, _ = await make_key(db_session, gone_provider)
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    await make_price(db_session, provider, model_pattern="gpt-priced")
    await db_session.commit()
    orphan = _record(gone_key, gone_provider, input_tokens=10, output_tokens=5, usage_complete=True)
    normal = _record(key, provider, input_tokens=1_000_000, output_tokens=0, usage_complete=True)
    gone_provider_id, key_id = gone_provider.id, key.id

    await db_session.delete(gone_key)
    await db_session.flush()
    if delete_provider:
        await db_session.delete(gone_provider)
    await db_session.commit()

    recorder = UsageRecorder(session_factory(db_engine))
    recorder.submit(orphan)
    recorder.submit(normal)
    recorder.start()
    await recorder.drain(2.0)

    db_session.expire_all()
    log = await db_session.get(RequestLog, orphan.id)
    assert log is not None
    assert log.local_key_id is None
    assert log.provider_id == (None if delete_provider else gone_provider_id)
    assert (log.input_tokens, log.output_tokens, log.outcome) == (10, 5, "success")
    kept = await db_session.get(RequestLog, normal.id)
    assert kept is not None and kept.local_key_id == key_id
    counters = await _counters(db_session)
    assert {(c.local_key_id, c.requests, c.estimated_cost) for c in counters} == {(key_id, 1, Decimal("1"))}
    assert "failed to write usage record" not in caplog.text


async def test_integrity_error_without_a_deleted_reference_is_reported_once(
    db_engine: AsyncEngine, db_session: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    record = _record()
    async with _running_recorder(db_engine) as recorder:
        recorder.submit(record)
        recorder.submit(record)  # the same id again
        await recorder.drain(2.0)

    assert await db_session.scalar(select(func.count()).select_from(RequestLog)) == 1
    assert caplog.text.count("failed to write usage record") == 1
