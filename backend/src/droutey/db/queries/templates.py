"""Queries on ``template_catalog``."""

from sqlalchemy.ext.asyncio import AsyncSession

from droutey.db.models import TemplateCatalog


async def get_template_catalog(session: AsyncSession) -> TemplateCatalog | None:
    """The refreshed catalog row, or ``None`` before the first refresh."""
    return await session.get(TemplateCatalog, 1)
