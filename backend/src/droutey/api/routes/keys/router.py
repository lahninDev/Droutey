"""Admin local key routes (docs/API.md §3.5)."""

from fastapi import APIRouter, Response

from droutey.api.deps import SessionDep
from droutey.api.routes.keys import docs
from droutey.api.routes.keys.schemas import (
    KeyCreate,
    KeyCreatedOut,
    KeyMutationOut,
    KeyOut,
    KeyUpdate,
    PurgeRevokedOut,
)
from droutey.db.models import AuditActor
from droutey.deps import RegistryDep
from droutey.services import keys as keys_service

router = APIRouter(prefix="/keys", tags=[docs.TAG.name])


@router.get("", **docs.LIST.options())
async def list_keys(
    session: SessionDep,
    provider_id: docs.ProviderFilter = None,
    status: docs.StatusFilter = None,
    include_revoked: docs.IncludeRevoked = False,
) -> list[KeyOut]:
    views = await keys_service.list_keys(
        session, provider_id=provider_id, status=status, include_revoked=include_revoked
    )
    return [KeyOut.from_model(view.key, view.provider_name) for view in views]


@router.post("", status_code=201, **docs.CREATE.options())
async def create_key(
    body: KeyCreate,
    session: SessionDep,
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


@router.post("/purge-revoked", **docs.PURGE_REVOKED.options())
async def purge_revoked_keys(session: SessionDep) -> PurgeRevokedOut:
    deleted = await keys_service.purge_revoked_keys(session, actor=AuditActor.ADMIN)
    await session.commit()
    return PurgeRevokedOut(deleted=deleted)


@router.get("/{key_id}", **docs.GET.options())
async def get_key(key_id: docs.KeyId, session: SessionDep) -> KeyOut:
    view = await keys_service.get_key(session, key_id)
    return KeyOut.from_model(view.key, view.provider_name)


@router.patch("/{key_id}", **docs.UPDATE.options())
async def update_key(
    key_id: docs.KeyId,
    body: KeyUpdate,
    session: SessionDep,
    registry: RegistryDep,
) -> KeyMutationOut:
    changes = body.model_dump(exclude_unset=True)
    view, effects = await keys_service.update_key(session, key_id, changes, actor=AuditActor.ADMIN)
    await session.commit()
    aborted = effects.apply(registry)
    return KeyMutationOut.from_view(view.key, view.provider_name, aborted_requests=aborted)


@router.post("/{key_id}/revoke", **docs.REVOKE.options())
async def revoke_key(
    key_id: docs.KeyId,
    session: SessionDep,
    registry: RegistryDep,
) -> KeyMutationOut:
    view, effects = await keys_service.revoke_key(session, key_id, actor=AuditActor.ADMIN)
    await session.commit()
    aborted = effects.apply(registry)
    return KeyMutationOut.from_view(view.key, view.provider_name, aborted_requests=aborted)


@router.delete("/{key_id}", status_code=204, **docs.DELETE.options())
async def delete_key(key_id: docs.KeyId, session: SessionDep) -> Response:
    await keys_service.delete_revoked_key(session, key_id, actor=AuditActor.ADMIN)
    await session.commit()
    return Response(status_code=204)
