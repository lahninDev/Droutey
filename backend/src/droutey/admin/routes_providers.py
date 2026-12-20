"""Admin provider management routes (docs/API.md §3.4)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Response

from droutey.admin.deps import SessionDep, admin_guard, require_admin
from droutey.admin.schemas import (
    ProviderCreate,
    ProviderCredentialUpdate,
    ProviderOut,
    ProviderPatchOut,
    ProviderTestOut,
    ProviderUpdate,
)
from droutey.deps import HttpClientDep, RegistryDep, SettingsDep
from droutey.models import AuditActor
from droutey.services import providers as providers_service

router = APIRouter(
    prefix="/api/providers",
    tags=["admin-providers"],
    dependencies=[Depends(admin_guard), Depends(require_admin)],
)


@router.get("", response_model=list[ProviderOut])
async def list_providers(session: SessionDep) -> list[ProviderOut]:
    rows = await providers_service.list_providers(session)
    return [ProviderOut.from_model(provider, key_count) for provider, key_count in rows]


@router.post("", response_model=ProviderOut, status_code=201)
async def create_provider(
    body: ProviderCreate,
    session: SessionDep,
    settings: SettingsDep,
) -> ProviderOut:
    provider = await providers_service.create_provider(
        session,
        name=body.name,
        kind=body.kind,
        base_url=body.base_url,
        credential=body.credential,
        enabled=body.enabled,
        daily_cost_limit=body.daily_cost_limit,
        monthly_cost_limit=body.monthly_cost_limit,
        settings=settings,
        actor=AuditActor.ADMIN,
    )
    await session.commit()
    return ProviderOut.from_model(provider, 0)


@router.get("/{provider_id}", response_model=ProviderOut)
async def get_provider(provider_id: UUID, session: SessionDep) -> ProviderOut:
    provider, key_count = await providers_service.get_provider(session, provider_id)
    return ProviderOut.from_model(provider, key_count)


@router.patch("/{provider_id}", response_model=ProviderPatchOut)
async def update_provider(
    provider_id: UUID,
    body: ProviderUpdate,
    session: SessionDep,
    registry: RegistryDep,
) -> ProviderPatchOut:
    provider, key_count, effects = await providers_service.update_provider(
        session,
        provider_id,
        provided=body.model_fields_set,
        name=body.name,
        base_url=body.base_url,
        enabled=body.enabled,
        daily_cost_limit=body.daily_cost_limit,
        monthly_cost_limit=body.monthly_cost_limit,
        actor=AuditActor.ADMIN,
    )
    await session.commit()
    aborted = effects.apply(registry)
    return ProviderPatchOut.from_model(provider, key_count, aborted_requests=aborted)


@router.put("/{provider_id}/credential", response_model=ProviderOut)
async def replace_credential(
    provider_id: UUID,
    body: ProviderCredentialUpdate,
    session: SessionDep,
    settings: SettingsDep,
) -> ProviderOut:
    provider, key_count = await providers_service.replace_credential(
        session,
        provider_id,
        credential=body.credential,
        settings=settings,
        actor=AuditActor.ADMIN,
    )
    await session.commit()
    return ProviderOut.from_model(provider, key_count)


@router.post("/{provider_id}/test", response_model=ProviderTestOut)
async def test_provider(
    provider_id: UUID,
    session: SessionDep,
    settings: SettingsDep,
    http_client: HttpClientDep,
) -> ProviderTestOut:
    result = await providers_service.test_provider(
        session, provider_id, settings=settings, http_client=http_client
    )
    return ProviderTestOut(
        ok=result.ok,
        upstream_status=result.upstream_status,
        latency_ms=result.latency_ms,
        message=result.message,
        model_count=result.model_count,
    )


@router.delete("/{provider_id}", status_code=204)
async def delete_provider(provider_id: UUID, session: SessionDep) -> Response:
    await providers_service.delete_provider(session, provider_id, actor=AuditActor.ADMIN)
    await session.commit()
    return Response(status_code=204)
