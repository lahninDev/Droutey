"""Provider/model template catalog backed by OpenCode's models.dev catalog.

The bundled snapshot in ``templates.py`` is the offline fallback. Admins can refresh the live catalog
from models.dev through ``POST /api/templates/refresh`` or ``droutey update-templates``; the refreshed
catalog is stored in ``template_catalog`` (single row id=1). Templates and prices are editable
starting points only and may differ from official provider pricing.
"""

import logging
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from droutey import __version__, clock
from droutey.errors import DrouteyError, ErrorCode
from droutey.models import AuditActor, ProviderKind, TemplateCatalog
from droutey.services.audit import record_audit

logger = logging.getLogger(__name__)

TEMPLATE_SOURCE: Final = "OpenCode models.dev catalog"
TEMPLATE_SOURCE_URL: Final = "https://models.dev/api.json"
MAX_MODELS_PER_PROVIDER: Final = 6
_DISCLAIMER: Final = (
    "Prices come from OpenCode's models.dev catalog and may differ from official provider pricing "
    "(OpenCode's plans can offer promotional usage multipliers such as 5-6x). Verify current official "
    "model IDs and prices before relying on them for budgets."
)
_EXCLUDE_MODEL_PATTERN: Final = re.compile(
    r"(healthcare|guard|embed|whisper|image|video|audio|tts|asr|speech|vision|realtime|preview|deprecated)",
    re.IGNORECASE,
)
_EXCLUDE_OPENROUTER_PATTERN: Final = re.compile(r"(^~|:free$|:tee$)")

PROVIDER_CONFIGS: Final[tuple[dict[str, str], ...]] = (
    {
        "id": "openai",
        "name": "OpenAI",
        "kind": "openai",
        "base_url": "https://api.openai.com/v1",
    },
    {
        "id": "anthropic",
        "name": "Anthropic",
        "kind": "anthropic",
        "base_url": "https://api.anthropic.com",
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "kind": "openai",
        "base_url": "https://api.deepseek.com/v1",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1",
    },
    {
        "id": "google",
        "name": "Google Gemini",
        "kind": "openai",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
    },
    {
        "id": "xai",
        "name": "xAI",
        "kind": "openai",
        "base_url": "https://api.x.ai/v1",
    },
    {
        "id": "groq",
        "name": "Groq",
        "kind": "openai",
        "base_url": "https://api.groq.com/openai/v1",
    },
    {
        "id": "mistral",
        "name": "Mistral",
        "kind": "openai",
        "base_url": "https://api.mistral.ai/v1",
    },
)


@dataclass(frozen=True, slots=True)
class ModelTemplate:
    id: str
    name: str
    input_per_mtok: Decimal
    output_per_mtok: Decimal
    cache_read_per_mtok: Decimal | None = None
    cache_write_per_mtok: Decimal | None = None
    context_window: int | None = None
    max_output_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class ProviderTemplate:
    id: str
    name: str
    kind: ProviderKind
    base_url: str
    docs_url: str
    models: tuple[ModelTemplate, ...]


@dataclass(frozen=True, slots=True)
class CatalogData:
    source: str
    source_url: str
    snapshot_date: str
    stale_notice: str
    providers: tuple[ProviderTemplate, ...]


def stale_notice(snapshot_date: str) -> str:
    return (
        "Editable starting points from a snapshot of OpenCode's models.dev catalog dated "
        f"{snapshot_date}. {_DISCLAIMER}"
    )


def _numeric(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _decimal(value: Any) -> Decimal:
    return Decimal(str(value))


def _select_models(provider_id: str, provider_data: dict[str, Any]) -> tuple[ModelTemplate, ...]:
    source_models: dict[str, dict[str, Any]] = provider_data.get("models", {})
    selected: list[ModelTemplate] = []
    seen_canonical: set[str] = set()
    candidates = sorted(
        source_models.items(),
        key=lambda item: ((item[1].get("release_date") or ""), item[0]),
        reverse=True,
    )
    for model_id, model in candidates:
        if model.get("status") in {"deprecated", "beta"}:
            continue
        model_type = model.get("type")
        if model_type and model_type not in {"chat", "language"}:
            continue
        output_modalities = (model.get("modalities") or {}).get("output") or []
        if output_modalities and "text" not in output_modalities:
            continue
        cost = model.get("cost") or {}
        if not _numeric(cost.get("input")) or not _numeric(cost.get("output")):
            continue
        name = str(model.get("name") or model_id)
        if _EXCLUDE_MODEL_PATTERN.search(model_id) or _EXCLUDE_MODEL_PATTERN.search(name):
            continue
        if provider_id == "openrouter" and _EXCLUDE_OPENROUTER_PATTERN.search(model_id):
            continue
        canonical = model.get("canonical_model_id")
        if isinstance(canonical, str) and canonical in seen_canonical:
            continue
        if isinstance(canonical, str):
            seen_canonical.add(canonical)
        limit = model.get("limit") or {}
        selected.append(
            ModelTemplate(
                id=model_id,
                name=name,
                input_per_mtok=_decimal(cost["input"]),
                output_per_mtok=_decimal(cost["output"]),
                cache_read_per_mtok=_decimal(cost["cache_read"])
                if _numeric(cost.get("cache_read"))
                else None,
                cache_write_per_mtok=_decimal(cost["cache_write"])
                if _numeric(cost.get("cache_write"))
                else None,
                context_window=limit.get("context") if isinstance(limit.get("context"), int) else None,
                max_output_tokens=limit.get("output") if isinstance(limit.get("output"), int) else None,
            )
        )
        if len(selected) >= MAX_MODELS_PER_PROVIDER:
            break
    if not selected:
        raise RuntimeError(f"no eligible models found for provider {provider_id!r}")
    return tuple(selected)


def build_catalog(data: dict[str, Any], *, snapshot_date: str | None = None) -> CatalogData:
    date = snapshot_date or clock.utcnow().date().isoformat()
    providers: list[ProviderTemplate] = []
    for config in PROVIDER_CONFIGS:
        provider_data = data.get(config["id"])
        if not isinstance(provider_data, dict):
            raise ValueError(f"provider {config['id']!r} missing from catalog")
        docs_url = str(provider_data.get("doc") or "")
        if not docs_url.startswith("https://"):
            raise ValueError(f"provider {config['id']!r} missing docs URL")
        kind = ProviderKind.OPENAI if config["kind"] == "openai" else ProviderKind.ANTHROPIC
        providers.append(
            ProviderTemplate(
                id=config["id"],
                name=config["name"],
                kind=kind,
                base_url=config["base_url"],
                docs_url=docs_url,
                models=_select_models(config["id"], provider_data),
            )
        )
    return CatalogData(
        source=TEMPLATE_SOURCE,
        source_url=TEMPLATE_SOURCE_URL,
        snapshot_date=date,
        stale_notice=stale_notice(date),
        providers=tuple(providers),
    )


def bundled_catalog() -> CatalogData:
    from droutey.services.templates import PROVIDER_TEMPLATES, TEMPLATE_SNAPSHOT_DATE

    return CatalogData(
        source=TEMPLATE_SOURCE,
        source_url=TEMPLATE_SOURCE_URL,
        snapshot_date=TEMPLATE_SNAPSHOT_DATE,
        stale_notice=stale_notice(TEMPLATE_SNAPSHOT_DATE),
        providers=PROVIDER_TEMPLATES,
    )


async def fetch_catalog(client: httpx.AsyncClient) -> CatalogData:
    try:
        response = await client.get(
            TEMPLATE_SOURCE_URL,
            headers={"User-Agent": f"droutey/{__version__}"},
            timeout=45.0,
        )
    except httpx.HTTPError as exc:
        logger.warning("model template catalog fetch failed", extra={"error_type": type(exc).__name__})
        raise DrouteyError(
            ErrorCode.UPSTREAM_UNREACHABLE, "Could not refresh model templates from OpenCode."
        ) from None
    if response.status_code != 200:
        logger.warning("model template catalog fetch returned status", extra={"status": response.status_code})
        raise DrouteyError(ErrorCode.UPSTREAM_UNREACHABLE, "Could not refresh model templates from OpenCode.")
    try:
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("catalog payload must be an object")
        return build_catalog(payload)
    except (ValueError, RuntimeError, TypeError, KeyError) as exc:
        logger.warning("model template catalog invalid", extra={"error_type": type(exc).__name__})
        raise DrouteyError(
            ErrorCode.UPSTREAM_UNREACHABLE, "Could not refresh model templates from OpenCode."
        ) from None


def _price_payload(value: Decimal | None) -> str | None:
    return format(value, "f") if value is not None else None


def _provider_payload(provider: ProviderTemplate) -> dict[str, Any]:
    return {
        "id": provider.id,
        "name": provider.name,
        "kind": provider.kind.value,
        "base_url": provider.base_url,
        "docs_url": provider.docs_url,
        "models": [
            {
                "id": model.id,
                "name": model.name,
                "input_per_mtok": format(model.input_per_mtok, "f"),
                "output_per_mtok": format(model.output_per_mtok, "f"),
                "cache_read_per_mtok": _price_payload(model.cache_read_per_mtok),
                "cache_write_per_mtok": _price_payload(model.cache_write_per_mtok),
                "context_window": model.context_window,
                "max_output_tokens": model.max_output_tokens,
            }
            for model in provider.models
        ],
    }


def _provider_from_payload(payload: dict[str, Any]) -> ProviderTemplate:
    return ProviderTemplate(
        id=str(payload["id"]),
        name=str(payload["name"]),
        kind=ProviderKind(payload["kind"]),
        base_url=str(payload["base_url"]),
        docs_url=str(payload["docs_url"]),
        models=tuple(
            ModelTemplate(
                id=str(model["id"]),
                name=str(model["name"]),
                input_per_mtok=Decimal(str(model["input_per_mtok"])),
                output_per_mtok=Decimal(str(model["output_per_mtok"])),
                cache_read_per_mtok=Decimal(str(model["cache_read_per_mtok"]))
                if model.get("cache_read_per_mtok") is not None
                else None,
                cache_write_per_mtok=Decimal(str(model["cache_write_per_mtok"]))
                if model.get("cache_write_per_mtok") is not None
                else None,
                context_window=model.get("context_window"),
                max_output_tokens=model.get("max_output_tokens"),
            )
            for model in payload["models"]
        ),
    )


async def get_catalog(session: AsyncSession) -> CatalogData:
    row = await session.get(TemplateCatalog, 1)
    if row is None:
        return bundled_catalog()
    return CatalogData(
        source=row.source,
        source_url=row.source_url,
        snapshot_date=row.snapshot_date,
        stale_notice=row.stale_notice,
        providers=tuple(_provider_from_payload(provider) for provider in row.providers),
    )


async def save_catalog(
    session: AsyncSession,
    catalog: CatalogData,
    *,
    actor: AuditActor | str = AuditActor.ADMIN,
) -> None:
    payload = [_provider_payload(provider) for provider in catalog.providers]
    now = clock.utcnow()
    row = await session.get(TemplateCatalog, 1)
    if row is None:
        row = TemplateCatalog(
            id=1,
            source=catalog.source,
            source_url=catalog.source_url,
            snapshot_date=catalog.snapshot_date,
            stale_notice=catalog.stale_notice,
            providers=payload,
            updated_at=now,
        )
        session.add(row)
    else:
        row.source = catalog.source
        row.source_url = catalog.source_url
        row.snapshot_date = catalog.snapshot_date
        row.stale_notice = catalog.stale_notice
        row.providers = payload
        row.updated_at = now
    await record_audit(
        session,
        actor,
        "templates.refreshed",
        target_type="templates",
        details={
            "snapshot_date": catalog.snapshot_date,
            "provider_count": len(catalog.providers),
            "model_count": sum(len(provider.models) for provider in catalog.providers),
        },
    )
