"""Admin routes for router settings and the audit log (API §3.3, §3.7)."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, or_, select

from droutey.admin.deps import AdminDep, SessionDep, admin_guard
from droutey.admin.pagination import DEFAULT_LIMIT, MAX_LIMIT, decode_cursor, encode_cursor
from droutey.admin.schemas import AuditEventOut, Page, SettingsOut, SettingsUpdate
from droutey.deps import RegistryDep
from droutey.models import AuditActor, AuditEvent
from droutey.services import settings as settings_service

router = APIRouter(prefix="/api", tags=["admin-settings"], dependencies=[Depends(admin_guard)])


@router.get("/settings", response_model=SettingsOut)
async def get_settings(session: SessionDep, _: AdminDep) -> SettingsOut:
    row = await settings_service.get_settings_row(session)
    return SettingsOut.from_model(row)


@router.patch("/settings", response_model=SettingsOut)
async def update_settings(
    body: SettingsUpdate,
    session: SessionDep,
    _: AdminDep,
    registry: RegistryDep,
) -> SettingsOut:
    row, effects = await settings_service.set_proxy_enabled(
        session, body.proxy_enabled, actor=AuditActor.ADMIN
    )
    await session.commit()
    aborted = effects.apply(registry)
    return SettingsOut.from_model(row, aborted_requests=aborted)


@router.get("/audit-events", response_model=Page[AuditEventOut])
async def list_audit_events(
    session: SessionDep,
    _: AdminDep,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    cursor: str | None = None,
) -> Page[AuditEventOut]:
    statement = select(AuditEvent)
    if cursor is not None:
        cursor_at, cursor_id = decode_cursor(cursor)
        statement = statement.where(
            or_(
                AuditEvent.at < cursor_at,
                and_(AuditEvent.at == cursor_at, AuditEvent.id < cursor_id),
            )
        )
    statement = statement.order_by(AuditEvent.at.desc(), AuditEvent.id.desc()).limit(limit + 1)
    rows = list((await session.scalars(statement)).all())
    page_rows = rows[:limit]
    next_cursor = encode_cursor(page_rows[-1].at, page_rows[-1].id) if len(rows) > limit else None
    return Page[AuditEventOut](
        items=[AuditEventOut.from_model(event) for event in page_rows],
        next_cursor=next_cursor,
    )
