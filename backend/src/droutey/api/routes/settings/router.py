"""Admin routes for router settings and the audit log (API §3.3, §3.7)."""

from fastapi import APIRouter

from droutey.api.deps import SessionDep
from droutey.api.pagination import DEFAULT_LIMIT, decode_cursor, encode_cursor
from droutey.api.routes.settings import docs
from droutey.api.routes.settings.schemas import AuditEventOut, SettingsOut, SettingsUpdate
from droutey.api.schemas import Page
from droutey.db.models import AuditActor
from droutey.db.queries import audit as audit_queries
from droutey.deps import RegistryDep
from droutey.services import settings as settings_service

router = APIRouter(tags=[docs.TAG.name])


@router.get("/settings", **docs.GET.options())
async def get_settings(session: SessionDep) -> SettingsOut:
    row = await settings_service.get_settings_row(session)
    return SettingsOut.from_model(row)


@router.patch("/settings", **docs.UPDATE.options())
async def update_settings(
    body: SettingsUpdate,
    session: SessionDep,
    registry: RegistryDep,
) -> SettingsOut:
    row, effects = await settings_service.set_proxy_enabled(
        session, body.proxy_enabled, actor=AuditActor.ADMIN
    )
    await session.commit()
    aborted = effects.apply(registry)
    return SettingsOut.from_model(row, aborted_requests=aborted)


@router.get("/audit-events", **docs.AUDIT_EVENTS.options())
async def list_audit_events(
    session: SessionDep,
    limit: docs.PageLimit = DEFAULT_LIMIT,
    cursor: docs.PageCursor = None,
) -> Page[AuditEventOut]:
    before = decode_cursor(cursor) if cursor is not None else None
    rows = await audit_queries.list_audit_events(session, limit=limit + 1, before=before)
    page_rows = rows[:limit]
    next_cursor = encode_cursor(page_rows[-1].at, page_rows[-1].id) if len(rows) > limit else None
    return Page[AuditEventOut](
        items=[AuditEventOut.from_model(event) for event in page_rows],
        next_cursor=next_cursor,
    )
