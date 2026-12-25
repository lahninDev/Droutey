"""Queries on ``local_keys``. The proxy's key lookup is in ``auth.py``."""

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from sqlalchemy import delete, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from droutey.db.models import KeyStatus, LocalKey, Provider


@dataclass(frozen=True, slots=True)
class KeyView:
    """A local key together with its provider's display name."""

    key: LocalKey
    provider_name: str


async def get_key(session: AsyncSession, key_id: uuid.UUID) -> KeyView | None:
    result = await session.execute(
        select(LocalKey, Provider.name)
        .join(Provider, LocalKey.provider_id == Provider.id)
        .where(LocalKey.id == key_id)
    )
    row = result.first()
    if row is None:
        return None
    return KeyView(key=row[0], provider_name=row[1])


async def list_keys(
    session: AsyncSession,
    *,
    provider_id: uuid.UUID | None = None,
    status: KeyStatus | None = None,
    include_revoked: bool = False,
) -> list[KeyView]:
    """Keys ordered by name, optionally filtered by provider and status."""
    statement = select(LocalKey, Provider.name).join(Provider, LocalKey.provider_id == Provider.id)
    if provider_id is not None:
        statement = statement.where(LocalKey.provider_id == provider_id)
    if status is not None:
        statement = statement.where(LocalKey.status == status)
    if not include_revoked:
        statement = statement.where(LocalKey.status != KeyStatus.REVOKED)
    statement = statement.order_by(LocalKey.name, LocalKey.created_at, LocalKey.id)
    result = await session.execute(statement)
    return [KeyView(key=row[0], provider_name=row[1]) for row in result.all()]


async def list_unrevoked_keys(session: AsyncSession) -> list[LocalKey]:
    """Active and disabled keys, ordered by name."""
    statement = select(LocalKey).where(LocalKey.status != KeyStatus.REVOKED)
    return list((await session.scalars(statement.order_by(LocalKey.name, LocalKey.id))).all())


async def key_name_in_use(session: AsyncSession, name: str, *, exclude_id: uuid.UUID | None = None) -> bool:
    """Whether a key that is not revoked has this name."""
    statement = select(LocalKey.id).where(LocalKey.name == name, LocalKey.status != KeyStatus.REVOKED)
    if exclude_id is not None:
        statement = statement.where(LocalKey.id != exclude_id)
    return (await session.execute(statement)).first() is not None


async def get_key_names(session: AsyncSession, key_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
    rows = (await session.execute(select(LocalKey.id, LocalKey.name).where(LocalKey.id.in_(key_ids)))).all()
    return {key_id: name for key_id, name in rows}


async def key_exists(session: AsyncSession, key_id: uuid.UUID) -> bool:
    return await session.scalar(select(LocalKey.id).where(LocalKey.id == key_id)) is not None


async def update_unrevoked_key(session: AsyncSession, key: LocalKey, values: dict[str, Any]) -> bool:
    """Write ``values`` unless the stored key is revoked or gone; return whether they were written.

    The database checks the status as part of the write, so a revoke that commits after ``key`` was
    loaded is never overwritten.
    """
    result = await session.execute(
        update(LocalKey)
        .where(LocalKey.id == key.id, LocalKey.status != KeyStatus.REVOKED)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if cast(CursorResult[Any], result).rowcount == 0:
        return False
    await session.refresh(key)
    return True


async def mark_key_used(session: AsyncSession, key_id: uuid.UUID, used_at: datetime) -> None:
    """Set ``last_used_at`` without touching ``updated_at``."""
    await session.execute(
        update(LocalKey)
        .where(LocalKey.id == key_id)
        .values(last_used_at=used_at, updated_at=LocalKey.updated_at)
    )


async def mark_keys_used(session: AsyncSession, key_ids: Collection[uuid.UUID], used_at: datetime) -> None:
    """``mark_key_used`` for many keys. Keys already loaded in the session are not refreshed."""
    await session.execute(
        update(LocalKey)
        .where(LocalKey.id.in_(key_ids))
        .values(last_used_at=used_at, updated_at=LocalKey.updated_at)
        .execution_options(synchronize_session=False)
    )


async def delete_revoked_keys(session: AsyncSession, *, revoked_before: datetime | None = None) -> int:
    """Delete revoked keys, optionally only those revoked before a time; return how many."""
    statement = delete(LocalKey).where(LocalKey.status == KeyStatus.REVOKED)
    if revoked_before is not None:
        statement = statement.where(LocalKey.revoked_at < revoked_before)
    result = await session.execute(statement.returning(LocalKey.id))
    return len(result.all())
