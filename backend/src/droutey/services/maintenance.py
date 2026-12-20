"""Retention cleanup and its periodic background task (ARCHITECTURE §5, §8.4).

The cleanup helper operates on the caller's session and never commits; ``run_cleanup_cycle`` owns
the transaction for the background task (the task runner, not a route-facing service operation).
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, cast

from sqlalchemy import delete
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from droutey import clock
from droutey.config import Settings
from droutey.models import AdminSession, AuditActor, RequestLog, UsageCounter
from droutey.services import keys as keys_service

logger = logging.getLogger(__name__)

USAGE_COUNTER_RETENTION_DAYS: Final = 400
MAINTENANCE_INTERVAL_SECONDS: Final = 6 * 60 * 60


@dataclass(frozen=True, slots=True)
class CleanupStats:
    request_logs: int = 0
    admin_sessions: int = 0
    usage_counters: int = 0
    revoked_keys: int = 0


def _rowcount(result: Any) -> int:
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def cleanup_retention(
    session: AsyncSession,
    *,
    now: datetime,
    log_retention_days: int,
    revoked_key_retention_days: int = 0,
) -> CleanupStats:
    """Delete expired sessions, old logs, counters outside retention and long-revoked keys (no commit)."""
    log_cutoff = now - timedelta(days=log_retention_days)
    counter_cutoff = now.astimezone(UTC).date() - timedelta(days=USAGE_COUNTER_RETENTION_DAYS)

    request_logs = _rowcount(
        await session.execute(delete(RequestLog).where(RequestLog.started_at < log_cutoff))
    )
    admin_sessions = _rowcount(
        await session.execute(delete(AdminSession).where(AdminSession.expires_at <= now))
    )
    usage_counters = _rowcount(
        await session.execute(delete(UsageCounter).where(UsageCounter.period_start < counter_cutoff))
    )
    revoked_keys = 0
    key_cutoff = keys_service.revoked_key_cutoff(now, revoked_key_retention_days)
    if key_cutoff is not None:
        revoked_keys = await keys_service.purge_revoked_keys(
            session, revoked_before=key_cutoff, actor=AuditActor.SYSTEM
        )
    return CleanupStats(
        request_logs=request_logs,
        admin_sessions=admin_sessions,
        usage_counters=usage_counters,
        revoked_keys=revoked_keys,
    )


async def run_cleanup_cycle(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    now: datetime | None = None,
) -> CleanupStats:
    """Run one retention cleanup in its own committed transaction."""
    current = now if now is not None else clock.utcnow()
    async with session_factory() as session, session.begin():
        stats = await cleanup_retention(
            session,
            now=current,
            log_retention_days=settings.log_retention_days,
            revoked_key_retention_days=settings.revoked_key_retention_days,
        )
    logger.info(
        "retention cleanup complete",
        extra={
            "request_logs_deleted": stats.request_logs,
            "admin_sessions_deleted": stats.admin_sessions,
            "usage_counters_deleted": stats.usage_counters,
            "revoked_keys_deleted": stats.revoked_keys,
        },
    )
    return stats


async def maintenance_loop(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    interval_seconds: float = MAINTENANCE_INTERVAL_SECONDS,
    startup_done: asyncio.Event | None = None,
) -> None:
    """Run retention cleanup at startup and then every ``interval_seconds`` until cancelled.

    When ``startup_done`` is given it is set once the first cleanup attempt finishes (successfully
    or not), letting the lifespan wait for the startup pass before serving.
    """
    while True:
        try:
            await run_cleanup_cycle(session_factory, settings)
        except Exception:
            logger.exception("retention cleanup failed")
        if startup_done is not None:
            startup_done.set()
        await asyncio.sleep(interval_seconds)
