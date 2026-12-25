"""Revocation is terminal even when another admin request changes the key at the same moment (ADR-017)."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from droutey.db import session_factory
from droutey.db.models import AuditEvent, KeyStatus, LocalKey
from droutey.errors import DrouteyError, ErrorCode
from droutey.services import keys as keys_service
from tests.factories import make_key, make_provider


@pytest.mark.parametrize("changes", [{"status": "active"}, {"rpm_limit": 5}, {"name": "renamed"}])
async def test_update_that_read_the_key_before_a_revoke_is_refused(
    db_engine: AsyncEngine, db_session: AsyncSession, changes: dict[str, object]
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider, status=KeyStatus.DISABLED)
    await db_session.commit()
    key_id, name = key.id, key.name

    factory = session_factory(db_engine)
    async with factory() as updating, factory() as revoking:
        loaded = await keys_service.get_key(updating, key_id)
        assert loaded.key.status is KeyStatus.DISABLED
        await keys_service.revoke_key(revoking, key_id)
        await revoking.commit()

        with pytest.raises(DrouteyError) as error:
            await keys_service.update_key(updating, key_id, changes)
        assert error.value.code is ErrorCode.CONFLICT
        await updating.commit()

    db_session.expire_all()
    stored = await db_session.get(LocalKey, key_id)
    assert stored is not None
    assert (stored.status, stored.rpm_limit, stored.name) == (KeyStatus.REVOKED, None, name)
    assert stored.revoked_at is not None


async def test_two_revokes_keep_the_first_time_and_one_audit_event(
    db_engine: AsyncEngine, db_session: AsyncSession
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    await db_session.commit()
    key_id = key.id

    factory = session_factory(db_engine)
    async with factory() as late, factory() as first:
        stale = await keys_service.get_key(late, key_id)
        assert stale.key.status is KeyStatus.ACTIVE
        view, effects = await keys_service.revoke_key(first, key_id)
        await first.commit()
        first_revoked_at = view.key.revoked_at
        assert effects.abort_keys == [(key_id, ErrorCode.KEY_REVOKED)]

        late_view, late_effects = await keys_service.revoke_key(late, key_id)
        await late.commit()
        assert late_view.key.status is KeyStatus.REVOKED
        assert late_view.key.revoked_at == first_revoked_at
        assert late_effects.abort_keys == []

    events = await db_session.scalar(
        select(func.count()).select_from(AuditEvent).where(AuditEvent.action == "key.revoked")
    )
    assert events == 1


@pytest.mark.parametrize("action", ["update", "revoke"])
async def test_key_deleted_in_between_is_not_found(
    db_engine: AsyncEngine, db_session: AsyncSession, action: str
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    await db_session.commit()
    key_id = key.id

    factory = session_factory(db_engine)
    async with factory() as late, factory() as deleting:
        view = await keys_service.get_key(late, key_id)
        await keys_service.revoke_key(deleting, key_id)
        await keys_service.delete_revoked_key(deleting, key_id)
        await deleting.commit()

        # The service checks the key again, so hand it the row it had already read.
        with pytest.MonkeyPatch.context() as patch, pytest.raises(DrouteyError) as error:
            real_get_key = keys_service.get_key
            reads = 0

            async def first_read_is_stale(session: AsyncSession, requested: object) -> object:
                nonlocal reads
                reads += 1
                return view if reads == 1 else await real_get_key(session, key_id)

            patch.setattr(keys_service, "get_key", first_read_is_stale)
            if action == "update":
                await keys_service.update_key(late, key_id, {"rpm_limit": 5})
            else:
                await keys_service.revoke_key(late, key_id)
        assert error.value.code is ErrorCode.NOT_FOUND
