"""Queries on ``providers``."""

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from droutey.db.models import LocalKey, Provider, RequestLog


async def get_provider(session: AsyncSession, provider_id: uuid.UUID) -> Provider | None:
    return await session.get(Provider, provider_id)


async def provider_exists(session: AsyncSession, provider_id: uuid.UUID) -> bool:
    return await session.scalar(select(Provider.id).where(Provider.id == provider_id)) is not None


async def get_provider_name(session: AsyncSession, provider_id: uuid.UUID) -> str | None:
    return await session.scalar(select(Provider.name).where(Provider.id == provider_id))


async def provider_name_in_use(
    session: AsyncSession, name: str, *, exclude_id: uuid.UUID | None = None
) -> bool:
    statement = select(Provider.id).where(Provider.name == name)
    if exclude_id is not None:
        statement = statement.where(Provider.id != exclude_id)
    return await session.scalar(statement) is not None


async def count_provider_keys(session: AsyncSession, provider_id: uuid.UUID) -> int:
    """How many keys belong to the provider, revoked ones included."""
    count = await session.scalar(
        select(func.count()).select_from(LocalKey).where(LocalKey.provider_id == provider_id)
    )
    return int(count or 0)


async def detach_request_logs(session: AsyncSession, provider_id: uuid.UUID) -> None:
    """Keep the provider's request logs, without the provider."""
    await session.execute(
        update(RequestLog).where(RequestLog.provider_id == provider_id).values(provider_id=None)
    )


async def list_providers(session: AsyncSession) -> list[Provider]:
    return list((await session.scalars(select(Provider).order_by(Provider.name, Provider.id))).all())


async def list_providers_with_key_counts(session: AsyncSession) -> list[tuple[Provider, int]]:
    """Every provider with its number of keys, ordered by name."""
    counts = (
        select(
            LocalKey.provider_id.label("provider_id"),
            func.count(LocalKey.id).label("key_count"),
        )
        .group_by(LocalKey.provider_id)
        .subquery()
    )
    statement = (
        select(Provider, func.coalesce(counts.c.key_count, 0).label("key_count"))
        .outerjoin(counts, counts.c.provider_id == Provider.id)
        .order_by(Provider.name)
    )
    result = await session.execute(statement)
    return [(provider, int(key_count)) for provider, key_count in result.all()]
