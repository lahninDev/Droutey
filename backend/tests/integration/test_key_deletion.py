"""Deleting revoked keys (ADR-030): single delete, purge, automatic discard after retention."""

from datetime import date, timedelta

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from droutey.db.models import AuditEvent, KeyStatus, LocalKey, Provider, RequestLog, UsageCounter, UsagePeriod
from droutey.services import maintenance
from tests.conftest import FrozenClock
from tests.factories import make_key, make_provider, make_request_log


async def _count(session: AsyncSession, model: type, *where: object) -> int:
    return int((await session.execute(select(func.count()).select_from(model).where(*where))).scalar_one())


async def _revoked_key(
    session: AsyncSession, provider: Provider, frozen_clock: FrozenClock, days_ago: float = 0
) -> tuple[LocalKey, str]:
    return await make_key(
        session,
        provider,
        status=KeyStatus.REVOKED,
        revoked_at=frozen_clock.now - timedelta(days=days_ago),
    )


async def test_delete_revoked_key_keeps_request_history(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    provider = await make_provider(db_session)
    key, secret = await _revoked_key(db_session, provider, frozen_clock)
    log = await make_request_log(db_session, local_key_id=key.id, provider_id=provider.id)
    db_session.add(
        UsageCounter(local_key_id=key.id, period=UsagePeriod.DAY, period_start=date(2026, 1, 15), requests=3)
    )
    await db_session.commit()
    key_id, log_id = key.id, log.id

    response = await admin_client.delete(f"/api/v1/keys/{key_id}")
    assert response.status_code == 204

    db_session.expire_all()
    assert await db_session.get(LocalKey, key_id) is None
    kept = await db_session.get(RequestLog, log_id)
    assert kept is not None and kept.local_key_id is None  # history kept, key detached
    assert await _count(db_session, UsageCounter, UsageCounter.local_key_id == key_id) == 0
    assert (
        await _count(
            db_session, AuditEvent, AuditEvent.action == "key.deleted", AuditEvent.target_id == key_id
        )
        == 1
    )

    # The deleted key can never authenticate again.
    proxied = await admin_client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {secret}"},
        json={"model": "m", "messages": []},
    )
    assert proxied.status_code == 401
    assert proxied.headers["x-droutey-error"] == "invalid_api_key"
    assert secret not in proxied.text


async def test_only_revoked_keys_can_be_deleted(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    provider = await make_provider(db_session)
    active, _ = await make_key(db_session, provider)
    disabled, _ = await make_key(db_session, provider, status=KeyStatus.DISABLED)
    await db_session.commit()

    for key in (active, disabled):
        response = await admin_client.delete(f"/api/v1/keys/{key.id}")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "conflict"
    assert (await admin_client.delete("/api/v1/keys/00000000-0000-0000-0000-000000000000")).status_code == 404


async def test_purge_revoked_keys_deletes_all_revoked_only(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    provider = await make_provider(db_session)
    await _revoked_key(db_session, provider, frozen_clock)
    await _revoked_key(db_session, provider, frozen_clock, days_ago=40)
    active, _ = await make_key(db_session, provider)
    await db_session.commit()

    response = await admin_client.post("/api/v1/keys/purge-revoked")
    assert response.status_code == 200
    assert response.json() == {"deleted": 2}
    assert await _count(db_session, LocalKey) == 1
    assert await db_session.get(LocalKey, active.id) is not None
    assert await _count(db_session, AuditEvent, AuditEvent.action == "key.purged") == 1

    # Nothing left to purge: no-op, no extra audit row.
    assert (await admin_client.post("/api/v1/keys/purge-revoked")).json() == {"deleted": 0}
    assert await _count(db_session, AuditEvent, AuditEvent.action == "key.purged") == 1


async def test_provider_can_be_deleted_once_its_revoked_keys_are_gone(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    provider = await make_provider(db_session)
    await _revoked_key(db_session, provider, frozen_clock)
    await db_session.commit()
    assert (await admin_client.delete(f"/api/v1/providers/{provider.id}")).status_code == 409
    await admin_client.post("/api/v1/keys/purge-revoked")
    assert (await admin_client.delete(f"/api/v1/providers/{provider.id}")).status_code == 204


async def test_maintenance_discards_keys_revoked_longer_than_retention(
    db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    provider = await make_provider(db_session)
    old, _ = await _revoked_key(db_session, provider, frozen_clock, days_ago=31)
    recent, _ = await _revoked_key(db_session, provider, frozen_clock, days_ago=29)
    active, _ = await make_key(db_session, provider)
    await db_session.commit()
    old_id, recent_id, active_id = old.id, recent.id, active.id

    kept = await maintenance.cleanup_retention(
        db_session, now=frozen_clock.now, log_retention_days=30, revoked_key_retention_days=0
    )
    assert kept.revoked_keys == 0  # 0 = keep revoked keys forever

    stats = await maintenance.cleanup_retention(
        db_session, now=frozen_clock.now, log_retention_days=30, revoked_key_retention_days=30
    )
    await db_session.commit()
    assert stats.revoked_keys == 1
    db_session.expire_all()
    assert await db_session.get(LocalKey, old_id) is None
    assert await db_session.get(LocalKey, recent_id) is not None
    assert await db_session.get(LocalKey, active_id) is not None
    event = (
        await db_session.execute(select(AuditEvent).where(AuditEvent.action == "key.purged"))
    ).scalar_one()
    assert event.actor == "system"
