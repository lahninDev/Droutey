"""Queries on ``audit_events``."""

import uuid
from datetime import datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from droutey.db.models import AuditEvent


async def list_audit_events(
    session: AsyncSession, *, limit: int, before: tuple[datetime, uuid.UUID] | None = None
) -> list[AuditEvent]:
    """Up to ``limit`` events, newest first, optionally only those older than ``before`` (time, id)."""
    statement = select(AuditEvent)
    if before is not None:
        before_at, before_id = before
        statement = statement.where(
            or_(
                AuditEvent.at < before_at,
                and_(AuditEvent.at == before_at, AuditEvent.id < before_id),
            )
        )
    statement = statement.order_by(AuditEvent.at.desc(), AuditEvent.id.desc()).limit(limit)
    return list((await session.scalars(statement)).all())
