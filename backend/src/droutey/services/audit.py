"""Audit event recording (ARCHITECTURE §5, SECURITY §6).

Audit events are added to the caller's transaction; services never commit. ``details`` must contain
field names and non-secret values only (never passwords, keys, tokens or credentials).
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.db.models import AuditActor, AuditEvent


async def record_audit(
    session: AsyncSession,
    actor: AuditActor | str,
    action: str,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> AuditEvent:
    """Add an audit event to ``session``'s current transaction and flush it."""
    event = AuditEvent(
        at=clock.utcnow(),
        actor=actor if isinstance(actor, AuditActor) else AuditActor(actor),
        action=action,
        target_type=target_type,
        target_id=target_id,
        details=dict(details) if details is not None else {},
    )
    session.add(event)
    await session.flush()
    return event
