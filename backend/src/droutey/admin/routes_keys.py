"""Admin local key routes (docs/API.md §3.5)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Response

from droutey.admin.deps import AdminDep, SessionDep, admin_guard
from droutey.admin.schemas import (
    KeyCreate,
    KeyCreatedOut,
    KeyMutationOut,
    KeyOut,
    KeyUpdate,
    PurgeRevokedOut,
)
from droutey.deps import RegistryDep
from droutey.models import AuditActor, KeyStatus
from droutey.services import keys as keys_service

router = APIRouter(prefix="/api/keys", tags=["admin-keys"], dependencies=[Depends(admin_guard)])


@router.get("", response_model=list[KeyOut])
async def list_keys(
    session: SessionDep,
    _: AdminDep,
    provider_id: UUID | None = None,
    status: KeyStatus | None = None,
    include_revoked: bool = False,
) -> list[KeyOut]:
    views = await keys_service.list_keys(
        session, provider_id=provider_id, status=status, include_revoked=include_revoked
    )
    return [KeyOut.from_model(view.key, view.provider_name) for view in views]


@router.post("", status_code=201, response_model=KeyCreatedOut)
async def create_key(
    body: KeyCreate,
    session: SessionDep,
    _: AdminDep,
) -> KeyCreatedOut:
    key, secret = await keys_service.create_key(
        session,
        name=body.name,
        provider_id=body.provider_id,
        allowed_models=body.allowed_models,
        rpm_limit=body.rpm_limit,
        max_concurrency=body.max_concurrency,
        daily_request_limit=body.daily_request_limit,
        daily_cost_limit=body.daily_cost_limit,
        monthly_cost_limit=body.monthly_cost_limit,
        max_request_seconds=body.max_request_seconds,
        expires_at=body.expires_at,
        actor=AuditActor.ADMIN,
    )
    view = await keys_service.get_key(session, key.id)
    await session.commit()
    return KeyCreatedOut(key=KeyOut.from_model(view.key, view.provider_name), secret=secret)


@router.post("/purge-revoked", response_model=PurgeRevokedOut)
async def purge_revoked_keys(session: SessionDep, _: AdminDep) -> PurgeRevokedOut:
    """Permanently delete every revoked key (ADR-030)."""
    deleted = await keys_service.purge_revoked_keys(session, actor=AuditActor.ADMIN)
    await session.commit()
    return PurgeRevokedOut(deleted=deleted)


@router.get("/{key_id}", response_model=KeyOut)
async def get_key(key_id: UUID, session: SessionDep, _: AdminDep) -> KeyOut:
    view = await keys_service.get_key(session, key_id)
    return KeyOut.from_model(view.key, view.provider_name)


@router.patch("/{key_id}", response_model=KeyMutationOut)
async def update_key(
    key_id: UUID,
    body: KeyUpdate,
    session: SessionDep,
    _: AdminDep,
    registry: RegistryDep,
) -> KeyMutationOut:
    changes = body.model_dump(exclude_unset=True)
    view, effects = await keys_service.update_key(session, key_id, changes, actor=AuditActor.ADMIN)
    await session.commit()
    aborted = effects.apply(registry)
    return KeyMutationOut.from_view(view.key, view.provider_name, aborted_requests=aborted)


@router.post("/{key_id}/revoke", response_model=KeyMutationOut)
async def revoke_key(
    key_id: UUID,
    session: SessionDep,
    _: AdminDep,
    registry: RegistryDep,
) -> KeyMutationOut:
    view, effects = await keys_service.revoke_key(session, key_id, actor=AuditActor.ADMIN)
    await session.commit()
    aborted = effects.apply(registry)
    return KeyMutationOut.from_view(view.key, view.provider_name, aborted_requests=aborted)


@router.delete("/{key_id}", status_code=204, response_class=Response)
async def delete_key(key_id: UUID, session: SessionDep, _: AdminDep) -> Response:
    """Permanently delete a revoked key; active or disabled keys must be revoked first (409)."""
    await keys_service.delete_revoked_key(session, key_id, actor=AuditActor.ADMIN)
    await session.commit()
    return Response(status_code=204)
