"""SDK compatibility tests against a live in-process Uvicorn server (T-306, ARCHITECTURE §7)."""

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

import anthropic
import openai
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from droutey.db.models import (
    KeyStatus,
    LocalKey,
    Provider,
    RequestLog,
)
from droutey.db.models import ProviderKind as ModelProviderKind
from droutey.proxy.accounting import Outcome
from droutey.security.crypto import CredentialCipher, credential_hint
from tests.conftest import LiveServer
from tests.factories import make_key, make_provider

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
OPENAI_CREDENTIAL = "sk-upstream-secret-value-sdk-openai-9Qz"
ANTHROPIC_CREDENTIAL = "sk-ant-upstream-secret-value-sdk-anthropic-7Kp2"
UNKNOWN_LOCAL_KEY = "drt_" + "a" * 43

_MODEL = "gpt-4o"
_MESSAGES = [{"role": "user", "content": "hi"}]


def _fixture(kind: str, name: str) -> bytes:
    return (FIXTURES / kind / name).read_bytes()


def _split_bytes(data: bytes, size: int) -> list[bytes]:
    return [data[index : index + size] for index in range(0, len(data), size)]


async def _setup(
    live_server: LiveServer,
    *,
    kind: ModelProviderKind = ModelProviderKind.OPENAI,
    key_overrides: dict[str, Any] | None = None,
) -> tuple[Provider, LocalKey, str]:
    credential = ANTHROPIC_CREDENTIAL if kind is ModelProviderKind.ANTHROPIC else OPENAI_CREDENTIAL
    cipher = CredentialCipher(live_server.settings.encryption_key.get_secret_value())
    base_url = (
        "https://api.anthropic.com" if kind is ModelProviderKind.ANTHROPIC else "https://api.openai.com/v1"
    )
    provider = await make_provider(
        live_server.db_session,
        kind=kind,
        base_url=base_url,
        credential_ciphertext=cipher.encrypt(credential),
        credential_hint=credential_hint(credential),
    )
    key, secret = await make_key(live_server.db_session, provider, **(key_overrides or {}))
    await live_server.db_session.commit()
    return provider, key, secret


def _openai_client(live_server: LiveServer, secret: str, *, max_retries: int = 2) -> openai.AsyncOpenAI:
    return openai.AsyncOpenAI(
        api_key=secret,
        base_url=f"{live_server.base_url}/v1",
        max_retries=max_retries,
    )


def _anthropic_client(
    live_server: LiveServer,
    secret: str,
    *,
    max_retries: int = 2,
) -> anthropic.AsyncAnthropic:
    return anthropic.AsyncAnthropic(
        api_key=secret,
        base_url=live_server.base_url,
        max_retries=max_retries,
    )


async def _wait_for_logs(session: AsyncSession, count: int = 1) -> list[RequestLog]:
    deadline = time.monotonic() + 2.0
    statement = select(RequestLog).execution_options(populate_existing=True)
    while True:
        logs = list((await session.scalars(statement)).all())
        if len(logs) >= count:
            return logs
        if time.monotonic() >= deadline:
            raise AssertionError(f"expected {count} request logs, got {len(logs)}")
        await asyncio.sleep(0.01)


def _serve_json(live_server: LiveServer, kind: str, fixture: str) -> None:
    live_server.upstream.body = _fixture(kind, fixture)
    live_server.upstream.headers = {"content-type": "application/json"}


def _serve_sse(live_server: LiveServer, kind: str, fixture: str, chunk_size: int) -> None:
    raw = _fixture(kind, fixture)
    live_server.upstream.headers = {"content-type": "text/event-stream"}
    live_server.upstream.chunks = _split_bytes(raw, chunk_size)


def _assert_no_secrets(
    caplog: pytest.LogCaptureFixture,
    *values: str,
) -> None:
    for value in values:
        assert value not in caplog.text


# --- OpenAI SDK ---


async def test_openai_sdk_non_stream(
    live_server: LiveServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    provider, key, secret = await _setup(live_server)
    _serve_json(live_server, "openai", "non_stream.json")

    async with _openai_client(live_server, secret) as client:
        completion = await client.chat.completions.create(model=_MODEL, messages=_MESSAGES)

    assert completion.id == "chatcmpl-9x0NonStream"
    assert completion.model == "gpt-4o-mini-2024-07-18"
    assert completion.choices[0].message.content == "Hello! How can I help you today?"
    assert completion.usage is not None
    assert completion.usage.prompt_tokens == 12
    assert completion.usage.completion_tokens == 9
    serialized = completion.model_dump_json()
    assert secret not in serialized
    assert OPENAI_CREDENTIAL not in serialized

    assert live_server.request_paths == ["/v1/chat/completions"]
    assert live_server.upstream.call_count == 1
    upstream_request = live_server.upstream.last_request
    assert upstream_request is not None
    assert str(upstream_request.url) == "https://api.openai.com/v1/chat/completions"
    assert upstream_request.headers["authorization"] == f"Bearer {OPENAI_CREDENTIAL}"
    assert secret not in upstream_request.headers.get("authorization", "")
    sent = json.loads(upstream_request.content)
    assert sent["model"] == _MODEL
    assert sent["messages"] == _MESSAGES

    log = (await _wait_for_logs(live_server.db_session))[0]
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.endpoint == "openai.chat_completions"
    assert log.model == _MODEL
    assert log.stream is False
    assert log.outcome == Outcome.SUCCESS.value
    assert log.error_code is None
    assert log.http_status == 200
    assert log.upstream_status == 200
    assert log.input_tokens == 8
    assert log.output_tokens == 9
    assert log.cache_read_tokens == 4
    assert log.usage_complete is True
    _assert_no_secrets(caplog, secret, OPENAI_CREDENTIAL)


async def test_openai_sdk_stream(
    live_server: LiveServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    provider, key, secret = await _setup(live_server)
    _serve_sse(live_server, "openai", "stream_with_usage.txt", 23)

    chunks = []
    async with _openai_client(live_server, secret) as client:
        stream = await client.chat.completions.create(
            model=_MODEL,
            messages=_MESSAGES,
            stream=True,
        )
        async for chunk in stream:
            chunks.append(chunk)

    assert chunks
    assert all(chunk.choices for chunk in chunks)
    content = "".join(
        choice.delta.content or "" for chunk in chunks for choice in chunk.choices if choice.delta.content
    )
    assert content == "Hello!"
    assert all(chunk.id == "chatcmpl-9x1Stream" for chunk in chunks)
    serialized = "".join(chunk.model_dump_json() for chunk in chunks)
    assert secret not in serialized
    assert OPENAI_CREDENTIAL not in serialized

    assert live_server.request_paths == ["/v1/chat/completions"]
    assert live_server.upstream.call_count == 1
    upstream_request = live_server.upstream.last_request
    assert upstream_request is not None
    assert upstream_request.headers["authorization"] == f"Bearer {OPENAI_CREDENTIAL}"
    sent = json.loads(upstream_request.content)
    assert sent["stream"] is True
    assert sent["stream_options"] == {"include_usage": True}

    log = (await _wait_for_logs(live_server.db_session))[0]
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.endpoint == "openai.chat_completions"
    assert log.model == _MODEL
    assert log.stream is True
    assert log.outcome == Outcome.SUCCESS.value
    assert log.error_code is None
    assert log.http_status == 200
    assert log.upstream_status == 200
    assert log.ttfb_ms is not None
    assert log.input_tokens == 8
    assert log.output_tokens == 9
    assert log.cache_read_tokens == 4
    assert log.usage_complete is True
    _assert_no_secrets(caplog, secret, OPENAI_CREDENTIAL)


async def test_openai_sdk_models_list(
    live_server: LiveServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _, key, secret = await _setup(
        live_server,
        key_overrides={"allowed_models": ["gpt-4o*"]},
    )
    _serve_json(live_server, "openai", "models.json")

    async with _openai_client(live_server, secret) as client:
        models = await client.models.list()

    assert [model.id for model in models.data] == [
        "gpt-4o",
        "gpt-4o-mini",
        "gpt-4o-2024-08-06",
    ]
    serialized = models.model_dump_json()
    assert secret not in serialized
    assert OPENAI_CREDENTIAL not in serialized
    assert live_server.request_paths == ["/v1/models"]
    assert live_server.upstream.call_count == 1
    upstream_request = live_server.upstream.last_request
    assert upstream_request is not None
    assert upstream_request.method == "GET"
    assert str(upstream_request.url) == "https://api.openai.com/v1/models"

    log = (await _wait_for_logs(live_server.db_session))[0]
    assert log.local_key_id == key.id
    assert log.endpoint == "openai.models"
    assert log.model is None
    assert log.stream is False
    assert log.outcome == Outcome.SUCCESS.value
    assert log.http_status == 200
    _assert_no_secrets(caplog, secret, OPENAI_CREDENTIAL)


async def test_openai_sdk_invalid_key_raises_authentication_error(
    live_server: LiveServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)

    async with _openai_client(live_server, UNKNOWN_LOCAL_KEY) as client:
        with pytest.raises(openai.AuthenticationError) as exc_info:
            await client.chat.completions.create(model=_MODEL, messages=_MESSAGES)

    exc = exc_info.value
    assert exc.status_code == 401
    assert exc.response.headers["x-droutey-error"] == "invalid_api_key"
    assert live_server.request_paths == ["/v1/chat/completions"]
    assert live_server.upstream.call_count == 0

    log = (await _wait_for_logs(live_server.db_session))[0]
    assert log.outcome == Outcome.REJECTED.value
    assert log.error_code == "invalid_api_key"
    assert log.http_status == 401
    assert log.local_key_id is None
    assert UNKNOWN_LOCAL_KEY not in str(exc)
    assert UNKNOWN_LOCAL_KEY not in exc.response.text
    assert OPENAI_CREDENTIAL not in exc.response.text
    _assert_no_secrets(caplog, UNKNOWN_LOCAL_KEY)


async def test_openai_sdk_rate_limit_raises_rate_limit_error(
    live_server: LiveServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _, key, secret = await _setup(live_server, key_overrides={"rpm_limit": 1})
    _serve_json(live_server, "openai", "non_stream.json")

    async with _openai_client(live_server, secret, max_retries=0) as client:
        first = await client.chat.completions.create(model=_MODEL, messages=_MESSAGES)
        assert first.id == "chatcmpl-9x0NonStream"
        with pytest.raises(openai.RateLimitError) as exc_info:
            await client.chat.completions.create(model=_MODEL, messages=_MESSAGES)

    exc = exc_info.value
    assert exc.status_code == 429
    assert exc.response.headers["x-droutey-error"] == "rate_limited"
    assert exc.response.headers["retry-after"] == "60"
    assert live_server.request_paths == ["/v1/chat/completions", "/v1/chat/completions"]
    assert live_server.upstream.call_count == 1

    logs = await _wait_for_logs(live_server.db_session, 2)
    by_outcome = {log.outcome: log for log in logs}
    assert set(by_outcome) == {Outcome.SUCCESS.value, Outcome.REJECTED.value}
    rejected = by_outcome[Outcome.REJECTED.value]
    assert rejected.local_key_id == key.id
    assert rejected.error_code == "rate_limited"
    assert rejected.http_status == 429
    assert rejected.upstream_status is None
    assert secret not in str(exc)
    assert secret not in exc.response.text
    assert OPENAI_CREDENTIAL not in exc.response.text
    _assert_no_secrets(caplog, secret, OPENAI_CREDENTIAL)


async def test_openai_sdk_does_not_retry_403_with_max_retries(
    live_server: LiveServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _, key, secret = await _setup(live_server, key_overrides={"status": KeyStatus.DISABLED})

    async with _openai_client(live_server, secret, max_retries=2) as client:
        with pytest.raises(openai.PermissionDeniedError) as exc_info:
            await client.chat.completions.create(model=_MODEL, messages=_MESSAGES)

    exc = exc_info.value
    assert exc.status_code == 403
    assert exc.response.headers["x-droutey-error"] == "key_disabled"
    assert exc.body["code"] == "key_disabled"
    assert live_server.request_paths == ["/v1/chat/completions"]
    assert live_server.upstream.call_count == 0

    log = (await _wait_for_logs(live_server.db_session))[0]
    assert log.local_key_id == key.id
    assert log.outcome == Outcome.REJECTED.value
    assert log.error_code == "key_disabled"
    assert log.http_status == 403
    assert secret not in str(exc)
    assert secret not in exc.response.text
    assert OPENAI_CREDENTIAL not in exc.response.text
    _assert_no_secrets(caplog, secret, OPENAI_CREDENTIAL)


# --- Anthropic SDK ---

_ANTHROPIC_MESSAGES = [{"role": "user", "content": "hi"}]


async def test_anthropic_sdk_non_stream(
    live_server: LiveServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    provider, key, secret = await _setup(live_server, kind=ModelProviderKind.ANTHROPIC)
    _serve_json(live_server, "anthropic", "non_stream.json")

    async with _anthropic_client(live_server, secret) as client:
        message = await client.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=16,
            messages=_ANTHROPIC_MESSAGES,
        )

    assert message.id == "msg_01HqSampleNonStream"
    assert message.model == "claude-sonnet-4-5"
    assert len(message.content) == 1
    assert message.content[0].type == "text"
    assert message.content[0].text == "Hello from Claude."
    assert message.usage.input_tokens == 12
    assert message.usage.output_tokens == 7
    serialized = message.model_dump_json()
    assert secret not in serialized
    assert ANTHROPIC_CREDENTIAL not in serialized

    assert live_server.request_paths == ["/v1/messages"]
    assert live_server.upstream.call_count == 1
    upstream_request = live_server.upstream.last_request
    assert upstream_request is not None
    assert str(upstream_request.url) == "https://api.anthropic.com/v1/messages"
    assert upstream_request.headers["x-api-key"] == ANTHROPIC_CREDENTIAL
    assert secret not in upstream_request.headers.get("x-api-key", "")
    sent = json.loads(upstream_request.content)
    assert sent["model"] == "claude-sonnet-4-5"
    assert sent["max_tokens"] == 16
    assert sent["messages"] == _ANTHROPIC_MESSAGES

    log = (await _wait_for_logs(live_server.db_session))[0]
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
    _assert_no_secrets(caplog, secret, ANTHROPIC_CREDENTIAL)


async def test_anthropic_sdk_stream(
    live_server: LiveServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    provider, key, secret = await _setup(live_server, kind=ModelProviderKind.ANTHROPIC)
    _serve_sse(live_server, "anthropic", "stream.txt", 17)

    event_types: list[str] = []
    text_parts: list[str] = []
    events = []
    async with _anthropic_client(live_server, secret) as client:
        stream = await client.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=16,
            messages=_ANTHROPIC_MESSAGES,
            stream=True,
        )
        async for event in stream:
            events.append(event)
            event_types.append(event.type)
            if event.type == "content_block_delta":
                text_parts.append(event.delta.text)

    assert "message_start" in event_types
    assert "content_block_delta" in event_types
    assert "message_stop" in event_types
    assert "".join(text_parts) == "Hello from Claude."
    serialized = "".join(event.model_dump_json() for event in events)
    assert secret not in serialized
    assert ANTHROPIC_CREDENTIAL not in serialized

    assert live_server.request_paths == ["/v1/messages"]
    assert live_server.upstream.call_count == 1
    upstream_request = live_server.upstream.last_request
    assert upstream_request is not None
    assert upstream_request.headers["x-api-key"] == ANTHROPIC_CREDENTIAL
    sent = json.loads(upstream_request.content)
    assert sent["stream"] is True
    assert sent["model"] == "claude-sonnet-4-5"

    log = (await _wait_for_logs(live_server.db_session))[0]
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.endpoint == "anthropic.messages"
    assert log.model == "claude-sonnet-4-5"
    assert log.stream is True
    assert log.outcome == Outcome.SUCCESS.value
    assert log.error_code is None
    assert log.http_status == 200
    assert log.upstream_status == 200
    assert log.ttfb_ms is not None
    assert log.input_tokens == 10
    assert log.output_tokens == 15
    assert log.cache_read_tokens == 20
    assert log.cache_write_tokens == 5
    assert log.usage_complete is True
    _assert_no_secrets(caplog, secret, ANTHROPIC_CREDENTIAL)


async def test_anthropic_sdk_models_list(
    live_server: LiveServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _, key, secret = await _setup(
        live_server,
        kind=ModelProviderKind.ANTHROPIC,
        key_overrides={"allowed_models": ["claude-sonnet*"]},
    )
    _serve_json(live_server, "anthropic", "models.json")

    async with _anthropic_client(live_server, secret) as client:
        models = await client.models.list()

    assert [model.id for model in models.data] == ["claude-sonnet-4-5"]
    serialized = models.model_dump_json()
    assert secret not in serialized
    assert ANTHROPIC_CREDENTIAL not in serialized
    assert live_server.request_paths == ["/v1/models"]
    assert live_server.upstream.call_count == 1
    upstream_request = live_server.upstream.last_request
    assert upstream_request is not None
    assert upstream_request.method == "GET"
    assert str(upstream_request.url) == "https://api.anthropic.com/v1/models"

    log = (await _wait_for_logs(live_server.db_session))[0]
    assert log.local_key_id == key.id
    assert log.endpoint == "anthropic.models"
    assert log.model is None
    assert log.stream is False
    assert log.outcome == Outcome.SUCCESS.value
    assert log.http_status == 200
    _assert_no_secrets(caplog, secret, ANTHROPIC_CREDENTIAL)


async def test_anthropic_sdk_invalid_key_raises_authentication_error(
    live_server: LiveServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)

    async with _anthropic_client(live_server, UNKNOWN_LOCAL_KEY) as client:
        with pytest.raises(anthropic.AuthenticationError) as exc_info:
            await client.messages.create(
                model="claude-sonnet-4-5",
                max_tokens=16,
                messages=_ANTHROPIC_MESSAGES,
            )

    exc = exc_info.value
    assert exc.status_code == 401
    assert exc.response.headers["x-droutey-error"] == "invalid_api_key"
    assert live_server.request_paths == ["/v1/messages"]
    assert live_server.upstream.call_count == 0

    log = (await _wait_for_logs(live_server.db_session))[0]
    assert log.outcome == Outcome.REJECTED.value
    assert log.error_code == "invalid_api_key"
    assert log.http_status == 401
    assert log.local_key_id is None
    assert UNKNOWN_LOCAL_KEY not in str(exc)
    assert UNKNOWN_LOCAL_KEY not in exc.response.text
    assert ANTHROPIC_CREDENTIAL not in exc.response.text
    _assert_no_secrets(caplog, UNKNOWN_LOCAL_KEY)


async def test_anthropic_sdk_rate_limit_raises_rate_limit_error(
    live_server: LiveServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _, key, secret = await _setup(
        live_server,
        kind=ModelProviderKind.ANTHROPIC,
        key_overrides={"rpm_limit": 1},
    )
    _serve_json(live_server, "anthropic", "non_stream.json")

    async with _anthropic_client(live_server, secret, max_retries=0) as client:
        first = await client.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=16,
            messages=_ANTHROPIC_MESSAGES,
        )
        assert first.id == "msg_01HqSampleNonStream"
        with pytest.raises(anthropic.RateLimitError) as exc_info:
            await client.messages.create(
                model="claude-sonnet-4-5",
                max_tokens=16,
                messages=_ANTHROPIC_MESSAGES,
            )

    exc = exc_info.value
    assert exc.status_code == 429
    assert exc.response.headers["x-droutey-error"] == "rate_limited"
    assert exc.response.headers["retry-after"] == "60"
    assert live_server.request_paths == ["/v1/messages", "/v1/messages"]
    assert live_server.upstream.call_count == 1

    logs = await _wait_for_logs(live_server.db_session, 2)
    by_outcome = {log.outcome: log for log in logs}
    assert set(by_outcome) == {Outcome.SUCCESS.value, Outcome.REJECTED.value}
    rejected = by_outcome[Outcome.REJECTED.value]
    assert rejected.local_key_id == key.id
    assert rejected.error_code == "rate_limited"
    assert rejected.http_status == 429
    assert rejected.upstream_status is None
    assert secret not in str(exc)
    assert secret not in exc.response.text
    assert ANTHROPIC_CREDENTIAL not in exc.response.text
    _assert_no_secrets(caplog, secret, ANTHROPIC_CREDENTIAL)


async def test_anthropic_sdk_does_not_retry_403_with_max_retries(
    live_server: LiveServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _, key, secret = await _setup(
        live_server,
        kind=ModelProviderKind.ANTHROPIC,
        key_overrides={"status": KeyStatus.DISABLED},
    )

    async with _anthropic_client(live_server, secret, max_retries=2) as client:
        with pytest.raises(anthropic.PermissionDeniedError) as exc_info:
            await client.messages.create(
                model="claude-sonnet-4-5",
                max_tokens=16,
                messages=_ANTHROPIC_MESSAGES,
            )

    exc = exc_info.value
    assert exc.status_code == 403
    assert exc.response.headers["x-droutey-error"] == "key_disabled"
    assert exc.type == "permission_error"
    assert live_server.request_paths == ["/v1/messages"]
    assert live_server.upstream.call_count == 0

    log = (await _wait_for_logs(live_server.db_session))[0]
    assert log.local_key_id == key.id
    assert log.outcome == Outcome.REJECTED.value
    assert log.error_code == "key_disabled"
    assert log.http_status == 403
    assert secret not in str(exc)
    assert secret not in exc.response.text
    assert ANTHROPIC_CREDENTIAL not in exc.response.text
    _assert_no_secrets(caplog, secret, ANTHROPIC_CREDENTIAL)
