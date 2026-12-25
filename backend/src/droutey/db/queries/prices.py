"""Queries on ``model_prices``."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from droutey.db.models import ModelPrice


async def list_prices(session: AsyncSession, provider_id: uuid.UUID) -> list[ModelPrice]:
    """A provider's prices, ordered by pattern. Runs on the request path when a cost limit applies."""
    result = await session.scalars(
        select(ModelPrice).where(ModelPrice.provider_id == provider_id).order_by(ModelPrice.model_pattern)
    )
    return list(result.all())


async def get_price(session: AsyncSession, price_id: uuid.UUID) -> ModelPrice | None:
    return await session.get(ModelPrice, price_id)


async def price_pattern_in_use(
    session: AsyncSession,
    provider_id: uuid.UUID,
    model_pattern: str,
    *,
    exclude_id: uuid.UUID | None = None,
) -> bool:
    statement = select(ModelPrice.id).where(
        ModelPrice.provider_id == provider_id,
        ModelPrice.model_pattern == model_pattern,
    )
    if exclude_id is not None:
        statement = statement.where(ModelPrice.id != exclude_id)
    return await session.scalar(statement.limit(1)) is not None
