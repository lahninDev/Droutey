from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from droutey.db.models import AuditEvent, TemplateCatalog
from droutey.errors import DrouteyError, ErrorCode
from droutey.services import template_catalog

EXPECTED_PROVIDERS = {
    "openai": ("openai", "https://api.openai.com/v1"),
    "anthropic": ("anthropic", "https://api.anthropic.com"),
    "deepseek": ("openai", "https://api.deepseek.com/v1"),
    "openrouter": ("openai", "https://openrouter.ai/api/v1"),
    "google": ("openai", "https://generativelanguage.googleapis.com/v1beta/openai"),
    "xai": ("openai", "https://api.x.ai/v1"),
    "groq": ("openai", "https://api.groq.com/openai/v1"),
    "mistral": ("openai", "https://api.mistral.ai/v1"),
}


async def test_templates_require_admin(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/templates")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"
    refresh = await client.post("/api/v1/templates/refresh")
    assert refresh.status_code == 401
    assert refresh.json()["error"]["code"] == "unauthorized"


async def test_templates_catalog_shape_and_provenance(admin_client: httpx.AsyncClient) -> None:
    response = await admin_client.get("/api/v1/templates")
    assert response.status_code == 200
    body = response.json()

    assert body["source"] == "OpenCode models.dev catalog"
    assert body["source_url"] == "https://models.dev/api.json"
    assert body["snapshot_date"]
    assert "snapshot" in body["stale_notice"].lower()
    assert "verify" in body["stale_notice"].lower()

    providers = body["providers"]
    assert {provider["id"] for provider in providers} == set(EXPECTED_PROVIDERS)
    for provider in providers:
        expected_kind, expected_base_url = EXPECTED_PROVIDERS[provider["id"]]
        assert provider["kind"] == expected_kind
        assert provider["base_url"] == expected_base_url
        assert provider["docs_url"].startswith("https://")
        assert provider["models"]
        model_ids = [model["id"] for model in provider["models"]]
        assert len(model_ids) == len(set(model_ids))
        for model in provider["models"]:
            assert model["id"] and model["name"]
            assert model["input_per_mtok"].count(".") == 1
            assert len(model["input_per_mtok"].split(".")[1]) == 6
            assert len(model["output_per_mtok"].split(".")[1]) == 6
            for field in ("cache_read_per_mtok", "cache_write_per_mtok"):
                if model[field] is not None:
                    assert len(model[field].split(".")[1]) == 6

    by_id = {provider["id"]: provider for provider in providers}
    deepseek_models = {model["id"] for model in by_id["deepseek"]["models"]}
    assert deepseek_models == {"deepseek-flash", "deepseek-v4-pro"}
    assert "deepseek-chat" not in deepseek_models
    assert "deepseek-reasoner" not in deepseek_models
    assert "deepseek-v4-flash" not in deepseek_models
    anthropic_models = {model["id"] for model in by_id["anthropic"]["models"]}
    assert "claude-sonnet-5-5" in anthropic_models
    openai_models = {model["id"] for model in by_id["openai"]["models"]}
    assert "gpt-6.3-astra" in openai_models
    assert "snapshot" in body["stale_notice"].lower()
    assert "official" in body["stale_notice"].lower()
    assert "models.dev" in body["stale_notice"].lower()


def _custom_catalog() -> template_catalog.CatalogData:
    return template_catalog.CatalogData(
        source=template_catalog.TEMPLATE_SOURCE,
        source_url=template_catalog.TEMPLATE_SOURCE_URL,
        snapshot_date="2099-01-01",
        stale_notice="Custom refreshed notice: pricing may differ from official rates.",
        providers=(
            template_catalog.ProviderTemplate(
                id="custom",
                name="Custom Provider",
                kind=template_catalog.ProviderKind.OPENAI,
                base_url="https://custom.example/v1",
                docs_url="https://custom.example/docs",
                models=(
                    template_catalog.ModelTemplate(
                        id="custom-model",
                        name="Custom Model",
                        input_per_mtok=Decimal("1.234567"),
                        output_per_mtok=Decimal("7.654321"),
                        cache_read_per_mtok=Decimal("0.1"),
                        cache_write_per_mtok=None,
                        context_window=1000,
                        max_output_tokens=500,
                    ),
                ),
            ),
        ),
    )


async def test_refresh_templates_persists_catalog_and_audit(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_fetch(client: httpx.AsyncClient) -> template_catalog.CatalogData:
        return _custom_catalog()

    monkeypatch.setattr(template_catalog, "fetch_catalog", fake_fetch)
    response = await admin_client.post("/api/v1/templates/refresh")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["snapshot_date"] == "2099-01-01"
    assert body["providers"][0]["id"] == "custom"
    assert body["providers"][0]["models"][0]["input_per_mtok"] == "1.234567"

    response = await admin_client.get("/api/v1/templates")
    assert response.status_code == 200
    assert response.json()["providers"][0]["id"] == "custom"
    assert response.json()["stale_notice"].startswith("Custom refreshed notice")

    row = await db_session.get(TemplateCatalog, 1)
    assert row is not None
    assert row.snapshot_date == "2099-01-01"
    assert row.providers[0]["id"] == "custom"
    audit_actions = (
        await db_session.scalars(select(AuditEvent.action).where(AuditEvent.action == "templates.refreshed"))
    ).all()
    assert audit_actions == ["templates.refreshed"]


async def test_refresh_templates_failure_keeps_existing_catalog(
    admin_client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fail_fetch(client: httpx.AsyncClient) -> template_catalog.CatalogData:
        raise DrouteyError(
            ErrorCode.UPSTREAM_UNREACHABLE,
            "Could not refresh model templates from OpenCode.",
        )

    monkeypatch.setattr(template_catalog, "fetch_catalog", fail_fetch)
    response = await admin_client.post("/api/v1/templates/refresh")
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_unreachable"

    response = await admin_client.get("/api/v1/templates")
    assert response.status_code == 200
    body = response.json()
    assert {provider["id"] for provider in body["providers"]} == set(EXPECTED_PROVIDERS)
