"""PendingUsage overlay bookkeeping (ADR-032)."""

import uuid
from datetime import UTC, datetime

from droutey.proxy.accounting import Outcome, PendingUsage, UsageRecord

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _record(request_id: uuid.UUID, *, forwarded: bool = True, billable: bool = True) -> UsageRecord:
    return UsageRecord(
        id=request_id, started_at=NOW, outcome=Outcome.SUCCESS, forwarded=forwarded, billable=billable
    )


def test_reserve_attach_release_lifecycle() -> None:
    pending = PendingUsage()
    key, provider, rid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    pending.reserve(rid, key, provider, NOW)
    pending.reserve(rid, key, provider, NOW)  # idempotent
    assert len(pending) == 1
    assert set(pending.snapshot(key_id=key)) == {rid}
    assert set(pending.snapshot(provider_id=provider)) == {rid}
    pending.attach(_record(rid))
    assert pending.snapshot(key_id=key)[rid].record is not None
    pending.release(rid)
    assert len(pending) == 0
    assert pending.snapshot(key_id=key, provider_id=provider) == {}
    pending.release(rid)  # releasing twice is harmless


def test_records_that_never_count_are_released_on_attach() -> None:
    pending = PendingUsage()
    key, provider = uuid.uuid4(), uuid.uuid4()
    rejected, unbillable = uuid.uuid4(), uuid.uuid4()
    pending.reserve(rejected, key, provider, NOW)
    pending.reserve(unbillable, key, provider, NOW)
    pending.attach(_record(rejected, forwarded=False))
    pending.attach(_record(unbillable, billable=False))
    assert len(pending) == 0


def test_snapshot_keeps_entries_released_afterwards() -> None:
    pending = PendingUsage()
    key, provider, rid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    pending.reserve(rid, key, provider, NOW)
    snapshot = pending.snapshot(key_id=key)
    pending.release(rid)
    assert snapshot[rid].key_id == key  # a budget check that read the DB meanwhile still counts it
    assert snapshot[rid].day == NOW.date()


def test_released_since_covers_entries_released_during_a_check() -> None:
    pending = PendingUsage()
    key, other_key, provider = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    start = pending.release_seq
    quick, unrelated = uuid.uuid4(), uuid.uuid4()
    # Reserved and released entirely while a check awaited the database.
    pending.reserve(quick, key, provider, NOW)
    pending.reserve(unrelated, other_key, uuid.uuid4(), NOW)
    pending.release(quick)
    pending.release(unrelated)
    assert set(pending.released_since(start, key_id=key)) == {quick}
    assert set(pending.released_since(start, provider_id=provider)) == {quick}
    assert pending.released_since(pending.release_seq, key_id=key) == {}


def test_snapshot_scopes_by_key_and_provider() -> None:
    pending = PendingUsage()
    key_a, key_b, provider = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    a, b = uuid.uuid4(), uuid.uuid4()
    pending.reserve(a, key_a, provider, NOW)
    pending.reserve(b, key_b, provider, NOW)
    assert set(pending.snapshot(key_id=key_a)) == {a}
    assert set(pending.snapshot(provider_id=provider)) == {a, b}
    assert pending.snapshot() == {}
