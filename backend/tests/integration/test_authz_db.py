"""Integration tests for proxy authz against PostgreSQL (T-301)."""

import logging
from collections.abc import Awaitable
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import event, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from droutey.config import Settings
from droutey.db.models import KeyStatus, LocalKey, Provider, RouterSettings
from droutey.db.models import ProviderKind as ModelProviderKind
from droutey.errors import DrouteyError, ErrorCode
from droutey.proxy.authz import (
    AuthContext,
    KeyLimits,
    ProviderLimits,
    authenticate_and_authorize,
    load_auth_row,
)
from droutey.security.crypto import CredentialCipher, credential_hint
from droutey.security.keys import generate_local_key, hash_secret
from tests.conftest import FrozenClock
from tests.factories import make_key, make_provider


def _cipher(settings: Settings) -> CredentialCipher:
    return CredentialCipher(settings.encryption_key.get_secret_value())


async def _make_setup(
    session: AsyncSession,
    settings: Settings,
    *,
    kind: ModelProviderKind = ModelProviderKind.OPENAI,
    credential: str = "sk-upstream-secret-value",
    provider_overrides: dict[str, Any] | None = None,
    key_overrides: dict[str, Any] | None = None,
) -> tuple[LocalKey, Provider, str]:
    base_url = (
        "https://api.anthropic.com" if kind is ModelProviderKind.ANTHROPIC else "https://api.openai.com/v1"
    )
    provider_values: dict[str, Any] = {
        "kind": kind,
        "base_url": base_url,
        "credential_ciphertext": _cipher(settings).encrypt(credential),
        "credential_hint": credential_hint(credential),
    }
    provider_values.update(provider_overrides or {})
    provider = await make_provider(session, **provider_values)
    key, secret = await make_key(session, provider, **(key_overrides or {}))
    await session.commit()
    return key, provider, secret


async def _expect_error(
    coroutine: Awaitable[AuthContext],
) -> DrouteyError:
    with pytest.raises(DrouteyError) as exc_info:
        await coroutine
    return exc_info.value


# --- load_auth_row ---


async def test_load_auth_row_joins_key_provider_and_router(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
) -> None:
    key, provider, secret = await _make_setup(db_session, settings)

    row = await load_auth_row(db_session, hash_secret(secret))

    assert row is not None
    assert row.key.id == key.id
    assert row.key.name == key.name
    assert row.provider.id == provider.id
    assert row.provider.name == provider.name
    assert row.proxy_enabled is True
    row_repr = repr(row)
    assert key.key_hash not in row_repr
    assert provider.credential_ciphertext not in row_repr
    assert secret not in row_repr
    for part in (repr(row.key), repr(row.provider)):
        assert provider.credential_ciphertext not in part
        assert key.key_hash not in part

    unknown = await load_auth_row(db_session, hash_secret(generate_local_key()))
    assert unknown is None


async def test_load_auth_row_reads_router_state(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
) -> None:
    _, _, secret = await _make_setup(db_session, settings)
    await db_session.execute(update(RouterSettings).where(RouterSettings.id == 1).values(proxy_enabled=False))
    await db_session.commit()

    row = await load_auth_row(db_session, hash_secret(secret))

    assert row is not None
    assert row.proxy_enabled is False


async def test_load_auth_row_uses_exactly_one_select(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    settings: Settings,
    frozen_clock: FrozenClock,
) -> None:
    _, _, secret = await _make_setup(db_session, settings)
    statements: list[str] = []

    def _capture(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(db_engine.sync_engine, "before_cursor_execute", _capture)
    try:
        row = await load_auth_row(db_session, hash_secret(secret))
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", _capture)

    assert row is not None
    selects = [statement for statement in statements if statement.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1


async def test_load_auth_row_is_a_fresh_read_not_a_cache(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
) -> None:
    key, provider, secret = await _make_setup(db_session, settings)
    key_hash = hash_secret(secret)

    first = await load_auth_row(db_session, key_hash)
    assert first is not None
    assert first.provider.enabled is True

    await db_session.execute(update(Provider).where(Provider.id == provider.id).values(enabled=False))
    await db_session.commit()

    second = await load_auth_row(db_session, key_hash)
    assert second is not None
    assert second.provider.enabled is False
    assert first.key.id == key.id


# --- authenticate_and_authorize: success ---


async def test_authenticate_and_authorize_openai_success(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    key, provider, secret = await _make_setup(
        db_session,
        settings,
        provider_overrides={
            "daily_cost_limit": Decimal("5.000000"),
            "monthly_cost_limit": Decimal("20.000000"),
        },
        key_overrides={
            "allowed_models": ["gpt-4*"],
            "rpm_limit": 30,
            "max_concurrency": 2,
            "daily_request_limit": 1000,
            "daily_cost_limit": Decimal("1.500000"),
            "monthly_cost_limit": Decimal("10.000000"),
            "max_request_seconds": 120,
        },
    )
    caplog.set_level(logging.DEBUG)

    ctx = await authenticate_and_authorize(
        db_session,
        settings,
        {"authorization": f"Bearer {secret}"},
        "POST",
        "/v1/chat/completions",
        {"model": "gpt-4o", "stream": True},
    )

    assert ctx.key_id == key.id
    assert ctx.key_name == key.name
    assert ctx.provider_id == provider.id
    assert ctx.provider_kind == "openai"
    assert ctx.provider_base_url == "https://api.openai.com/v1"
    assert ctx.credential == "sk-upstream-secret-value"
    assert ctx.endpoint.name == "openai.chat_completions"
    assert ctx.model == "gpt-4o"
    assert ctx.stream is True
    assert ctx.allowed_models == ("gpt-4*",)
    assert ctx.limits == KeyLimits(
        rpm_limit=30,
        max_concurrency=2,
        daily_request_limit=1000,
        daily_cost_limit=Decimal("1.500000"),
        monthly_cost_limit=Decimal("10.000000"),
        max_request_seconds=120,
    )
    assert ctx.provider_limits == ProviderLimits(
        daily_cost_limit=Decimal("5.000000"),
        monthly_cost_limit=Decimal("20.000000"),
    )

    assert secret not in repr(ctx)
    assert "sk-upstream-secret-value" not in repr(ctx)
    assert "credential" not in repr(ctx)
    assert secret not in caplog.text
    assert "sk-upstream-secret-value" not in caplog.text
    assert provider.credential_ciphertext not in repr(ctx)


async def test_authenticate_and_authorize_anthropic_with_x_api_key(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
) -> None:
    key, provider, secret = await _make_setup(
        db_session,
        settings,
        kind=ModelProviderKind.ANTHROPIC,
        credential="sk-ant-upstream-secret",
        key_overrides={"allowed_models": ["claude-*"]},
    )

    ctx = await authenticate_and_authorize(
        db_session,
        settings,
        {"x-api-key": secret},
        "POST",
        "/v1/messages",
        {"model": "claude-3-5-sonnet"},
    )

    assert ctx.key_id == key.id
    assert ctx.provider_id == provider.id
    assert ctx.provider_kind == "anthropic"
    assert ctx.provider_base_url == "https://api.anthropic.com"
    assert ctx.credential == "sk-ant-upstream-secret"
    assert ctx.endpoint.name == "anthropic.messages"
    assert ctx.model == "claude-3-5-sonnet"
    assert ctx.stream is False


async def test_authenticate_and_authorize_both_headers_equal(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
) -> None:
    key, _, secret = await _make_setup(db_session, settings)

    ctx = await authenticate_and_authorize(
        db_session,
        settings,
        {"authorization": f"Bearer {secret}", "x-api-key": secret},
        "GET",
        "/v1/models",
        None,
    )

    assert ctx.key_id == key.id
    assert ctx.endpoint.name == "openai.models"
    assert ctx.model is None


# --- authenticate_and_authorize: rejections ---


async def test_unknown_key_is_invalid_api_key(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
) -> None:
    await _make_setup(db_session, settings)
    error = await _expect_error(
        authenticate_and_authorize(
            db_session,
            settings,
            {"authorization": f"Bearer {generate_local_key()}"},
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-4o"},
        )
    )
    assert error.code is ErrorCode.INVALID_API_KEY


async def test_header_mismatch_is_invalid_api_key(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
) -> None:
    _, _, secret = await _make_setup(db_session, settings)
    other = generate_local_key()
    error = await _expect_error(
        authenticate_and_authorize(
            db_session,
            settings,
            {"authorization": f"Bearer {secret}", "x-api-key": other},
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-4o"},
        )
    )
    assert error.code is ErrorCode.INVALID_API_KEY
    assert secret not in str(error)
    assert other not in str(error)


async def test_router_suspension_precedes_key_state(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
) -> None:
    _, _, secret = await _make_setup(
        db_session,
        settings,
        key_overrides={"status": KeyStatus.DISABLED},
    )
    await db_session.execute(update(RouterSettings).where(RouterSettings.id == 1).values(proxy_enabled=False))
    await db_session.commit()

    error = await _expect_error(
        authenticate_and_authorize(
            db_session,
            settings,
            {"authorization": f"Bearer {secret}"},
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-4o"},
        )
    )
    assert error.code is ErrorCode.ROUTER_SUSPENDED


async def test_revoked_key_precedes_router_suspension(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
) -> None:
    _, _, secret = await _make_setup(
        db_session,
        settings,
        key_overrides={"status": KeyStatus.REVOKED},
    )
    await db_session.execute(update(RouterSettings).where(RouterSettings.id == 1).values(proxy_enabled=False))
    await db_session.commit()

    error = await _expect_error(
        authenticate_and_authorize(
            db_session,
            settings,
            {"authorization": f"Bearer {secret}"},
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-4o"},
        )
    )
    assert error.code is ErrorCode.KEY_REVOKED


async def test_provider_disabled_and_key_disabled_states(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
) -> None:
    _, _, provider_secret = await _make_setup(
        db_session,
        settings,
        provider_overrides={"enabled": False},
        key_overrides={"status": KeyStatus.DISABLED},
    )
    error = await _expect_error(
        authenticate_and_authorize(
            db_session,
            settings,
            {"authorization": f"Bearer {provider_secret}"},
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-4o"},
        )
    )
    assert error.code is ErrorCode.PROVIDER_DISABLED

    _, _, key_secret = await _make_setup(
        db_session,
        settings,
        key_overrides={"status": KeyStatus.DISABLED},
    )
    error = await _expect_error(
        authenticate_and_authorize(
            db_session,
            settings,
            {"authorization": f"Bearer {key_secret}"},
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-4o"},
        )
    )
    assert error.code is ErrorCode.KEY_DISABLED


async def test_expiry_with_frozen_clock(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
) -> None:
    _, _, secret = await _make_setup(
        db_session,
        settings,
        key_overrides={"expires_at": frozen_clock.now + timedelta(seconds=30)},
    )
    headers = {"authorization": f"Bearer {secret}"}
    body = {"model": "gpt-4o"}

    ctx = await authenticate_and_authorize(
        db_session, settings, headers, "POST", "/v1/chat/completions", body
    )
    assert ctx.model == "gpt-4o"

    frozen_clock.advance(30)
    error = await _expect_error(
        authenticate_and_authorize(db_session, settings, headers, "POST", "/v1/chat/completions", body)
    )
    assert error.code is ErrorCode.KEY_EXPIRED


async def test_model_restrictions_and_endpoint_errors(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
) -> None:
    _, _, secret = await _make_setup(
        db_session,
        settings,
        key_overrides={"allowed_models": ["claude-*"]},
    )
    headers = {"authorization": f"Bearer {secret}"}

    error = await _expect_error(
        authenticate_and_authorize(
            db_session,
            settings,
            headers,
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-4o"},
        )
    )
    assert error.code is ErrorCode.MODEL_NOT_ALLOWED

    error = await _expect_error(
        authenticate_and_authorize(db_session, settings, headers, "POST", "/v1/messages", {"model": "x"})
    )
    assert error.code is ErrorCode.NOT_FOUND

    error = await _expect_error(
        authenticate_and_authorize(db_session, settings, headers, "GET", "/v1/chat/completions", None)
    )
    assert error.code is ErrorCode.METHOD_NOT_ALLOWED

    error = await _expect_error(
        authenticate_and_authorize(db_session, settings, headers, "POST", "/v1/chat/completions", {})
    )
    assert error.code is ErrorCode.INVALID_REQUEST


async def test_decryption_failure_logs_provider_id_and_returns_internal_error(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider = await make_provider(
        db_session,
        kind=ModelProviderKind.OPENAI,
        base_url="https://api.openai.com/v1",
        credential_ciphertext="not-a-valid-fernet-token-secret",
        credential_hint="…test",
    )
    _, secret = await make_key(db_session, provider)
    await db_session.commit()
    caplog.set_level(logging.DEBUG)

    error = await _expect_error(
        authenticate_and_authorize(
            db_session,
            settings,
            {"authorization": f"Bearer {secret}"},
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-4o"},
        )
    )

    assert error.code is ErrorCode.INTERNAL_ERROR
    assert "not-a-valid-fernet-token-secret" not in str(error)
    assert "not-a-valid-fernet-token-secret" not in caplog.text
    assert secret not in caplog.text
    assert f"credential decryption failed for provider {provider.id}" in caplog.text


async def test_authorization_is_checked_before_decryption(
    db_session: AsyncSession,
    settings: Settings,
    frozen_clock: FrozenClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider = await make_provider(
        db_session,
        kind=ModelProviderKind.OPENAI,
        base_url="https://api.openai.com/v1",
        credential_ciphertext="not-a-valid-fernet-token-secret",
        credential_hint="…test",
    )
    _, secret = await make_key(db_session, provider, status=KeyStatus.REVOKED)
    await db_session.commit()
    caplog.set_level(logging.DEBUG)

    error = await _expect_error(
        authenticate_and_authorize(
            db_session,
            settings,
            {"authorization": f"Bearer {secret}"},
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-4o"},
        )
    )

    assert error.code is ErrorCode.KEY_REVOKED
    assert "credential decryption failed" not in caplog.text
    assert secret not in caplog.text
