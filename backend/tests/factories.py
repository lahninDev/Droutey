"""Row factories for integration tests: insert rows directly, flush, return them."""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.db.models import KeyStatus, LocalKey, ModelPrice, Provider, ProviderKind, RequestLog
from droutey.security.keys import generate_local_key, hash_secret, key_prefix


async def make_provider(session: AsyncSession, **overrides: Any) -> Provider:
    now = clock.utcnow()
    kind = ProviderKind(overrides.get("kind", ProviderKind.OPENAI))
    default_base_url = (
        "https://api.anthropic.com" if kind is ProviderKind.ANTHROPIC else "https://api.openai.com/v1"
    )
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "name": f"provider-{uuid.uuid4().hex[:8]}",
        "kind": kind,
        "base_url": default_base_url,
        "credential_ciphertext": "test-upstream-credential-ciphertext",
        "credential_hint": "…test",
        "enabled": True,
        "daily_cost_limit": None,
        "monthly_cost_limit": None,
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    provider = Provider(**values)
    session.add(provider)
    await session.flush()
    return provider


async def make_key(session: AsyncSession, provider: Provider, **overrides: Any) -> tuple[LocalKey, str]:
    secret = generate_local_key()
    now = clock.utcnow()
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "provider_id": provider.id,
        "name": f"key-{uuid.uuid4().hex[:8]}",
        "key_hash": hash_secret(secret),
        "key_prefix": key_prefix(secret),
        "status": KeyStatus.ACTIVE,
        "allowed_models": [],
        "rpm_limit": None,
        "max_concurrency": None,
        "daily_request_limit": None,
        "daily_cost_limit": None,
        "monthly_cost_limit": None,
        "max_request_seconds": None,
        "expires_at": None,
        "created_at": now,
        "updated_at": now,
        "last_used_at": None,
        "revoked_at": None,
    }
    values.update(overrides)
    key = LocalKey(**values)
    session.add(key)
    await session.flush()
    return key, secret


async def make_price(session: AsyncSession, provider: Provider, **overrides: Any) -> ModelPrice:
    now = clock.utcnow()
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "provider_id": provider.id,
        "model_pattern": f"model-{uuid.uuid4().hex[:8]}",
        "input_per_mtok": Decimal("1.000000"),
        "output_per_mtok": Decimal("2.000000"),
        "cache_read_per_mtok": None,
        "cache_write_per_mtok": None,
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    price = ModelPrice(**values)
    session.add(price)
    await session.flush()
    return price


async def make_request_log(session: AsyncSession, **overrides: Any) -> RequestLog:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "started_at": clock.utcnow(),
        "local_key_id": None,
        "provider_id": None,
        "client_ip": None,
        "endpoint": None,
        "model": None,
        "stream": False,
        "outcome": "success",
        "error_code": None,
        "http_status": None,
        "upstream_status": None,
        "duration_ms": None,
        "ttfb_ms": None,
        "input_tokens": None,
        "output_tokens": None,
        "cache_read_tokens": None,
        "cache_write_tokens": None,
        "usage_complete": False,
        "estimated_cost": None,
    }
    values.update(overrides)
    log = RequestLog(**values)
    session.add(log)
    await session.flush()
    return log
