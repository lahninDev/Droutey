"""Admin provider management routes (docs/API.md §3.4)."""

from fastapi import APIRouter, Response

from droutey.api.deps import SessionDep
from droutey.api.routes.providers import docs
from droutey.api.routes.providers.schemas import (
    ProviderCreate,
    ProviderCredentialUpdate,
    ProviderOut,
    ProviderPatchOut,
    ProviderTestOut,
    ProviderUpdate,
)
from droutey.db.models import AuditActor
from droutey.deps import HttpClientDep, RegistryDep, SettingsDep
from droutey.services import providers as providers_service

router = APIRouter(prefix="/providers", tags=[docs.TAG.name])


@router.get("", **docs.LIST.options())
async def list_providers(session: SessionDep) -> list[ProviderOut]:
    rows = await providers_service.list_providers(session)
    return [ProviderOut.from_model(provider, key_count) for provider, key_count in rows]


@router.post("", status_code=201, **docs.CREATE.options())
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


@router.get("/{provider_id}", **docs.GET.options())
async def get_provider(provider_id: docs.ProviderId, session: SessionDep) -> ProviderOut:
    provider, key_count = await providers_service.get_provider(session, provider_id)
    return ProviderOut.from_model(provider, key_count)


@router.patch("/{provider_id}", **docs.UPDATE.options())
async def update_provider(
    provider_id: docs.ProviderId,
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


@router.put("/{provider_id}/credential", **docs.REPLACE_CREDENTIAL.options())
async def replace_credential(
    provider_id: docs.ProviderId,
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


@router.post("/{provider_id}/test", **docs.TEST.options())
async def test_provider(
    provider_id: docs.ProviderId,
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


@router.delete("/{provider_id}", status_code=204, **docs.DELETE.options())
async def delete_provider(provider_id: docs.ProviderId, session: SessionDep) -> Response:
    await providers_service.delete_provider(session, provider_id, actor=AuditActor.ADMIN)
    await session.commit()
    return Response(status_code=204)
