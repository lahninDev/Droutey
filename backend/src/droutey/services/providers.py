"""Provider management operations (docs/API.md §3.4, ARCHITECTURE §6.3, §7.4).

Services never commit; route handlers own transactions and apply post-commit ``Effects``.
Credentials are encrypted before storage and are never logged, returned or included in error messages.
"""

import ipaddress
import json
import logging
import re
import uuid
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Literal
from urllib.parse import urlsplit

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.config import Settings
from droutey.errors import DrouteyError, ErrorCode
from droutey.models import AuditActor, LocalKey, Provider, ProviderKind
from droutey.providers.registry import get_adapter
from droutey.proxy.registry import Effects
from droutey.security.crypto import (
    CredentialCipher,
    CredentialDecryptionError,
    credential_hint,
)
from droutey.services.audit import record_audit

logger = logging.getLogger(__name__)

CONNECTIVITY_TIMEOUT_SECONDS: Final = 10.0
MAX_BASE_URL_LENGTH: Final = 512
MAX_MESSAGE_LENGTH: Final = 200

_NAME_PATTERN: Final = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_UPDATABLE_FIELDS: Final = frozenset(
    {"name", "base_url", "enabled", "daily_cost_limit", "monthly_cost_limit"}
)


@dataclass(frozen=True, slots=True)
class ConnectivityResult:
    ok: bool
    upstream_status: int | None
    latency_ms: int
    message: str
    model_count: int | None


def _validation_error(field: str, message: str) -> DrouteyError:
    return DrouteyError(
        ErrorCode.VALIDATION_ERROR,
        "Request validation failed.",
        details=[{"loc": ["body", field], "msg": message}],
    )


def _validate_name(name: str) -> None:
    if not _NAME_PATTERN.fullmatch(name):
        raise _validation_error("name", "must match ^[a-z0-9][a-z0-9-]{0,63}$")


def _validate_credential(credential: str) -> None:
    if not 1 <= len(credential) <= 4096:
        raise _validation_error("credential", "must be between 1 and 4096 characters")


def normalize_base_url(base_url: str) -> str:
    """Validate a base URL per ARCHITECTURE §6.3 and strip trailing slashes.

    Requires an http/https scheme, a host, no query/fragment and no userinfo.
    Error messages never include the supplied URL (it may contain credentials).
    """
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in base_url):
        raise _validation_error("base_url", "must not contain whitespace or control characters")
    normalized = base_url.rstrip("/")
    if not normalized:
        raise _validation_error("base_url", "must be a valid http or https URL")
    if len(normalized) > MAX_BASE_URL_LENGTH:
        raise _validation_error("base_url", f"must be at most {MAX_BASE_URL_LENGTH} characters")
    if "?" in normalized or "#" in normalized:
        raise _validation_error("base_url", "must not contain a query or fragment")
    try:
        parsed = urlsplit(normalized)
        port = parsed.port
    except ValueError:
        raise _validation_error("base_url", "must be a valid http or https URL") from None
    if parsed.scheme.lower() not in {"http", "https"}:
        raise _validation_error("base_url", "scheme must be http or https")
    if not parsed.hostname:
        raise _validation_error("base_url", "must include a host")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise _validation_error("base_url", "must not contain userinfo")
    if port is not None and port == 0:
        raise _validation_error("base_url", "port must be between 1 and 65535")
    # Reject link-local literal IPs (169.254.0.0/16, fe80::/10): these reach no real LLM provider and
    # include the cloud-metadata endpoint (169.254.169.254). Loopback/private are still allowed so a
    # local LLM server (Ollama, LM Studio) keeps working; full egress filtering is out of scope — the
    # admin who configures providers is already trusted with the host.
    host = parsed.hostname
    if host is not None:
        try:
            ip = ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            ip = None
        if ip is not None and ip.is_link_local:
            raise _validation_error("base_url", "must not be a link-local address")
    return normalized


def _cipher(settings: Settings) -> CredentialCipher:
    return CredentialCipher(settings.encryption_key.get_secret_value())


async def _get_provider(session: AsyncSession, provider_id: uuid.UUID) -> Provider:
    provider = await session.get(Provider, provider_id)
    if provider is None:
        raise DrouteyError(ErrorCode.NOT_FOUND, "Provider not found.")
    return provider


async def _key_count(session: AsyncSession, provider_id: uuid.UUID) -> int:
    count = await session.scalar(
        select(func.count()).select_from(LocalKey).where(LocalKey.provider_id == provider_id)
    )
    return int(count or 0)


async def list_providers(session: AsyncSession) -> list[tuple[Provider, int]]:
    """Return ``(provider, key_count)`` for every provider ordered by name."""
    counts = (
        select(
            LocalKey.provider_id.label("provider_id"),
            func.count(LocalKey.id).label("key_count"),
        )
        .group_by(LocalKey.provider_id)
        .subquery()
    )
    statement = (
        select(Provider, func.coalesce(counts.c.key_count, 0).label("key_count"))
        .outerjoin(counts, counts.c.provider_id == Provider.id)
        .order_by(Provider.name)
    )
    result = await session.execute(statement)
    return [(provider, int(key_count)) for provider, key_count in result.all()]


async def get_provider(session: AsyncSession, provider_id: uuid.UUID) -> tuple[Provider, int]:
    provider = await _get_provider(session, provider_id)
    return provider, await _key_count(session, provider_id)


async def create_provider(
    session: AsyncSession,
    *,
    name: str,
    kind: ProviderKind,
    base_url: str,
    credential: str,
    enabled: bool = True,
    daily_cost_limit: Decimal | None = None,
    monthly_cost_limit: Decimal | None = None,
    settings: Settings,
    actor: AuditActor | str = AuditActor.ADMIN,
) -> Provider:
    _validate_name(name)
    _validate_credential(credential)
    normalized_base_url = normalize_base_url(base_url)
    existing_id = await session.scalar(select(Provider.id).where(Provider.name == name))
    if existing_id is not None:
        raise DrouteyError(ErrorCode.CONFLICT, "A provider with this name already exists.")

    now = clock.utcnow()
    provider = Provider(
        id=uuid.uuid4(),
        name=name,
        kind=kind,
        base_url=normalized_base_url,
        credential_ciphertext=_cipher(settings).encrypt(credential),
        credential_hint=credential_hint(credential),
        enabled=enabled,
        daily_cost_limit=daily_cost_limit,
        monthly_cost_limit=monthly_cost_limit,
        created_at=now,
        updated_at=now,
    )
    session.add(provider)
    try:
        await record_audit(
            session,
            actor,
            "provider.created",
            target_type="provider",
            target_id=provider.id,
            details={
                "name": provider.name,
                "kind": provider.kind.value,
                "base_url": provider.base_url,
                "enabled": provider.enabled,
            },
        )
    except IntegrityError:
        raise DrouteyError(ErrorCode.CONFLICT, "A provider with this name already exists.") from None
    return provider


async def update_provider(
    session: AsyncSession,
    provider_id: uuid.UUID,
    *,
    provided: AbstractSet[str],
    name: str | None = None,
    base_url: str | None = None,
    enabled: bool | None = None,
    daily_cost_limit: Decimal | None = None,
    monthly_cost_limit: Decimal | None = None,
    actor: AuditActor | str = AuditActor.ADMIN,
) -> tuple[Provider, int, Effects]:
    """Apply a partial provider update; fields absent from ``provided`` stay unchanged.

    Explicit ``None`` clears the nullable limits; non-nullable fields reject it.
    """
    unknown = provided - _UPDATABLE_FIELDS
    if unknown:
        raise _validation_error(sorted(unknown)[0], "field is immutable or unknown")

    provider = await _get_provider(session, provider_id)
    effects = Effects()
    changed: list[str] = []

    if "name" in provided:
        if name is None:
            raise _validation_error("name", "must not be null")
        _validate_name(name)
        if name != provider.name:
            duplicate_id = await session.scalar(
                select(Provider.id).where(Provider.name == name, Provider.id != provider_id)
            )
            if duplicate_id is not None:
                raise DrouteyError(ErrorCode.CONFLICT, "A provider with this name already exists.")
            provider.name = name
            changed.append("name")

    if "base_url" in provided:
        if base_url is None:
            raise _validation_error("base_url", "must not be null")
        normalized_base_url = normalize_base_url(base_url)
        if normalized_base_url != provider.base_url:
            provider.base_url = normalized_base_url
            changed.append("base_url")

    if "enabled" in provided:
        if enabled is None:
            raise _validation_error("enabled", "must not be null")
        if enabled != provider.enabled:
            provider.enabled = enabled
            changed.append("enabled")
            if not enabled:
                effects.abort_providers.append((provider_id, ErrorCode.PROVIDER_DISABLED))

    if "daily_cost_limit" in provided and daily_cost_limit != provider.daily_cost_limit:
        provider.daily_cost_limit = daily_cost_limit
        changed.append("daily_cost_limit")

    if "monthly_cost_limit" in provided and monthly_cost_limit != provider.monthly_cost_limit:
        provider.monthly_cost_limit = monthly_cost_limit
        changed.append("monthly_cost_limit")

    if changed:
        provider.updated_at = clock.utcnow()
        try:
            await record_audit(
                session,
                actor,
                "provider.updated",
                target_type="provider",
                target_id=provider.id,
                details={"fields": sorted(changed)},
            )
        except IntegrityError:
            raise DrouteyError(ErrorCode.CONFLICT, "A provider with this name already exists.") from None

    return provider, await _key_count(session, provider_id), effects


async def replace_credential(
    session: AsyncSession,
    provider_id: uuid.UUID,
    *,
    credential: str,
    settings: Settings,
    actor: AuditActor | str = AuditActor.ADMIN,
) -> tuple[Provider, int]:
    _validate_credential(credential)
    provider = await _get_provider(session, provider_id)
    hint = credential_hint(credential)
    provider.credential_ciphertext = _cipher(settings).encrypt(credential)
    provider.credential_hint = hint
    provider.updated_at = clock.utcnow()
    await record_audit(
        session,
        actor,
        "provider.credential_replaced",
        target_type="provider",
        target_id=provider.id,
        details={"credential_hint": hint},
    )
    return provider, await _key_count(session, provider_id)


async def delete_provider(
    session: AsyncSession,
    provider_id: uuid.UUID,
    *,
    actor: AuditActor | str = AuditActor.ADMIN,
) -> None:
    provider = await _get_provider(session, provider_id)
    if await _key_count(session, provider_id) > 0:
        raise DrouteyError(ErrorCode.CONFLICT, "Provider has local keys and cannot be deleted.")
    name = provider.name
    await record_audit(
        session,
        actor,
        "provider.deleted",
        target_type="provider",
        target_id=provider.id,
        details={"name": name},
    )
    await session.delete(provider)
    await session.flush()


def _elapsed_ms(started: float) -> int:
    return max(0, int((clock.monotonic() - started) * 1000))


def _clip_message(message: str) -> str:
    return message[:MAX_MESSAGE_LENGTH]


def _model_count(body: bytes) -> int | None:
    try:
        parsed = json.loads(body)
    except (ValueError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    data = parsed.get("data")
    if not isinstance(data, list):
        return None
    return len(data)


async def test_provider(
    session: AsyncSession,
    provider_id: uuid.UUID,
    *,
    settings: Settings,
    http_client: httpx.AsyncClient,
) -> ConnectivityResult:
    """Check upstream connectivity via the adapter's model-list endpoint (API §3.4).

    Works even when the provider is disabled. Single request, no retries, 10 s timeout.
    The returned message never contains the credential or upstream body text.
    """
    provider = await _get_provider(session, provider_id)
    try:
        credential = _cipher(settings).decrypt(provider.credential_ciphertext)
    except CredentialDecryptionError:
        logger.error("credential decryption failed for provider %s", provider.id)
        raise DrouteyError(ErrorCode.INTERNAL_ERROR, "Internal error.") from None

    adapter_kind: Literal["openai", "anthropic"] = (
        "openai" if provider.kind == ProviderKind.OPENAI else "anthropic"
    )
    adapter = get_adapter(adapter_kind)
    url = adapter.upstream_url(provider.base_url, adapter.test_endpoint, "")
    headers = adapter.upstream_headers(credential, {})
    started = clock.monotonic()
    try:
        response = await http_client.get(url, headers=headers, timeout=CONNECTIVITY_TIMEOUT_SECONDS)
    except httpx.TimeoutException:
        return ConnectivityResult(
            ok=False,
            upstream_status=None,
            latency_ms=_elapsed_ms(started),
            message="Upstream request timed out.",
            model_count=None,
        )
    except httpx.HTTPError as exc:
        return ConnectivityResult(
            ok=False,
            upstream_status=None,
            latency_ms=_elapsed_ms(started),
            message=_clip_message(f"Upstream request failed ({type(exc).__name__})."),
            model_count=None,
        )

    latency_ms = _elapsed_ms(started)
    status_code = response.status_code
    if not response.is_success:
        return ConnectivityResult(
            ok=False,
            upstream_status=status_code,
            latency_ms=latency_ms,
            message=_clip_message(f"Upstream returned HTTP {status_code}."),
            model_count=None,
        )
    return ConnectivityResult(
        ok=True,
        upstream_status=status_code,
        latency_ms=latency_ms,
        message="Upstream connection successful.",
        model_count=_model_count(response.content),
    )
