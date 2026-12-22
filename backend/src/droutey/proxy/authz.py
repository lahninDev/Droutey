"""Proxy authentication and authorization (docs/ARCHITECTURE.md §4.2-§4.3).

Every request performs one fresh database read of key, provider and router settings (ADR-003).
The authorization hierarchy itself is pure so it can be unit-tested without a database.
Decrypted upstream credentials only ever live in ``AuthContext.credential``; neither it nor any
other secret appears in error messages or ``repr()`` output.
"""

import fnmatch
import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.config import Settings
from droutey.errors import DrouteyError, ErrorCode
from droutey.models import (
    KeyStatus,
    LocalKey,
    Provider,
    RouterSettings,
)
from droutey.models import ProviderKind as ModelProviderKind
from droutey.providers.base import EndpointSpec, ProviderAdapter, ProviderKind
from droutey.providers.registry import get_adapter
from droutey.security.crypto import CredentialCipher, CredentialDecryptionError
from droutey.security.keys import hash_secret, looks_like_local_key

logger = logging.getLogger(__name__)

_MISSING_API_KEY_MESSAGE: Final = "Missing API key."
_INVALID_API_KEY_MESSAGE: Final = "Invalid API key."
_SERVICE_UNAVAILABLE_MESSAGE: Final = "Service temporarily unavailable."


@dataclass(frozen=True, slots=True)
class KeyLimits:
    """Per-key limits carried in ``AuthContext`` (ARCHITECTURE §4.3)."""

    rpm_limit: int | None
    max_concurrency: int | None
    daily_request_limit: int | None
    daily_cost_limit: Decimal | None
    monthly_cost_limit: Decimal | None
    max_request_seconds: int | None

    def __repr__(self) -> str:
        return (
            f"KeyLimits(rpm_limit={self.rpm_limit!r}, max_concurrency={self.max_concurrency!r}, "
            f"daily_request_limit={self.daily_request_limit!r}, daily_cost_limit={self.daily_cost_limit!r}, "
            f"monthly_cost_limit={self.monthly_cost_limit!r}, "
            f"max_request_seconds={self.max_request_seconds!r})"
        )


@dataclass(frozen=True, slots=True)
class ProviderLimits:
    """Per-provider limits carried in ``AuthContext`` (ARCHITECTURE §4.3)."""

    daily_cost_limit: Decimal | None
    monthly_cost_limit: Decimal | None

    def __repr__(self) -> str:
        return (
            f"ProviderLimits(daily_cost_limit={self.daily_cost_limit!r}, "
            f"monthly_cost_limit={self.monthly_cost_limit!r})"
        )


@dataclass(frozen=True, slots=True)
class AuthContext:
    """Output of proxy authentication and authorization (ARCHITECTURE §4.3)."""

    key_id: uuid.UUID
    key_name: str
    provider_id: uuid.UUID
    provider_kind: ProviderKind
    provider_base_url: str
    credential: str
    endpoint: EndpointSpec
    model: str | None
    stream: bool
    allowed_models: tuple[str, ...]
    limits: KeyLimits
    provider_limits: ProviderLimits

    def __repr__(self) -> str:
        # credential is deliberately omitted (SECURITY §2, §9).
        return (
            f"AuthContext(key_id={self.key_id!r}, key_name={self.key_name!r}, "
            f"provider_id={self.provider_id!r}, provider_kind={self.provider_kind!r}, "
            f"provider_base_url={self.provider_base_url!r}, endpoint={self.endpoint.name!r}, "
            f"model={self.model!r}, stream={self.stream!r}, allowed_models={self.allowed_models!r}, "
            f"limits={self.limits!r}, provider_limits={self.provider_limits!r})"
        )


@dataclass(frozen=True, slots=True)
class KeyRow:
    """The local-key columns authorization needs (plain values, no ORM identity map; T-902)."""

    id: uuid.UUID
    provider_id: uuid.UUID
    name: str
    status: KeyStatus
    allowed_models: list[str]
    rpm_limit: int | None
    max_concurrency: int | None
    daily_request_limit: int | None
    daily_cost_limit: Decimal | None
    monthly_cost_limit: Decimal | None
    max_request_seconds: int | None
    expires_at: datetime | None


@dataclass(frozen=True, slots=True)
class ProviderRow:
    """The provider columns authorization and forwarding need. The ciphertext never appears in repr."""

    id: uuid.UUID
    name: str
    kind: ModelProviderKind | str
    base_url: str
    enabled: bool
    daily_cost_limit: Decimal | None
    monthly_cost_limit: Decimal | None
    credential_ciphertext: str = field(repr=False)


_KEY_COLUMNS: Final = tuple(f.name for f in fields(KeyRow))
_PROVIDER_COLUMNS: Final = tuple(f.name for f in fields(ProviderRow))


@dataclass(frozen=True, slots=True)
class AuthRow:
    """The single joined row loaded for a local key (key, provider, router switch)."""

    key: KeyRow | LocalKey
    provider: ProviderRow | Provider
    proxy_enabled: bool
    credential: str | None = None

    def __repr__(self) -> str:
        # Never include key_hash, credential_ciphertext or decrypted credentials.
        return (
            f"AuthRow(key_id={self.key.id!r}, key_name={self.key.name!r}, "
            f"provider_id={self.provider.id!r}, provider_name={self.provider.name!r}, "
            f"proxy_enabled={self.proxy_enabled!r})"
        )


class AuthRowLike(Protocol):
    """Structural shape accepted by ``authorize`` (``AuthRow`` or a lightweight stand-in)."""

    @property
    def key(self) -> KeyRow | LocalKey: ...

    @property
    def provider(self) -> ProviderRow | Provider: ...

    @property
    def proxy_enabled(self) -> bool: ...


def _header_value(headers: Mapping[str, str], name: str) -> str | None:
    lowered = name.lower()
    for header_name, value in headers.items():
        if header_name.lower() == lowered:
            return value
    return None


def extract_key(headers: Mapping[str, str]) -> str:
    """Extract and validate the local key from request headers (ARCHITECTURE §4.2 step 2).

    Accepts ``Authorization: Bearer drt_…`` and ``x-api-key: drt_…``. Missing → ``missing_api_key``;
    mismatched headers, a malformed value or a value not shaped like a local key → ``invalid_api_key``.
    """
    authorization = _header_value(headers, "authorization")
    x_api_key = _header_value(headers, "x-api-key")

    bearer: str | None = None
    if authorization is not None:
        candidate = authorization.strip()
        parts = candidate.split(None, 1)
        if parts and parts[0].lower() == "bearer":
            bearer = parts[1].strip() if len(parts) == 2 else ""

    api_key = x_api_key.strip() if x_api_key is not None else None

    if bearer is not None and api_key is not None:
        if bearer != api_key:
            raise DrouteyError(ErrorCode.INVALID_API_KEY, _INVALID_API_KEY_MESSAGE)
        raw_key = bearer
    elif bearer is not None:
        raw_key = bearer
    elif api_key is not None:
        raw_key = api_key
    else:
        raise DrouteyError(ErrorCode.MISSING_API_KEY, _MISSING_API_KEY_MESSAGE)

    if not looks_like_local_key(raw_key):
        raise DrouteyError(ErrorCode.INVALID_API_KEY, _INVALID_API_KEY_MESSAGE)
    return raw_key


async def load_auth_row(session: AsyncSession, key_hash: str) -> AuthRow | None:
    """Load key, provider and router state in one fresh SQL query (ARCHITECTURE §4.2 step 3).

    Any database failure fails closed as ``service_unavailable``.
    """
    keys = LocalKey.__table__.c
    providers = Provider.__table__.c
    router = RouterSettings.__table__.c
    # Core select of plain columns: no ORM entity loading (about 2x cheaper per request, T-902).
    statement = (
        select(
            *(keys[name].label(f"k_{name}") for name in _KEY_COLUMNS),
            *(providers[name].label(f"p_{name}") for name in _PROVIDER_COLUMNS),
            router.proxy_enabled,
        )
        .select_from(LocalKey.__table__)
        .join(Provider.__table__, providers.id == keys.provider_id)
        .join(RouterSettings.__table__, router.id == 1)
        .where(keys.key_hash == key_hash)
    )
    try:
        result = await session.execute(statement)
        row = result.first()
    except Exception as exc:
        logger.warning(
            "authorization database lookup failed",
            extra={"error_type": type(exc).__name__},
        )
        raise DrouteyError(ErrorCode.SERVICE_UNAVAILABLE, _SERVICE_UNAVAILABLE_MESSAGE) from None
    if row is None:
        return None
    values = row._mapping
    key = KeyRow(**{name: values[f"k_{name}"] for name in _KEY_COLUMNS})
    provider = ProviderRow(**{name: values[f"p_{name}"] for name in _PROVIDER_COLUMNS})
    return AuthRow(key=key, provider=provider, proxy_enabled=bool(values["proxy_enabled"]))


def _provider_kind(provider: ProviderRow | Provider) -> ProviderKind:
    kind = provider.kind
    value = kind.value if isinstance(kind, ModelProviderKind) else str(kind)
    if value == "openai":
        return "openai"
    if value == "anthropic":
        return "anthropic"
    raise DrouteyError(ErrorCode.INTERNAL_ERROR, "Internal error.")


def _row_parts(
    row: AuthRowLike | tuple[LocalKey, Provider, bool],
) -> tuple[KeyRow | LocalKey, ProviderRow | Provider, bool, str]:
    if isinstance(row, tuple):
        tuple_key, tuple_provider, tuple_enabled = row
        return tuple_key, tuple_provider, bool(tuple_enabled), ""
    key = row.key
    provider = row.provider
    proxy_enabled = bool(row.proxy_enabled)
    raw_credential = getattr(row, "credential", "")
    credential = raw_credential if isinstance(raw_credential, str) else ""
    return key, provider, proxy_enabled, credential


def authorize(
    row: AuthRowLike | tuple[LocalKey, Provider, bool],
    method: str,
    path: str,
    body: Mapping[str, Any] | None,
    adapter: ProviderAdapter,
    now: datetime,
) -> AuthContext:
    """Apply the authorization hierarchy (ARCHITECTURE §4.2 steps 3-4) as a pure function."""
    key, provider, proxy_enabled, credential = _row_parts(row)

    if key.status == KeyStatus.REVOKED:
        raise DrouteyError(ErrorCode.KEY_REVOKED, "This key has been revoked.")
    if key.expires_at is not None and key.expires_at <= now:
        raise DrouteyError(ErrorCode.KEY_EXPIRED, "This key has expired.")
    if not proxy_enabled:
        raise DrouteyError(ErrorCode.ROUTER_SUSPENDED, "The proxy is suspended.")
    if not provider.enabled:
        raise DrouteyError(ErrorCode.PROVIDER_DISABLED, "This key's provider is disabled.")
    if key.status == KeyStatus.DISABLED:
        raise DrouteyError(ErrorCode.KEY_DISABLED, "This key is disabled.")

    endpoint = adapter.resolve_endpoint(method, path)
    if endpoint is None:
        if adapter.path_exists(path):
            raise DrouteyError(ErrorCode.METHOD_NOT_ALLOWED, "Method not allowed.")
        raise DrouteyError(ErrorCode.NOT_FOUND, "Endpoint not found.")

    raw_model: Any = body.get("model") if isinstance(body, Mapping) else None
    model: str | None = None
    if endpoint.requires_model:
        if not isinstance(raw_model, str) or raw_model == "":
            raise DrouteyError(
                ErrorCode.INVALID_REQUEST,
                "Request body must include a non-empty string 'model'.",
            )
        model = raw_model

    allowed_models = tuple(key.allowed_models or ())
    if (
        allowed_models
        and model is not None
        and not any(fnmatch.fnmatchcase(model, pattern) for pattern in allowed_models)
    ):
        raise DrouteyError(ErrorCode.MODEL_NOT_ALLOWED, "This model is not allowed for this key.")

    stream = bool(endpoint.streamable and isinstance(body, Mapping) and body.get("stream") is True)

    return AuthContext(
        key_id=key.id,
        key_name=key.name,
        provider_id=provider.id,
        provider_kind=_provider_kind(provider),
        provider_base_url=provider.base_url,
        credential=credential,
        endpoint=endpoint,
        model=model,
        stream=stream,
        allowed_models=allowed_models,
        limits=KeyLimits(
            rpm_limit=key.rpm_limit,
            max_concurrency=key.max_concurrency,
            daily_request_limit=key.daily_request_limit,
            daily_cost_limit=key.daily_cost_limit,
            monthly_cost_limit=key.monthly_cost_limit,
            max_request_seconds=key.max_request_seconds,
        ),
        provider_limits=ProviderLimits(
            daily_cost_limit=provider.daily_cost_limit,
            monthly_cost_limit=provider.monthly_cost_limit,
        ),
    )


async def authenticate_and_authorize(
    session: AsyncSession,
    settings: Settings,
    headers: Mapping[str, str],
    method: str,
    path: str,
    body: Mapping[str, Any] | None,
) -> AuthContext:
    """Authenticate the local key and authorize the request (ARCHITECTURE §4.2 steps 2-4)."""
    raw_key = extract_key(headers)
    key_hash = hash_secret(raw_key)
    row = await load_auth_row(session, key_hash)
    if row is None:
        raise DrouteyError(ErrorCode.INVALID_API_KEY, _INVALID_API_KEY_MESSAGE)

    adapter = get_adapter(_provider_kind(row.provider))
    ctx = authorize(row, method, path, body, adapter, clock.utcnow())

    cipher = CredentialCipher(settings.encryption_key.get_secret_value())
    try:
        credential = cipher.decrypt(row.provider.credential_ciphertext)
    except CredentialDecryptionError:
        logger.error("credential decryption failed for provider %s", row.provider.id)
        raise DrouteyError(ErrorCode.INTERNAL_ERROR, "Internal error.") from None
    return replace(ctx, credential=credential)
