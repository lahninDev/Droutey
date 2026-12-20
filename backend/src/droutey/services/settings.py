"""Router settings (global kill switch) operations (ARCHITECTURE §5, §7.4, API §3.3)."""

from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.errors import DrouteyError, ErrorCode
from droutey.models import AuditActor, RouterSettings
from droutey.proxy.registry import Effects
from droutey.services.audit import record_audit

ROUTER_SETTINGS_ID = 1


async def get_settings_row(session: AsyncSession) -> RouterSettings:
    """Return the singleton ``router_settings`` row, which migration 0001 seeds."""
    row = await session.get(RouterSettings, ROUTER_SETTINGS_ID)
    if row is None:
        raise DrouteyError(ErrorCode.INTERNAL_ERROR, "Router settings are not initialized.")
    return row


async def set_proxy_enabled(
    session: AsyncSession,
    enabled: bool,
    actor: AuditActor | str = AuditActor.ADMIN,
) -> tuple[RouterSettings, Effects]:
    """Set the global kill switch, auditing changes in the caller's transaction.

    Setting the current value is a no-op: no timestamp change, audit event or effect.
    Turning the proxy off returns an effect that aborts all in-flight requests after commit.
    """
    row = await get_settings_row(session)
    if row.proxy_enabled == enabled:
        return row, Effects()

    row.proxy_enabled = enabled
    row.updated_at = clock.utcnow()
    action = "router.resumed" if enabled else "router.suspended"
    await record_audit(
        session,
        actor,
        action,
        target_type="router",
        details={"proxy_enabled": enabled},
    )
    effects = Effects(abort_all=None if enabled else ErrorCode.ROUTER_SUSPENDED)
    return row, effects
