"""Unit tests for the proxy authorization hierarchy and header extraction (T-301)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast
from uuid import uuid4

import pytest
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.db.models import KeyStatus, LocalKey, Provider
from droutey.db.models import ProviderKind as ModelProviderKind
from droutey.db.queries.auth import AuthRow
from droutey.errors import DrouteyError, ErrorCode
from droutey.providers.anthropic import COUNT_TOKENS, MESSAGES, AnthropicAdapter
from droutey.providers.base import ProviderAdapter
from droutey.providers.openai import CHAT_COMPLETIONS, MODELS, OpenAIAdapter
from droutey.proxy.authz import (
    AuthContext,
    KeyLimits,
    ProviderLimits,
    authenticate_and_authorize,
    authorize,
    extract_key,
    load_auth_row,
)
from droutey.security.keys import generate_local_key
from tests.conftest import FrozenClock

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


def _provider(**overrides: Any) -> Provider:
    values: dict[str, Any] = {
        "id": uuid4(),
        "name": "openai-main",
        "kind": ModelProviderKind.OPENAI,
        "base_url": "https://api.openai.com/v1",
        "credential_ciphertext": "test-ciphertext",
        "credential_hint": "…test",
        "enabled": True,
        "daily_cost_limit": None,
        "monthly_cost_limit": None,
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(overrides)
    return Provider(**values)


def _key(provider: Provider, **overrides: Any) -> LocalKey:
    values: dict[str, Any] = {
        "id": uuid4(),
        "provider_id": provider.id,
        "name": "agent-key",
        "key_hash": "a" * 64,
        "key_prefix": "drt_12345678",
        "status": KeyStatus.ACTIVE,
        "allowed_models": [],
        "rpm_limit": None,
        "max_concurrency": None,
        "daily_request_limit": None,
        "daily_cost_limit": None,
        "monthly_cost_limit": None,
        "max_request_seconds": None,
        "expires_at": None,
        "created_at": NOW,
        "updated_at": NOW,
        "last_used_at": None,
        "revoked_at": None,
    }
    values.update(overrides)
    return LocalKey(**values)


def _row(
    *,
    key_overrides: dict[str, Any] | None = None,
    provider_overrides: dict[str, Any] | None = None,
    proxy_enabled: bool = True,
    credential: str | None = None,
) -> AuthRow:
    provider = _provider(**(provider_overrides or {}))
    key = _key(provider, **(key_overrides or {}))
    return AuthRow(
        key=key,
        provider=provider,
        proxy_enabled=proxy_enabled,
        credential=credential,
    )


def _adapter(name: str) -> ProviderAdapter:
    return OpenAIAdapter() if name == "openai" else AnthropicAdapter()


# --- header extraction (step 2) ---


def test_extract_key_missing_headers() -> None:
    for headers in (
        {},
        {"authorization": "Basic abc"},
        {"other": "value"},
        {"authorization": ""},
    ):
        with pytest.raises(DrouteyError) as exc_info:
            extract_key(headers)
        assert exc_info.value.code is ErrorCode.MISSING_API_KEY


def test_extract_key_accepts_bearer_and_x_api_key() -> None:
    key = generate_local_key()
    assert extract_key({"authorization": f"Bearer {key}"}) == key
    assert extract_key({"authorization": f"bearer {key}"}) == key
    assert extract_key({"x-api-key": key}) == key
    assert extract_key({"X-API-Key": key}) == key
    assert extract_key({"Authorization": f"Bearer {key}"}) == key


def test_extract_key_both_headers_same_is_accepted() -> None:
    key = generate_local_key()
    assert extract_key({"authorization": f"Bearer {key}", "x-api-key": key}) == key


def test_extract_key_rejects_mismatched_headers_without_echoing_keys() -> None:
    first = generate_local_key()
    second = generate_local_key()
    with pytest.raises(DrouteyError) as exc_info:
        extract_key({"authorization": f"Bearer {first}", "x-api-key": second})
    assert exc_info.value.code is ErrorCode.INVALID_API_KEY
    rendered = f"{exc_info.value} {exc_info.value.message!r} {exc_info.value!r}"
    assert first not in rendered
    assert second not in rendered


def test_extract_key_rejects_malformed_values() -> None:
    for headers in (
        {"authorization": "Bearer not-a-local-key"},
        {"x-api-key": "not-a-local-key"},
        {"x-api-key": ""},
        {"authorization": "Bearer "},
        {"authorization": f"Bearer {generate_local_key()} extra"},
    ):
        with pytest.raises(DrouteyError) as exc_info:
            extract_key(headers)
        assert exc_info.value.code is ErrorCode.INVALID_API_KEY


# --- authorization hierarchy (steps 3-4) ---


REJECTION_CASES: list[Any] = [
    pytest.param(
        "openai",
        {"proxy_enabled": False},
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.ROUTER_SUSPENDED,
        id="router_suspended",
    ),
    pytest.param(
        "openai",
        {"provider_overrides": {"enabled": False}},
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.PROVIDER_DISABLED,
        id="provider_disabled",
    ),
    pytest.param(
        "openai",
        {"key_overrides": {"status": KeyStatus.DISABLED}},
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.KEY_DISABLED,
        id="key_disabled",
    ),
    pytest.param(
        "openai",
        {"key_overrides": {"status": KeyStatus.REVOKED}},
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.KEY_REVOKED,
        id="key_revoked",
    ),
    pytest.param(
        "openai",
        {"key_overrides": {"expires_at": NOW - timedelta(seconds=1)}},
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.KEY_EXPIRED,
        id="key_expired",
    ),
    pytest.param(
        "openai",
        {"key_overrides": {"expires_at": NOW}},
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.KEY_EXPIRED,
        id="key_expired_at_exact_now",
    ),
    pytest.param(
        "openai",
        {},
        ("POST", "/v1/messages", {"model": "gpt-4o"}),
        ErrorCode.NOT_FOUND,
        id="not_found",
    ),
    pytest.param(
        "openai",
        {},
        ("GET", "/v1/chat/completions", None),
        ErrorCode.METHOD_NOT_ALLOWED,
        id="method_not_allowed_wrong_method",
    ),
    pytest.param(
        "openai",
        {},
        ("POST", "/v1/models", None),
        ErrorCode.METHOD_NOT_ALLOWED,
        id="method_not_allowed_known_path",
    ),
    pytest.param(
        "openai",
        {},
        ("POST", "/v1/chat/completions", None),
        ErrorCode.INVALID_REQUEST,
        id="invalid_request_body_none",
    ),
    pytest.param(
        "openai",
        {},
        ("POST", "/v1/chat/completions", {}),
        ErrorCode.INVALID_REQUEST,
        id="invalid_request_missing_model",
    ),
    pytest.param(
        "openai",
        {},
        ("POST", "/v1/chat/completions", {"model": ""}),
        ErrorCode.INVALID_REQUEST,
        id="invalid_request_empty_model",
    ),
    pytest.param(
        "openai",
        {},
        ("POST", "/v1/chat/completions", {"model": 123}),
        ErrorCode.INVALID_REQUEST,
        id="invalid_request_non_string_model",
    ),
    pytest.param(
        "openai",
        {"key_overrides": {"allowed_models": ["claude-*"]}},
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.MODEL_NOT_ALLOWED,
        id="model_not_allowed",
    ),
    # --- pairwise precedence ---
    pytest.param(
        "openai",
        {"proxy_enabled": False, "key_overrides": {"status": KeyStatus.DISABLED}},
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.ROUTER_SUSPENDED,
        id="precedence_router_suspended_over_key_disabled",
    ),
    pytest.param(
        "openai",
        {"proxy_enabled": False, "provider_overrides": {"enabled": False}},
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.ROUTER_SUSPENDED,
        id="precedence_router_suspended_over_provider_disabled",
    ),
    pytest.param(
        "openai",
        {
            "proxy_enabled": False,
            "provider_overrides": {"enabled": False},
            "key_overrides": {"status": KeyStatus.DISABLED},
        },
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.ROUTER_SUSPENDED,
        id="precedence_router_suspended_over_all",
    ),
    pytest.param(
        "openai",
        {"provider_overrides": {"enabled": False}, "key_overrides": {"status": KeyStatus.DISABLED}},
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.PROVIDER_DISABLED,
        id="precedence_provider_disabled_over_key_disabled",
    ),
    pytest.param(
        "openai",
        {"key_overrides": {"status": KeyStatus.DISABLED}},
        ("POST", "/v1/does-not-exist", None),
        ErrorCode.KEY_DISABLED,
        id="precedence_key_disabled_over_endpoint_lookup",
    ),
    pytest.param(
        "openai",
        {"proxy_enabled": False, "key_overrides": {"status": KeyStatus.REVOKED}},
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.KEY_REVOKED,
        id="precedence_key_revoked_over_router_suspended",
    ),
    pytest.param(
        "openai",
        {
            "key_overrides": {
                "status": KeyStatus.REVOKED,
                "expires_at": NOW - timedelta(seconds=1),
            }
        },
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.KEY_REVOKED,
        id="precedence_key_revoked_over_expired",
    ),
    pytest.param(
        "openai",
        {
            "proxy_enabled": False,
            "key_overrides": {"expires_at": NOW - timedelta(seconds=1)},
        },
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.KEY_EXPIRED,
        id="precedence_key_expired_over_router_suspended",
    ),
    pytest.param(
        "openai",
        {
            "provider_overrides": {"enabled": False},
            "key_overrides": {"expires_at": NOW - timedelta(seconds=1)},
        },
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.KEY_EXPIRED,
        id="precedence_key_expired_over_provider_disabled",
    ),
    pytest.param(
        "openai",
        {
            "key_overrides": {
                "expires_at": NOW - timedelta(seconds=1),
                "status": KeyStatus.DISABLED,
            }
        },
        ("POST", "/v1/chat/completions", {"model": "gpt-4o"}),
        ErrorCode.KEY_EXPIRED,
        id="precedence_key_expired_over_key_disabled",
    ),
    pytest.param(
        "openai",
        {"key_overrides": {"allowed_models": ["claude-*"]}},
        ("POST", "/v1/chat/completions", {}),
        ErrorCode.INVALID_REQUEST,
        id="precedence_invalid_request_over_model_not_allowed",
    ),
    pytest.param(
        "openai",
        {"key_overrides": {"allowed_models": ["claude-*"]}},
        ("GET", "/v1/chat/completions", None),
        ErrorCode.METHOD_NOT_ALLOWED,
        id="precedence_method_not_allowed_over_model_check",
    ),
    pytest.param(
        "openai",
        {"key_overrides": {"allowed_models": ["claude-*"]}},
        ("POST", "/v1/unknown", None),
        ErrorCode.NOT_FOUND,
        id="precedence_not_found_over_input_validation",
    ),
]


@pytest.mark.parametrize(
    ("adapter_name", "row_kwargs", "request_args", "expected_code"),
    REJECTION_CASES,
)
def test_authorize_hierarchy_rejections(
    adapter_name: str,
    row_kwargs: dict[str, Any],
    request_args: tuple[str, str, dict[str, Any] | None],
    expected_code: ErrorCode,
) -> None:
    row = _row(**row_kwargs)
    method, path, body = request_args
    with pytest.raises(DrouteyError) as exc_info:
        authorize(row, method, path, body, _adapter(adapter_name), NOW)
    assert exc_info.value.code is expected_code


@pytest.mark.parametrize(
    ("model", "allowed_models", "allowed"),
    [
        ("gpt-4o", [], True),
        ("gpt-4o", ["gpt-4*"], True),
        ("gpt-4o", ["gpt-4?"], True),
        ("gpt-4o", ["gpt-4o"], True),
        ("gpt-4o", ["*"], True),
        ("gpt-4o", ["claude-*", "gpt-4*"], True),
        ("gpt-4o", ["GPT-4*"], False),
        ("gpt-4oo", ["gpt-4?"], False),
        ("claude-3-5-sonnet", ["claude-*-sonnet"], True),
        ("claude-3-5-opus", ["claude-*-sonnet"], False),
        ("claude-3-5-sonnet", ["claude-3-5-sonnet"], True),
        ("claude-3-5-sonnet-20241022", ["claude-3-5-sonnet"], False),
    ],
)
def test_authorize_glob_model_matching(model: str, allowed_models: list[str], allowed: bool) -> None:
    row = _row(key_overrides={"allowed_models": allowed_models})
    if allowed:
        ctx = authorize(
            row,
            "POST",
            "/v1/chat/completions",
            {"model": model},
            OpenAIAdapter(),
            NOW,
        )
        assert ctx.model == model
        assert ctx.allowed_models == tuple(allowed_models)
    else:
        with pytest.raises(DrouteyError) as exc_info:
            authorize(
                row,
                "POST",
                "/v1/chat/completions",
                {"model": model},
                OpenAIAdapter(),
                NOW,
            )
        assert exc_info.value.code is ErrorCode.MODEL_NOT_ALLOWED


def test_authorize_success_builds_auth_context() -> None:
    row = _row(
        key_overrides={
            "name": "agent-key",
            "allowed_models": ["gpt-4*", "gpt-4o-mini"],
            "rpm_limit": 30,
            "max_concurrency": 2,
            "daily_request_limit": 1000,
            "daily_cost_limit": Decimal("1.500000"),
            "monthly_cost_limit": Decimal("10.000000"),
            "max_request_seconds": 120,
        },
        provider_overrides={
            "name": "openai-main",
            "daily_cost_limit": Decimal("5.000000"),
            "monthly_cost_limit": Decimal("20.000000"),
        },
        credential="sk-upstream-super-secret",
    )
    adapter = OpenAIAdapter()
    ctx = authorize(
        row,
        "POST",
        "/v1/chat/completions",
        {"model": "gpt-4o", "stream": True},
        adapter,
        NOW,
    )
    assert isinstance(ctx, AuthContext)
    assert ctx.key_id == row.key.id
    assert ctx.key_name == "agent-key"
    assert ctx.provider_id == row.provider.id
    assert ctx.provider_kind == "openai"
    assert ctx.provider_base_url == "https://api.openai.com/v1"
    assert ctx.credential == "sk-upstream-super-secret"
    assert ctx.endpoint == CHAT_COMPLETIONS
    assert ctx.model == "gpt-4o"
    assert ctx.stream is True
    assert ctx.allowed_models == ("gpt-4*", "gpt-4o-mini")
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


def test_authorize_anthropic_endpoint_and_non_streamable() -> None:
    row = _row(
        provider_overrides={
            "kind": ModelProviderKind.ANTHROPIC,
            "name": "anthropic-main",
            "base_url": "https://api.anthropic.com",
        },
    )
    adapter = AnthropicAdapter()
    ctx = authorize(
        row,
        "POST",
        "/v1/messages",
        {"model": "claude-3-5-sonnet", "stream": True},
        adapter,
        NOW,
    )
    assert ctx.provider_kind == "anthropic"
    assert ctx.endpoint == MESSAGES
    assert ctx.stream is True

    count_ctx = authorize(
        row,
        "POST",
        "/v1/messages/count_tokens",
        {"model": "claude-3-5-sonnet", "stream": True},
        adapter,
        NOW,
    )
    assert count_ctx.endpoint == COUNT_TOKENS
    assert count_ctx.stream is False


def test_authorize_model_list_ignores_body_and_stream() -> None:
    row = _row(key_overrides={"allowed_models": ["gpt-4*"]})
    ctx = authorize(row, "GET", "/v1/models", None, OpenAIAdapter(), NOW)
    assert ctx.endpoint == MODELS
    assert ctx.model is None
    assert ctx.stream is False
    assert ctx.allowed_models == ("gpt-4*",)


def test_authorize_stream_requires_exact_true() -> None:
    row = _row()
    for body in (
        {"model": "gpt-4o", "stream": "true"},
        {"model": "gpt-4o", "stream": 1},
        {"model": "gpt-4o", "stream": False},
        {"model": "gpt-4o"},
    ):
        ctx = authorize(row, "POST", "/v1/chat/completions", body, OpenAIAdapter(), NOW)
        assert ctx.stream is False


def test_authorize_expiry_uses_patched_clock(frozen_clock: FrozenClock) -> None:
    row = _row(key_overrides={"expires_at": frozen_clock.now + timedelta(seconds=60)})
    adapter = OpenAIAdapter()
    body = {"model": "gpt-4o"}

    authorize(row, "POST", "/v1/chat/completions", body, adapter, clock.utcnow())

    frozen_clock.advance(59)
    authorize(row, "POST", "/v1/chat/completions", body, adapter, clock.utcnow())

    frozen_clock.advance(1)
    with pytest.raises(DrouteyError) as exc_info:
        authorize(row, "POST", "/v1/chat/completions", body, adapter, clock.utcnow())
    assert exc_info.value.code is ErrorCode.KEY_EXPIRED


def test_auth_context_and_auth_row_repr_redact_secrets() -> None:
    row = _row(credential="sk-plaintext-secret")
    ctx = authorize(
        row,
        "POST",
        "/v1/chat/completions",
        {"model": "gpt-4o"},
        OpenAIAdapter(),
        NOW,
    )
    ctx_repr = repr(ctx)
    assert "sk-plaintext-secret" not in ctx_repr
    assert "credential=" not in ctx_repr
    assert row.key.key_hash not in ctx_repr
    assert row.provider.credential_ciphertext not in ctx_repr
    assert "AuthContext(" in ctx_repr

    row_repr = repr(row)
    assert "sk-plaintext-secret" not in row_repr
    assert row.key.key_hash not in row_repr
    assert row.provider.credential_ciphertext not in row_repr
    assert "KeyLimits(" in repr(ctx.limits)
    assert "ProviderLimits(" in repr(ctx.provider_limits)


# --- authentication helpers: fail before DB, fail closed ---


class _ExplodingSession:
    def __init__(self) -> None:
        self.called = False

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        self.called = True
        raise AssertionError("database must not be queried")


@pytest.mark.parametrize(
    ("headers", "expected_code"),
    [
        ({}, ErrorCode.MISSING_API_KEY),
        ({"authorization": "Bearer not-a-local-key"}, ErrorCode.INVALID_API_KEY),
        ({"x-api-key": "drt_short"}, ErrorCode.INVALID_API_KEY),
        (
            {"authorization": f"Bearer {generate_local_key()}", "x-api-key": generate_local_key()},
            ErrorCode.INVALID_API_KEY,
        ),
    ],
)
async def test_non_drt_key_never_hits_database(
    headers: dict[str, str], expected_code: ErrorCode, settings: Any
) -> None:
    session = _ExplodingSession()
    with pytest.raises(DrouteyError) as exc_info:
        await authenticate_and_authorize(
            cast(AsyncSession, session),
            settings,
            headers,
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-4o"},
        )
    assert exc_info.value.code is expected_code
    assert session.called is False


async def test_valid_key_with_failing_database_fails_closed(settings: Any) -> None:
    session = _ExplodingSession()
    with pytest.raises(DrouteyError) as exc_info:
        await authenticate_and_authorize(
            cast(AsyncSession, session),
            settings,
            {"authorization": f"Bearer {generate_local_key()}"},
            "POST",
            "/v1/chat/completions",
            {"model": "gpt-4o"},
        )
    assert exc_info.value.code is ErrorCode.SERVICE_UNAVAILABLE
    assert session.called is True


class _FailingSession:
    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise SQLAlchemyError("database exploded with SELECT secret detail")


async def test_load_auth_row_maps_db_errors_to_service_unavailable() -> None:
    with pytest.raises(DrouteyError) as exc_info:
        await load_auth_row(cast(AsyncSession, _FailingSession()), "a" * 64)
    assert exc_info.value.code is ErrorCode.SERVICE_UNAVAILABLE
    assert "database exploded" not in str(exc_info.value)
    assert "SELECT" not in str(exc_info.value)
