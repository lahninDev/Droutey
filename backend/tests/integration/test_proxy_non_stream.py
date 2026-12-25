"""Integration tests for the proxy route and non-streaming forwarding (T-304, ARCHITECTURE §4, §7)."""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

import droutey.proxy.forwarder as forwarder_module
from droutey.config import Settings
from droutey.db.models import (
    KeyStatus,
    LocalKey,
    Provider,
    RequestLog,
    RouterSettings,
    UsageCounter,
    UsagePeriod,
)
from droutey.db.models import ProviderKind as ModelProviderKind
from droutey.errors import ErrorCode
from droutey.main import create_app
from droutey.proxy.accounting import Outcome
from droutey.security.crypto import CredentialCipher, credential_hint
from tests.conftest import FrozenClock, make_settings
from tests.factories import make_key, make_price, make_provider
from tests.fakes.upstream import FakeUpstream

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
OPENAI_CREDENTIAL = "sk-upstream-secret-value-openai-x9Qz"
ANTHROPIC_CREDENTIAL = "sk-ant-upstream-secret-value-anthropic-7Kp2"


def _fixture(kind: str, name: str) -> bytes:
    return (FIXTURES / kind / name).read_bytes()


@dataclass
class ProxyEnv:
    app: FastAPI
    client: httpx.AsyncClient
    upstream: FakeUpstream
    settings: Settings
    db_session: AsyncSession
    frozen_clock: FrozenClock


@pytest.fixture
def settings() -> Settings:
    return make_settings(max_request_bytes=1024)


@pytest.fixture
async def proxy_env(
    settings: Settings,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> AsyncIterator[ProxyEnv]:
    upstream = FakeUpstream()
    upstream_client = httpx.AsyncClient(transport=upstream.transport())
    app = create_app(settings, http_client=upstream_client)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                yield ProxyEnv(
                    app=app,
                    client=client,
                    upstream=upstream,
                    settings=settings,
                    db_session=db_session,
                    frozen_clock=frozen_clock,
                )
    finally:
        await upstream_client.aclose()


async def _setup(
    session: AsyncSession,
    settings: Settings,
    *,
    kind: ModelProviderKind = ModelProviderKind.OPENAI,
    credential: str | None = None,
    provider_overrides: dict[str, Any] | None = None,
    key_overrides: dict[str, Any] | None = None,
) -> tuple[Provider, LocalKey, str]:
    actual_credential = credential or (
        ANTHROPIC_CREDENTIAL if kind is ModelProviderKind.ANTHROPIC else OPENAI_CREDENTIAL
    )
    cipher = CredentialCipher(settings.encryption_key.get_secret_value())
    base_url = (
        "https://api.anthropic.com" if kind is ModelProviderKind.ANTHROPIC else "https://api.openai.com/v1"
    )
    provider_values: dict[str, Any] = {
        "kind": kind,
        "base_url": base_url,
        "credential_ciphertext": cipher.encrypt(actual_credential),
        "credential_hint": credential_hint(actual_credential),
    }
    provider_values.update(provider_overrides or {})
    provider = await make_provider(session, **provider_values)
    key, secret = await make_key(session, provider, **(key_overrides or {}))
    await session.commit()
    return provider, key, secret


def _auth_headers(secret: str, *, anthropic: bool = False) -> dict[str, str]:
    if anthropic:
        return {"x-api-key": secret}
    return {"authorization": f"Bearer {secret}"}


async def _wait_for_log(session: AsyncSession, request_id_header: str) -> RequestLog:
    request_id = uuid.UUID(request_id_header)
    deadline = time.monotonic() + 2.0
    statement = (
        select(RequestLog).where(RequestLog.id == request_id).execution_options(populate_existing=True)
    )
    while True:
        log = await session.scalar(statement)
        if log is not None:
            return log
        if time.monotonic() >= deadline:
            raise AssertionError(f"request log {request_id} was not written")
        await asyncio.sleep(0.01)


async def _wait_for_registry(env: ProxyEnv, count: int = 1) -> None:
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        if len(env.app.state.registry.snapshot()) >= count:
            return
        await asyncio.sleep(0.005)
    raise AssertionError("request did not register in the in-flight registry")


async def _wait_for_upstream_call(env: ProxyEnv, count: int = 1) -> None:
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        if env.upstream.call_count >= count:
            return
        await asyncio.sleep(0.005)
    raise AssertionError("upstream request was not observed")


async def _counters(session: AsyncSession) -> list[UsageCounter]:
    result = await session.scalars(select(UsageCounter).execution_options(populate_existing=True))
    return list(result.all())


# --- happy paths ---


async def test_openai_non_stream_happy_path(
    proxy_env: ProxyEnv,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    provider, key, secret = await _setup(
        proxy_env.db_session,
        proxy_env.settings,
        key_overrides={"allowed_models": ["gpt-4o*"]},
    )
    await make_price(
        proxy_env.db_session,
        provider,
        model_pattern="gpt-4o",
        input_per_mtok=Decimal("1"),
        output_per_mtok=Decimal("2"),
    )
    await proxy_env.db_session.commit()
    response_body = _fixture("openai", "non_stream.json")
    proxy_env.upstream.body = response_body
    proxy_env.upstream.headers = {
        "content-type": "application/json",
        "x-request-id": "req_upstream_1",
        "x-ratelimit-remaining-requests": "99",
        "set-cookie": "upstream=secret",
    }
    request_body = b'{"model":"gpt-4o","messages":[{"role":"user","content":"hi"}],"temperature":0.2}'
    response = await proxy_env.client.post(
        "/v1/chat/completions",
        content=request_body,
        headers={
            **_auth_headers(secret),
            "content-type": "application/json",
            "accept": "application/json",
            "cookie": "admin=not-forwarded",
            "openai-organization": "org-not-forwarded",
        },
    )

    assert response.status_code == 200
    assert response.content == response_body
    assert response.headers["content-type"] == "application/json"
    assert response.headers["x-request-id"] == "req_upstream_1"
    assert response.headers["x-ratelimit-remaining-requests"] == "99"
    assert "set-cookie" not in response.headers
    assert "x-droutey-error" not in response.headers
    request_id = response.headers["x-droutey-request-id"]
    assert uuid.UUID(request_id)
    assert secret not in response.text
    assert OPENAI_CREDENTIAL not in response.text

    assert proxy_env.upstream.call_count == 1
    upstream_request = proxy_env.upstream.last_request
    assert upstream_request is not None
    assert upstream_request.method == "POST"
    assert str(upstream_request.url) == "https://api.openai.com/v1/chat/completions"
    assert upstream_request.headers["authorization"] == f"Bearer {OPENAI_CREDENTIAL}"
    assert upstream_request.headers["accept"] == "application/json"
    assert upstream_request.headers["accept-encoding"] == "identity"
    assert upstream_request.headers["user-agent"].startswith("droutey/")
    assert "cookie" not in upstream_request.headers
    assert "openai-organization" not in upstream_request.headers
    assert upstream_request.content == request_body

    log = await _wait_for_log(proxy_env.db_session, request_id)
    assert log.id == uuid.UUID(request_id)
    assert log.started_at == proxy_env.frozen_clock.now
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.client_ip == "127.0.0.1"
    assert log.endpoint == "openai.chat_completions"
    assert log.model == "gpt-4o"
    assert log.stream is False
    assert log.outcome == Outcome.SUCCESS.value
    assert log.error_code is None
    assert log.http_status == 200
    assert log.upstream_status == 200
    assert log.duration_ms == 0
    assert log.ttfb_ms is None
    assert log.input_tokens == 8
    assert log.output_tokens == 9
    assert log.cache_read_tokens == 4
    assert log.cache_write_tokens == 0
    assert log.usage_complete is True
    assert log.estimated_cost == Decimal("0.000030")

    counters = {counter.period: counter for counter in await _counters(proxy_env.db_session)}
    assert set(counters) == {UsagePeriod.DAY, UsagePeriod.MONTH}
    for counter in counters.values():
        assert counter.requests == 1
        assert counter.input_tokens == 8
        assert counter.output_tokens == 9
        assert counter.cache_read_tokens == 4
        assert counter.estimated_cost == Decimal("0.000030")
    await proxy_env.db_session.refresh(key)
    assert key.last_used_at == proxy_env.frozen_clock.now
    assert secret not in caplog.text
    assert OPENAI_CREDENTIAL not in caplog.text


async def test_anthropic_non_stream_happy_path(
    proxy_env: ProxyEnv,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    provider, key, secret = await _setup(
        proxy_env.db_session,
        proxy_env.settings,
        kind=ModelProviderKind.ANTHROPIC,
    )
    response_body = _fixture("anthropic", "non_stream.json")
    proxy_env.upstream.body = response_body
    proxy_env.upstream.headers = {"content-type": "application/json"}
    request_body = (
        b'{"model":"claude-sonnet-4-5","max_tokens":16,"messages":[{"role":"user","content":"hi"}]}'
    )
    response = await proxy_env.client.post(
        "/v1/messages",
        content=request_body,
        headers={
            **_auth_headers(secret, anthropic=True),
            "content-type": "application/json",
            "anthropic-beta": "beta-1",
        },
    )

    assert response.status_code == 200
    assert response.content == response_body
    assert "x-droutey-error" not in response.headers
    request_id = response.headers["x-droutey-request-id"]
    assert uuid.UUID(request_id)
    assert secret not in response.text
    assert ANTHROPIC_CREDENTIAL not in response.text

    assert proxy_env.upstream.call_count == 1
    upstream_request = proxy_env.upstream.last_request
    assert upstream_request is not None
    assert upstream_request.method == "POST"
    assert str(upstream_request.url) == "https://api.anthropic.com/v1/messages"
    assert upstream_request.headers["x-api-key"] == ANTHROPIC_CREDENTIAL
    assert upstream_request.headers["anthropic-version"] == "2023-06-01"
    assert upstream_request.headers["anthropic-beta"] == "beta-1"
    assert upstream_request.headers["accept-encoding"] == "identity"
    assert upstream_request.headers["user-agent"].startswith("droutey/")
    assert upstream_request.content == request_body

    log = await _wait_for_log(proxy_env.db_session, request_id)
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.endpoint == "anthropic.messages"
    assert log.model == "claude-sonnet-4-5"
    assert log.stream is False
    assert log.outcome == Outcome.SUCCESS.value
    assert log.error_code is None
    assert log.http_status == 200
    assert log.upstream_status == 200
    assert log.input_tokens == 12
    assert log.output_tokens == 7
    assert log.cache_read_tokens == 56
    assert log.cache_write_tokens == 34
    assert log.usage_complete is True
    assert log.ttfb_ms is None
    assert secret not in caplog.text
    assert ANTHROPIC_CREDENTIAL not in caplog.text


async def test_stream_requested_but_non_sse_is_non_stream_passthrough(proxy_env: ProxyEnv) -> None:
    provider, key, secret = await _setup(proxy_env.db_session, proxy_env.settings)
    response_body = _fixture("openai", "non_stream.json")
    proxy_env.upstream.body = response_body
    proxy_env.upstream.headers = {"content-type": "application/json"}
    response = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o", "stream": True},
        headers=_auth_headers(secret),
    )

    assert response.status_code == 200
    assert response.content == response_body
    assert "x-droutey-error" not in response.headers
    upstream_request = proxy_env.upstream.last_request
    assert upstream_request is not None
    sent = json.loads(upstream_request.content)
    assert sent["stream"] is True
    assert sent["stream_options"] == {"include_usage": True}
    log = await _wait_for_log(proxy_env.db_session, response.headers["x-droutey-request-id"])
    assert log.outcome == Outcome.SUCCESS.value
    assert log.stream is True
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id


# --- upstream failures and passthrough ---


@pytest.mark.parametrize("status", [400, 429, 500])
async def test_upstream_error_passthrough_verbatim(proxy_env: ProxyEnv, status: int) -> None:
    provider, key, secret = await _setup(proxy_env.db_session, proxy_env.settings)
    error_body = _fixture("openai", "error.json")
    proxy_env.upstream.status_code = status
    proxy_env.upstream.body = error_body
    proxy_env.upstream.headers = {
        "content-type": "application/json",
        "retry-after": "7",
        "x-request-id": f"req_{status}",
        "set-cookie": "upstream=secret",
    }
    response = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o"},
        headers=_auth_headers(secret),
    )

    assert response.status_code == status
    assert response.content == error_body
    assert response.headers["retry-after"] == "7"
    assert response.headers["x-request-id"] == f"req_{status}"
    assert "set-cookie" not in response.headers
    assert "x-droutey-error" not in response.headers
    request_id = response.headers["x-droutey-request-id"]
    assert uuid.UUID(request_id)
    assert proxy_env.upstream.call_count == 1

    log = await _wait_for_log(proxy_env.db_session, request_id)
    assert log.outcome == Outcome.UPSTREAM_ERROR.value
    assert log.error_code is None
    assert log.http_status == status
    assert log.upstream_status == status
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.input_tokens is None
    assert log.output_tokens is None
    assert log.usage_complete is False


async def test_upstream_error_body_is_capped_at_one_mib(proxy_env: ProxyEnv) -> None:
    _, key, secret = await _setup(proxy_env.db_session, proxy_env.settings)
    big_body = b"e" * (1024 * 1024 + 500)
    proxy_env.upstream.status_code = 500
    proxy_env.upstream.body = big_body
    proxy_env.upstream.headers = {"content-type": "text/plain"}

    response = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o"},
        headers=_auth_headers(secret),
    )

    assert response.status_code == 500
    assert len(response.content) == 1024 * 1024
    assert response.content == b"e" * (1024 * 1024)
    log = await _wait_for_log(proxy_env.db_session, response.headers["x-droutey-request-id"])
    assert log.outcome == Outcome.UPSTREAM_ERROR.value
    assert log.upstream_status == 500
    assert log.local_key_id == key.id


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("connection refused"),
        httpx.RemoteProtocolError("unexpected EOF"),
    ],
)
async def test_upstream_unreachable_returns_502(proxy_env: ProxyEnv, error: Exception) -> None:
    provider, key, secret = await _setup(proxy_env.db_session, proxy_env.settings)
    proxy_env.upstream.error = error
    response = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o"},
        headers=_auth_headers(secret),
    )

    assert response.status_code == 502
    assert response.headers["x-droutey-error"] == "upstream_unreachable"
    body = response.json()
    assert body["error"]["code"] == "upstream_unreachable"
    assert body["error"]["type"] == "server_error"
    assert body["error"]["param"] is None
    assert body["error"]["message"]
    request_id = response.headers["x-droutey-request-id"]
    assert uuid.UUID(request_id)
    assert proxy_env.upstream.call_count == 1

    log = await _wait_for_log(proxy_env.db_session, request_id)
    assert log.outcome == Outcome.UPSTREAM_UNREACHABLE.value
    assert log.error_code == "upstream_unreachable"
    assert log.http_status == 502
    assert log.upstream_status is None
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.input_tokens is None


async def test_upstream_timeout_returns_504_in_anthropic_shape(proxy_env: ProxyEnv) -> None:
    provider, key, secret = await _setup(
        proxy_env.db_session,
        proxy_env.settings,
        kind=ModelProviderKind.ANTHROPIC,
    )
    proxy_env.upstream.error = httpx.ReadTimeout("upstream slow")
    response = await proxy_env.client.post(
        "/v1/messages",
        json={"model": "claude-sonnet-4-5", "max_tokens": 8},
        headers=_auth_headers(secret, anthropic=True),
    )

    assert response.status_code == 504
    assert response.headers["x-droutey-error"] == "upstream_timeout"
    body = response.json()
    assert body["type"] == "error"
    assert body["error"]["type"] == "api_error"
    assert "upstream_timeout" in body["error"]["message"]
    request_id = response.headers["x-droutey-request-id"]
    assert uuid.UUID(request_id)
    assert proxy_env.upstream.call_count == 1

    log = await _wait_for_log(proxy_env.db_session, request_id)
    assert log.outcome == Outcome.UPSTREAM_TIMEOUT.value
    assert log.error_code == "upstream_timeout"
    assert log.http_status == 504
    assert log.upstream_status is None
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id


class _FastTimeoutAsyncio:
    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)

    def timeout(self, delay: float) -> Any:
        return asyncio.timeout(0.01)


async def test_deadline_exceeded_returns_504(
    proxy_env: ProxyEnv,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider, key, secret = await _setup(
        proxy_env.db_session,
        proxy_env.settings,
        key_overrides={"max_request_seconds": 1},
    )
    proxy_env.upstream.body = _fixture("openai", "non_stream.json")
    proxy_env.upstream.delay = 0.05
    monkeypatch.setattr(forwarder_module, "asyncio", _FastTimeoutAsyncio())
    response = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o"},
        headers=_auth_headers(secret),
    )

    assert response.status_code == 504
    assert response.headers["x-droutey-error"] == "deadline_exceeded"
    body = response.json()
    assert body["error"]["code"] == "deadline_exceeded"
    assert body["error"]["type"] == "server_error"
    request_id = response.headers["x-droutey-request-id"]
    assert uuid.UUID(request_id)
    assert proxy_env.upstream.call_count == 1

    log = await _wait_for_log(proxy_env.db_session, request_id)
    assert log.outcome == Outcome.DEADLINE_EXCEEDED.value
    assert log.error_code == "deadline_exceeded"
    assert log.http_status == 504
    assert log.upstream_status is None
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id


# --- request validation (step 1) ---


async def test_request_too_large_by_content_length_header(
    proxy_env: ProxyEnv,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    too_big = proxy_env.settings.max_request_bytes + 1
    response = await proxy_env.client.post(
        "/v1/chat/completions",
        content=b"{}",
        headers={"content-type": "application/json", "content-length": str(too_big)},
    )

    assert response.status_code == 413
    assert response.headers["x-droutey-error"] == "request_too_large"
    body = response.json()
    assert body["error"]["code"] == "request_too_large"
    assert body["error"]["type"] == "invalid_request_error"
    request_id = response.headers["x-droutey-request-id"]
    assert uuid.UUID(request_id)
    assert proxy_env.upstream.call_count == 0

    log = await _wait_for_log(proxy_env.db_session, request_id)
    assert log.outcome == Outcome.REJECTED.value
    assert log.error_code == "request_too_large"
    assert log.http_status == 413
    assert log.local_key_id is None
    assert log.provider_id is None
    assert log.endpoint is None
    assert log.model is None
    assert await _counters(proxy_env.db_session) == []
    assert "Invalid API key" not in caplog.text


async def test_request_too_large_by_streamed_size(proxy_env: ProxyEnv) -> None:
    async def oversized() -> AsyncIterator[bytes]:
        yield b"{"
        for _ in range(20):
            yield b"a" * 100

    request = proxy_env.client.build_request(
        "POST",
        "/v1/chat/completions",
        content=oversized(),
        headers={"content-type": "application/json"},
    )
    response = await proxy_env.client.send(request)

    assert response.status_code == 413
    assert response.headers["x-droutey-error"] == "request_too_large"
    body = response.json()
    assert body["error"]["code"] == "request_too_large"
    request_id = response.headers["x-droutey-request-id"]
    assert uuid.UUID(request_id)
    assert proxy_env.upstream.call_count == 0

    log = await _wait_for_log(proxy_env.db_session, request_id)
    assert log.outcome == Outcome.REJECTED.value
    assert log.error_code == "request_too_large"
    assert log.http_status == 413
    assert log.local_key_id is None


@pytest.mark.parametrize("raw", [b"not json", b"[]", b'"string"', b""])
async def test_invalid_json_body_returns_400(proxy_env: ProxyEnv, raw: bytes) -> None:
    response = await proxy_env.client.post(
        "/v1/chat/completions",
        content=raw,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 400
    assert response.headers["x-droutey-error"] == "invalid_request"
    body = response.json()
    assert body["error"]["code"] == "invalid_request"
    assert body["error"]["type"] == "invalid_request_error"
    request_id = response.headers["x-droutey-request-id"]
    assert uuid.UUID(request_id)
    assert proxy_env.upstream.call_count == 0

    log = await _wait_for_log(proxy_env.db_session, request_id)
    assert log.outcome == Outcome.REJECTED.value
    assert log.error_code == "invalid_request"
    assert log.http_status == 400
    assert log.local_key_id is None
    assert log.provider_id is None
    assert await _counters(proxy_env.db_session) == []


# --- native error shapes ---


async def test_error_shapes_by_path_and_provider_kind(proxy_env: ProxyEnv) -> None:
    response = await proxy_env.client.post(
        "/v1/messages",
        json={"model": "claude-sonnet-4-5"},
        headers={},
    )
    assert response.status_code == 401
    assert response.headers["x-droutey-error"] == "missing_api_key"
    body = response.json()
    assert body["type"] == "error"
    assert body["error"]["type"] == "authentication_error"
    assert "missing_api_key" in body["error"]["message"]
    log = await _wait_for_log(proxy_env.db_session, response.headers["x-droutey-request-id"])
    assert log.outcome == Outcome.REJECTED.value
    assert log.error_code == "missing_api_key"
    assert log.http_status == 401
    assert log.local_key_id is None
    assert log.provider_id is None

    response = await proxy_env.client.get("/v1/models")
    assert response.status_code == 401
    assert response.headers["x-droutey-error"] == "missing_api_key"
    body = response.json()
    assert body["error"]["code"] == "missing_api_key"
    assert body["error"]["type"] == "authentication_error"
    assert body["error"]["param"] is None

    provider, key, secret = await _setup(
        proxy_env.db_session,
        proxy_env.settings,
        kind=ModelProviderKind.ANTHROPIC,
        key_overrides={"status": KeyStatus.DISABLED},
    )
    response = await proxy_env.client.get("/v1/models", headers=_auth_headers(secret, anthropic=True))
    assert response.status_code == 403
    assert response.headers["x-droutey-error"] == "key_disabled"
    body = response.json()
    assert body["type"] == "error"
    assert body["error"]["type"] == "permission_error"
    assert "key_disabled" in body["error"]["message"]
    log = await _wait_for_log(proxy_env.db_session, response.headers["x-droutey-request-id"])
    assert log.outcome == Outcome.REJECTED.value
    assert log.error_code == "key_disabled"
    assert log.http_status == 403
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id


async def test_invalid_key_format_rejected_without_upstream_call(proxy_env: ProxyEnv) -> None:
    response = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o"},
        headers={"authorization": "Bearer not-a-local-key"},
    )
    assert response.status_code == 401
    assert response.headers["x-droutey-error"] == "invalid_api_key"
    body = response.json()
    assert body["error"]["code"] == "invalid_api_key"
    assert body["error"]["type"] == "authentication_error"
    assert proxy_env.upstream.call_count == 0
    log = await _wait_for_log(proxy_env.db_session, response.headers["x-droutey-request-id"])
    assert log.outcome == Outcome.REJECTED.value
    assert log.error_code == "invalid_api_key"
    assert log.http_status == 401
    assert log.local_key_id is None
    assert log.provider_id is None


# --- abort race ---


async def test_kill_switch_during_slow_non_stream_request_aborts(proxy_env: ProxyEnv) -> None:
    provider, key, secret = await _setup(
        proxy_env.db_session,
        proxy_env.settings,
        key_overrides={"max_concurrency": 1},
    )
    gate = asyncio.Event()
    proxy_env.upstream.gate = gate
    proxy_env.upstream.body = _fixture("openai", "non_stream.json")

    task = asyncio.create_task(
        proxy_env.client.post(
            "/v1/chat/completions",
            json={"model": "gpt-4o"},
            headers=_auth_headers(secret),
        )
    )
    await _wait_for_registry(proxy_env)
    await _wait_for_upstream_call(proxy_env)

    await proxy_env.db_session.execute(
        update(RouterSettings).where(RouterSettings.id == 1).values(proxy_enabled=False)
    )
    await proxy_env.db_session.commit()
    aborted = proxy_env.app.state.registry.abort_all(ErrorCode.ROUTER_SUSPENDED)
    assert aborted == 1

    response = await task
    assert response.status_code == 403
    assert response.headers["x-droutey-error"] == "router_suspended"
    body = response.json()
    assert body["error"]["code"] == "router_suspended"
    assert body["error"]["type"] == "permission_error"
    request_id = response.headers["x-droutey-request-id"]
    assert uuid.UUID(request_id)
    log = await _wait_for_log(proxy_env.db_session, request_id)
    assert log.outcome == Outcome.ABORTED.value
    assert log.error_code == "router_suspended"
    assert log.http_status == 403
    assert log.upstream_status is None
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert proxy_env.upstream.call_count == 1
    assert proxy_env.app.state.registry.snapshot() == []

    second = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o"},
        headers=_auth_headers(secret),
    )
    assert second.status_code == 403
    assert second.headers["x-droutey-error"] == "router_suspended"
    assert proxy_env.upstream.call_count == 1

    await proxy_env.db_session.execute(
        update(RouterSettings).where(RouterSettings.id == 1).values(proxy_enabled=True)
    )
    await proxy_env.db_session.commit()
    gate.set()
    third = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o"},
        headers=_auth_headers(secret),
    )
    assert third.status_code == 200
    assert proxy_env.upstream.call_count == 2


# --- limits ---


async def test_rate_limit_enforced(proxy_env: ProxyEnv) -> None:
    provider, key, secret = await _setup(
        proxy_env.db_session,
        proxy_env.settings,
        key_overrides={"rpm_limit": 1},
    )
    proxy_env.upstream.body = _fixture("openai", "non_stream.json")

    first = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o"},
        headers=_auth_headers(secret),
    )
    assert first.status_code == 200
    second = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o"},
        headers=_auth_headers(secret),
    )

    assert second.status_code == 429
    assert second.headers["retry-after"] == "60"
    assert second.headers["x-droutey-error"] == "rate_limited"
    body = second.json()
    assert body["error"]["code"] == "rate_limited"
    assert body["error"]["type"] == "rate_limit_error"
    assert proxy_env.upstream.call_count == 1
    log = await _wait_for_log(proxy_env.db_session, second.headers["x-droutey-request-id"])
    assert log.outcome == Outcome.REJECTED.value
    assert log.error_code == "rate_limited"
    assert log.http_status == 429
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.upstream_status is None
    counters = await _counters(proxy_env.db_session)
    assert len(counters) == 2
    assert all(counter.requests == 1 for counter in counters)


async def test_concurrency_limit_enforced_and_released(proxy_env: ProxyEnv) -> None:
    provider, key, secret = await _setup(
        proxy_env.db_session,
        proxy_env.settings,
        key_overrides={"max_concurrency": 1},
    )
    gate = asyncio.Event()
    proxy_env.upstream.gate = gate
    proxy_env.upstream.body = _fixture("openai", "non_stream.json")

    first_task = asyncio.create_task(
        proxy_env.client.post(
            "/v1/chat/completions",
            json={"model": "gpt-4o"},
            headers=_auth_headers(secret),
        )
    )
    await _wait_for_registry(proxy_env)
    await _wait_for_upstream_call(proxy_env)

    second = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o"},
        headers=_auth_headers(secret),
    )
    assert second.status_code == 429
    assert second.headers["retry-after"] == "1"
    assert second.headers["x-droutey-error"] == "concurrency_limited"
    body = second.json()
    assert body["error"]["code"] == "concurrency_limited"
    assert body["error"]["type"] == "rate_limit_error"
    assert proxy_env.upstream.call_count == 1
    second_log = await _wait_for_log(proxy_env.db_session, second.headers["x-droutey-request-id"])
    assert second_log.outcome == Outcome.REJECTED.value
    assert second_log.error_code == "concurrency_limited"
    assert second_log.http_status == 429
    assert second_log.local_key_id == key.id
    assert second_log.provider_id == provider.id

    gate.set()
    first = await first_task
    assert first.status_code == 200

    third = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o"},
        headers=_auth_headers(secret),
    )
    assert third.status_code == 200
    assert proxy_env.upstream.call_count == 2


async def test_budget_limit_enforced_by_route(proxy_env: ProxyEnv) -> None:
    provider, key, secret = await _setup(
        proxy_env.db_session,
        proxy_env.settings,
        key_overrides={"daily_request_limit": 1},
    )
    today = proxy_env.frozen_clock.now.astimezone(UTC).date()
    proxy_env.db_session.add(
        UsageCounter(
            local_key_id=key.id,
            period=UsagePeriod.DAY,
            period_start=today,
            requests=1,
            input_tokens=0,
            output_tokens=0,
            cache_read_tokens=0,
            cache_write_tokens=0,
            estimated_cost=Decimal("0"),
        )
    )
    await proxy_env.db_session.commit()

    response = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o"},
        headers=_auth_headers(secret),
    )
    assert response.status_code == 403
    assert response.headers["x-droutey-error"] == "budget_exceeded"
    body = response.json()
    assert body["error"]["code"] == "budget_exceeded"
    assert body["error"]["type"] == "permission_error"
    assert proxy_env.upstream.call_count == 0
    log = await _wait_for_log(proxy_env.db_session, response.headers["x-droutey-request-id"])
    assert log.outcome == Outcome.REJECTED.value
    assert log.error_code == "budget_exceeded"
    assert log.http_status == 403
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id


# --- session lifecycle and model lists ---


async def test_authz_session_closed_before_upstream_call(proxy_env: ProxyEnv) -> None:
    _, key, secret = await _setup(proxy_env.db_session, proxy_env.settings)
    gate = asyncio.Event()
    proxy_env.upstream.gate = gate
    proxy_env.upstream.body = _fixture("openai", "non_stream.json")
    engine = proxy_env.app.state.engine
    baseline_checked_out = engine.pool.checkedout()

    task = asyncio.create_task(
        proxy_env.client.post(
            "/v1/chat/completions",
            json={"model": "gpt-4o"},
            headers=_auth_headers(secret),
        )
    )
    await _wait_for_upstream_call(proxy_env)
    assert engine.pool.checkedout() == baseline_checked_out
    gate.set()
    response = await task
    assert response.status_code == 200
    log = await _wait_for_log(proxy_env.db_session, response.headers["x-droutey-request-id"])
    assert log.local_key_id == key.id


async def test_openai_model_list_filtering_and_query_forwarded(proxy_env: ProxyEnv) -> None:
    provider, key, secret = await _setup(
        proxy_env.db_session,
        proxy_env.settings,
        key_overrides={"allowed_models": ["gpt-4o*"]},
    )
    proxy_env.upstream.body = _fixture("openai", "models.json")
    proxy_env.upstream.headers = {"content-type": "application/json"}
    response = await proxy_env.client.get(
        "/v1/models?limit=2&after=gpt-4o",
        headers=_auth_headers(secret),
    )

    assert response.status_code == 200
    body = response.json()
    assert [entry["id"] for entry in body["data"]] == [
        "gpt-4o",
        "gpt-4o-mini",
        "gpt-4o-2024-08-06",
    ]
    assert body["object"] == "list"
    assert body["has_more"] is False
    assert body["first_id"] == "gpt-4o"
    assert body["last_id"] == "whisper-1"
    assert "x-droutey-error" not in response.headers
    upstream_request = proxy_env.upstream.last_request
    assert upstream_request is not None
    assert upstream_request.method == "GET"
    assert str(upstream_request.url) == "https://api.openai.com/v1/models?limit=2&after=gpt-4o"

    log = await _wait_for_log(proxy_env.db_session, response.headers["x-droutey-request-id"])
    assert log.outcome == Outcome.SUCCESS.value
    assert log.endpoint == "openai.models"
    assert log.model is None
    assert log.stream is False
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.upstream_status == 200
    assert await _counters(proxy_env.db_session) == []


async def test_overlong_model_is_bounded_so_the_request_is_still_logged(
    proxy_env: ProxyEnv,
) -> None:
    """A client-supplied model longer than request_logs.model (VARCHAR 128) must not silently drop
    the usage record: it is forwarded, served, and logged with the model truncated to 128 chars."""
    _provider, _key, secret = await _setup(
        proxy_env.db_session,
        proxy_env.settings,
        key_overrides={"allowed_models": ["gpt-4o*"]},
    )
    await proxy_env.db_session.commit()
    proxy_env.upstream.body = _fixture("openai", "non_stream.json")
    proxy_env.upstream.headers = {"content-type": "application/json"}

    long_model = "gpt-4o-" + "a" * 200  # 207 chars, > 128
    response = await proxy_env.client.post(
        "/v1/chat/completions",
        json={"model": long_model, "messages": [{"role": "user", "content": "hi"}]},
        headers=_auth_headers(secret),
    )

    assert response.status_code == 200  # forwarded and served
    log = await _wait_for_log(proxy_env.db_session, response.headers["x-droutey-request-id"])
    assert log.outcome == Outcome.SUCCESS.value
    assert log.model == long_model[:128]
    assert len(log.model or "") == 128
