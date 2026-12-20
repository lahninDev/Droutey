"""Bundled/refreshable provider and model templates endpoint (admin API)."""

from fastapi import APIRouter, Depends

from droutey.admin.deps import AdminDep, SessionDep, admin_guard
from droutey.admin.schemas import ModelTemplateOut, ProviderTemplateOut, TemplatesOut
from droutey.deps import HttpClientDep
from droutey.models import AuditActor
from droutey.services import template_catalog

router = APIRouter(prefix="/api", tags=["admin-templates"], dependencies=[Depends(admin_guard)])


def _model_out(model: template_catalog.ModelTemplate) -> ModelTemplateOut:
    return ModelTemplateOut(
        id=model.id,
        name=model.name,
        input_per_mtok=model.input_per_mtok,
        output_per_mtok=model.output_per_mtok,
        cache_read_per_mtok=model.cache_read_per_mtok,
        cache_write_per_mtok=model.cache_write_per_mtok,
        context_window=model.context_window,
        max_output_tokens=model.max_output_tokens,
    )


def _catalog_out(catalog: template_catalog.CatalogData) -> TemplatesOut:
    return TemplatesOut(
        source=catalog.source,
        source_url=catalog.source_url,
        snapshot_date=catalog.snapshot_date,
        stale_notice=catalog.stale_notice,
        providers=[
            ProviderTemplateOut(
                id=provider.id,
                name=provider.name,
                kind=provider.kind,
                base_url=provider.base_url,
                docs_url=provider.docs_url,
                models=[_model_out(model) for model in provider.models],
            )
            for provider in catalog.providers
        ],
    )


@router.get("/templates", response_model=TemplatesOut)
async def get_templates(_: AdminDep, session: SessionDep) -> TemplatesOut:
    return _catalog_out(await template_catalog.get_catalog(session))


@router.post("/templates/refresh", response_model=TemplatesOut)
async def refresh_templates(
    _: AdminDep,
    session: SessionDep,
    client: HttpClientDep,
) -> TemplatesOut:
    catalog = await template_catalog.fetch_catalog(client)
    await template_catalog.save_catalog(session, catalog, actor=AuditActor.ADMIN)
    await session.commit()
    return _catalog_out(catalog)
