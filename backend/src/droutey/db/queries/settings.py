"""Queries on ``router_settings``."""

from sqlalchemy.ext.asyncio import AsyncSession

from droutey.db.models import RouterSettings

ROUTER_SETTINGS_ID = 1


async def get_router_settings(session: AsyncSession) -> RouterSettings | None:
    """The single settings row, which migration 0001 seeds."""
    return await session.get(RouterSettings, ROUTER_SETTINGS_ID)
