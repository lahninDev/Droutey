"""Integration tests for streaming proxy forwarding (T-305, ARCHITECTURE §7.3-§7.5)."""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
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
from droutey.providers.registry import get_adapter
from droutey.providers.sse import SSEParser
from droutey.proxy.accounting import Outcome
from droutey.security.crypto import CredentialCipher, credential_hint
from tests.conftest import FrozenClock, make_settings
from tests.factories import make_key, make_price, make_provider

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
OPENAI_CREDENTIAL = "sk-upstream-secret-value-openai-stream-9Qz"
ANTHROPIC_CREDENTIAL = "sk-ant-upstream-secret-value-stream-7Kp2"
ZERO = Decimal("0")


def _fixture(kind: str, name: str) -> bytes:
    return (FIXTURES / kind / name).read_bytes()


def _sse_event(payload: dict[str, Any]) -> bytes:
    return b"data: " + json.dumps(payload, separators=(",", ":")).encode() + b"\n\n"


def _anthropic_sse_event(event: str, payload: dict[str, Any]) -> bytes:
    data = json.dumps(payload, separators=(",", ":")).encode()
    return b"event: " + event.encode() + b"\ndata: " + data + b"\n\n"


def _split_bytes(data: bytes, size: int) -> list[bytes]:
    return [data[index : index + size] for index in range(0, len(data), size)]


# --- streaming ASGI test transport ---


_END: Any = object()


class _AppStream(httpx.AsyncByteStream):
    def __init__(
        self,
        task: asyncio.Task[None],
        queue: asyncio.Queue[Any],
        disconnect: asyncio.Event,
    ) -> None:
        self._task = task
        self._queue = queue
        self._disconnect = disconnect
        self._done = False
        self._closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        try:
            while True:
                item = await self._queue.get()
                if item is _END:
                    self._done = True
                    await self._task
                    break
                if isinstance(item, BaseException):
                    self._done = True
                    await self._task
                    raise item
                yield item
        finally:
            if not self._done:
                await self.aclose()

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        if not self._done:
            self._disconnect.set()
        try:
            await asyncio.wait_for(self._task, timeout=2.0)
        except TimeoutError:
            self._task.cancel()
            with suppress(BaseException):
                await self._task


class StreamingASGITransport(httpx.AsyncBaseTransport):
    """ASGI transport that streams response chunks and supports client disconnect."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        scope: dict[str, Any] = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": request.method,
            "scheme": "http",
            "path": request.url.path,
            "raw_path": request.url.raw_path.split(b"?")[0],
            "query_string": request.url.query,
            "root_path": "",
            "headers": [(key.lower(), value) for key, value in request.headers.raw],
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        }
        started = asyncio.Event()
        disconnect = asyncio.Event()
        queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=1)
        state: dict[str, Any] = {"status": None, "headers": [], "error": None}
        sent_body = False
        end_sent = False

        async def receive() -> dict[str, Any]:
            nonlocal sent_body
            if not sent_body:
                sent_body = True
                return {"type": "http.request", "body": body, "more_body": False}
            await disconnect.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            nonlocal end_sent
            if message["type"] == "http.response.start":
                state["status"] = message["status"]
                state["headers"] = message.get("headers", [])
                started.set()
            elif message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                more_body = message.get("more_body", False)
                if chunk:
                    await queue.put(chunk)
                if not more_body:
                    end_sent = True
                    await queue.put(_END)

        async def run() -> None:
            nonlocal end_sent
            try:
                await self._app(scope, receive, send)
            except BaseException as exc:
                state["error"] = exc
                if not started.is_set():
                    started.set()
                elif not end_sent:
                    await queue.put(exc)
            finally:
                if not started.is_set():
                    if state["error"] is None:
                        state["error"] = RuntimeError("app exited before response start")
                    started.set()
                elif state["status"] is not None and not end_sent:
                    end_sent = True
                    with suppress(BaseException):
                        await queue.put(_END)

        task = asyncio.create_task(run())
        await started.wait()
        error = state["error"]
        if error is not None:
            await asyncio.gather(task, return_exceptions=True)
            raise error
        return httpx.Response(
            state["status"],
            headers=httpx.Headers(state["headers"]),
            stream=_AppStream(task, queue, disconnect),
            request=request,
        )


# --- controllable upstream ---


class _ScriptedByteStream(httpx.AsyncByteStream):
    def __init__(
        self,
        queue: asyncio.Queue[bytes | BaseException | None],
        on_close: Callable[[], None],
    ) -> None:
        self._queue = queue
        self._on_close = on_close
        self._closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            item = await self._queue.get()
            if item is None:
                return
            if isinstance(item, BaseException):
                raise item
            yield item

    async def aclose(self) -> None:
        if not self._closed:
            self._closed = True
            self._on_close()


class _GeneratorByteStream(httpx.AsyncByteStream):
    def __init__(
        self,
        generator: AsyncIterator[bytes],
        on_close: Callable[[], None],
    ) -> None:
        self._generator = generator
        self._on_close = on_close
        self._closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._generator:
            yield chunk

    async def aclose(self) -> None:
        if not self._closed:
            self._closed = True
            await self._generator.aclose()
            self._on_close()


class _BytesStream(httpx.AsyncByteStream):
    def __init__(self, body: bytes, on_close: Callable[[], None]) -> None:
        self._body = body
        self._on_close = on_close
        self._closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        if self._body:
            yield self._body

    async def aclose(self) -> None:
        if not self._closed:
            self._closed = True
            self._on_close()


class ScriptedUpstream:
    """Fake upstream whose SSE chunks and mid-stream failures are driven by the test."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status_code = 200
        self.headers: dict[str, str] = {"content-type": "text/event-stream"}
        self.body: bytes = b""
        self.error: Exception | None = None
        self.chunk_generator: Callable[[], AsyncIterator[bytes]] | None = None
        self.closed = False
        self.close_count = 0
        self._queue: asyncio.Queue[bytes | BaseException | None] = asyncio.Queue()

    @property
    def call_count(self) -> int:
        return len(self.requests)

    @property
    def last_request(self) -> httpx.Request | None:
        return self.requests[-1] if self.requests else None

    def send_chunk(self, chunk: bytes | str) -> None:
        self._queue.put_nowait(chunk.encode() if isinstance(chunk, str) else chunk)

    def finish(self) -> None:
        self._queue.put_nowait(None)

    def fail(self, error: BaseException) -> None:
        self._queue.put_nowait(error)

    def queue_sse(self, chunks: Sequence[bytes | str]) -> None:
        for chunk in chunks:
            self.send_chunk(chunk)
        self.finish()

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _on_close(self) -> None:
        self.closed = True
        self.close_count += 1

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        content_type = self.headers.get("content-type", "")
        is_sse = content_type.lower().startswith("text/event-stream")
        if 200 <= self.status_code < 300 and is_sse:
            if self.chunk_generator is not None:
                stream: httpx.AsyncByteStream = _GeneratorByteStream(self.chunk_generator(), self._on_close)
            else:
                stream = _ScriptedByteStream(self._queue, self._on_close)
            return httpx.Response(self.status_code, headers=self.headers, stream=stream, request=request)
        return httpx.Response(
            self.status_code,
            headers=self.headers,
            stream=_BytesStream(self.body, self._on_close),
            request=request,
        )


@dataclass
class StreamEnv:
    app: FastAPI
    client: httpx.AsyncClient
    upstream: ScriptedUpstream
    settings: Settings
    db_session: AsyncSession
    frozen_clock: FrozenClock


@pytest.fixture
def settings() -> Settings:
    return make_settings(max_request_bytes=4096)


@pytest.fixture
async def stream_env(
    settings: Settings,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> AsyncIterator[StreamEnv]:
    upstream = ScriptedUpstream()
    upstream_client = httpx.AsyncClient(transport=upstream.transport())
    app = create_app(settings, http_client=upstream_client)
    try:
        async with app.router.lifespan_context(app):
            transport = StreamingASGITransport(app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                yield StreamEnv(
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
    key_overrides: dict[str, Any] | None = None,
) -> tuple[Provider, LocalKey, str]:
    credential = ANTHROPIC_CREDENTIAL if kind is ModelProviderKind.ANTHROPIC else OPENAI_CREDENTIAL
    cipher = CredentialCipher(settings.encryption_key.get_secret_value())
    base_url = (
        "https://api.anthropic.com" if kind is ModelProviderKind.ANTHROPIC else "https://api.openai.com/v1"
    )
    provider = await make_provider(
        session,
        kind=kind,
        base_url=base_url,
        credential_ciphertext=cipher.encrypt(credential),
        credential_hint=credential_hint(credential),
    )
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


async def _collect(iterator: AsyncIterator[bytes], wait_seconds: float = 1.0) -> bytes:
    chunks: list[bytes] = []
    while True:
        try:
            chunk = await asyncio.wait_for(anext(iterator), timeout=wait_seconds)
        except StopAsyncIteration:
            break
        chunks.append(chunk)
    return b"".join(chunks)


async def _counters(session: AsyncSession) -> list[UsageCounter]:
    result = await session.scalars(select(UsageCounter).execution_options(populate_existing=True))
    return list(result.all())


# --- happy paths and usage ---


async def test_anthropic_stream_byte_exact_passthrough_and_usage(
    stream_env: StreamEnv,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    provider, key, secret = await _setup(
        stream_env.db_session,
        stream_env.settings,
        kind=ModelProviderKind.ANTHROPIC,
    )
    request_body = (
        b'{"model":"claude-sonnet-4-5","max_tokens":16,"stream":true,'
        b'"messages":[{"role":"user","content":"hi"}]}'
    )
    raw_stream = _fixture("anthropic", "stream.txt")
    stream_env.upstream.headers = {
        "content-type": "text/event-stream; charset=utf-8",
        "x-request-id": "req_anthropic_stream_1",
        "anthropic-ratelimit-requests-remaining": "42",
        "set-cookie": "upstream=secret",
    }
    stream_env.upstream.queue_sse(_split_bytes(raw_stream, 23))

    response = await stream_env.client.post(
        "/v1/messages",
        content=request_body,
        headers={
            **_auth_headers(secret, anthropic=True),
            "content-type": "application/json",
            "anthropic-beta": "beta-1",
        },
    )

    assert response.status_code == 200
    assert response.content == raw_stream
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert response.headers["x-request-id"] == "req_anthropic_stream_1"
    assert response.headers["anthropic-ratelimit-requests-remaining"] == "42"
    assert "set-cookie" not in response.headers
    assert "x-droutey-error" not in response.headers
    request_id = response.headers["x-droutey-request-id"]
    assert uuid.UUID(request_id)
    assert secret.encode() not in response.content
    assert ANTHROPIC_CREDENTIAL.encode() not in response.content
    assert stream_env.upstream.call_count == 1
    assert stream_env.upstream.closed is True
    assert stream_env.upstream.close_count == 1
    upstream_request = stream_env.upstream.last_request
    assert upstream_request is not None
    assert upstream_request.content == request_body
    assert upstream_request.headers["x-api-key"] == ANTHROPIC_CREDENTIAL
    assert upstream_request.headers["anthropic-version"] == "2023-06-01"
    assert upstream_request.headers["anthropic-beta"] == "beta-1"

    log = await _wait_for_log(stream_env.db_session, request_id)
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
    assert secret not in caplog.text
    assert ANTHROPIC_CREDENTIAL not in caplog.text


def _without_openai_usage_chunk(raw: bytes) -> bytes:
    events = raw.split(b"\n\n")
    kept = [event + b"\n\n" for event in events if event and b'"choices":[]' not in event]
    assert len(kept) == len(events) - 2
    return b"".join(kept)


@pytest.mark.parametrize("client_wants_usage", [False, True])
async def test_openai_stream_usage_chunk_filtered_or_kept_and_usage_recorded(
    stream_env: StreamEnv,
    client_wants_usage: bool,
) -> None:
    provider, key, secret = await _setup(stream_env.db_session, stream_env.settings)
    await make_price(
        stream_env.db_session,
        provider,
        model_pattern="gpt-4o",
        input_per_mtok=Decimal("1"),
        output_per_mtok=Decimal("2"),
        cache_read_per_mtok=Decimal("0.5"),
    )
    await stream_env.db_session.commit()
    raw_stream = _fixture("openai", "stream_with_usage.txt")
    stream_env.upstream.queue_sse(_split_bytes(raw_stream, 31))
    request_body: dict[str, Any] = {"model": "gpt-4o", "stream": True}
    if client_wants_usage:
        request_body["stream_options"] = {"include_usage": True}

    response = await stream_env.client.post(
        "/v1/chat/completions",
        json=request_body,
        headers=_auth_headers(secret),
    )

    assert response.status_code == 200
    expected = raw_stream if client_wants_usage else _without_openai_usage_chunk(raw_stream)
    assert response.content == expected
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert "x-droutey-error" not in response.headers
    assert stream_env.upstream.close_count == 1
    upstream_request = stream_env.upstream.last_request
    assert upstream_request is not None
    sent = json.loads(upstream_request.content)
    assert sent["stream"] is True
    assert sent["stream_options"] == {"include_usage": True}
    if client_wants_usage:
        assert upstream_request.content == json.dumps(request_body, separators=(",", ":")).encode()

    log = await _wait_for_log(stream_env.db_session, response.headers["x-droutey-request-id"])
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.endpoint == "openai.chat_completions"
    assert log.model == "gpt-4o"
    assert log.stream is True
    assert log.outcome == Outcome.SUCCESS.value
    assert log.error_code is None
    assert log.http_status == 200
    assert log.upstream_status == 200
    assert log.ttfb_ms is not None
    assert log.input_tokens == 8
    assert log.output_tokens == 9
    assert log.cache_read_tokens == 4
    assert log.cache_write_tokens == 0
    assert log.usage_complete is True
    assert log.estimated_cost == Decimal("0.000028")

    counters = {counter.period: counter for counter in await _counters(stream_env.db_session)}
    assert set(counters) == {UsagePeriod.DAY, UsagePeriod.MONTH}
    for counter in counters.values():
        assert counter.requests == 1
        assert counter.input_tokens == 8
        assert counter.output_tokens == 9
        assert counter.cache_read_tokens == 4
        assert counter.estimated_cost == Decimal("0.000028")


async def test_openai_usage_on_last_content_chunk_is_kept_and_recorded(
    stream_env: StreamEnv,
) -> None:
    _, _, secret = await _setup(stream_env.db_session, stream_env.settings)
    raw_stream = _fixture("openai", "stream_usage_on_last_content_chunk.txt")
    stream_env.upstream.queue_sse([raw_stream])

    response = await stream_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o", "stream": True},
        headers=_auth_headers(secret),
    )

    assert response.status_code == 200
    assert response.content == raw_stream
    log = await _wait_for_log(stream_env.db_session, response.headers["x-droutey-request-id"])
    assert log.outcome == Outcome.SUCCESS.value
    assert log.input_tokens == 17
    assert log.output_tokens == 15
    assert log.cache_read_tokens == 8
    assert log.cache_write_tokens == 0
    assert log.usage_complete is True


# --- mid-stream abort, deadline, disconnect and upstream break ---


async def test_kill_switch_mid_stream_emits_native_error_event(
    stream_env: StreamEnv,
) -> None:
    provider, key, secret = await _setup(
        stream_env.db_session,
        stream_env.settings,
        key_overrides={"max_concurrency": 1},
    )
    first_event = _sse_event(
        {
            "id": "chatcmpl-abort",
            "choices": [{"index": 0, "delta": {"content": "A"}, "finish_reason": None}],
        }
    )
    dropped_event = _sse_event(
        {
            "id": "chatcmpl-abort",
            "choices": [{"index": 0, "delta": {"content": "B"}, "finish_reason": None}],
        }
    )
    stream_env.upstream.headers = {"content-type": "text/event-stream"}
    stream_env.upstream.send_chunk(first_event)

    request = stream_env.client.build_request(
        "POST",
        "/v1/chat/completions",
        json={"model": "gpt-4o", "stream": True},
        headers=_auth_headers(secret),
    )
    response = await stream_env.client.send(request, stream=True)
    assert response.status_code == 200
    iterator = response.aiter_bytes()
    assert await asyncio.wait_for(anext(iterator), timeout=1.0) == first_event

    await stream_env.db_session.execute(
        update(RouterSettings).where(RouterSettings.id == 1).values(proxy_enabled=False)
    )
    await stream_env.db_session.commit()
    assert stream_env.app.state.registry.abort_all(ErrorCode.ROUTER_SUSPENDED) == 1
    stream_env.upstream.send_chunk(dropped_event)
    stream_env.upstream.finish()

    remainder = await _collect(iterator)
    expected_error = get_adapter("openai").stream_error_event(
        ErrorCode.ROUTER_SUSPENDED, "The proxy is suspended."
    )
    assert remainder == expected_error
    assert dropped_event not in remainder
    await response.aclose()

    request_id = response.headers["x-droutey-request-id"]
    log = await _wait_for_log(stream_env.db_session, request_id)
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.stream is True
    assert log.outcome == Outcome.ABORTED.value
    assert log.error_code == "router_suspended"
    assert log.http_status == 200
    assert log.upstream_status == 200
    assert stream_env.upstream.closed is True
    assert stream_env.upstream.close_count == 1
    assert stream_env.app.state.registry.snapshot() == []


async def test_key_disable_mid_stream_emits_anthropic_native_error_event(
    stream_env: StreamEnv,
) -> None:
    provider, key, secret = await _setup(
        stream_env.db_session,
        stream_env.settings,
        kind=ModelProviderKind.ANTHROPIC,
    )
    first_event = _anthropic_sse_event(
        "message_start",
        {
            "type": "message_start",
            "message": {
                "id": "msg_abort",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-4-5",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {
                    "input_tokens": 10,
                    "cache_creation_input_tokens": 5,
                    "cache_read_input_tokens": 20,
                    "output_tokens": 1,
                },
            },
        },
    )
    dropped_event = _anthropic_sse_event(
        "content_block_delta",
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "dropped"},
        },
    )
    stream_env.upstream.headers = {"content-type": "text/event-stream"}
    stream_env.upstream.send_chunk(first_event)

    request = stream_env.client.build_request(
        "POST",
        "/v1/messages",
        json={
            "model": "claude-sonnet-4-5",
            "max_tokens": 8,
            "stream": True,
            "messages": [{"role": "user", "content": "hi"}],
        },
        headers=_auth_headers(secret, anthropic=True),
    )
    response = await stream_env.client.send(request, stream=True)
    assert response.status_code == 200
    iterator = response.aiter_bytes()
    assert await asyncio.wait_for(anext(iterator), timeout=1.0) == first_event

    await stream_env.db_session.execute(
        update(LocalKey).where(LocalKey.id == key.id).values(status=KeyStatus.DISABLED)
    )
    await stream_env.db_session.commit()
    assert stream_env.app.state.registry.abort_key(key.id, ErrorCode.KEY_DISABLED) == 1
    stream_env.upstream.send_chunk(dropped_event)
    stream_env.upstream.finish()

    remainder = await _collect(iterator)
    expected_error = get_adapter("anthropic").stream_error_event(
        ErrorCode.KEY_DISABLED, "This key is disabled."
    )
    assert remainder == expected_error
    assert b"dropped" not in remainder
    await response.aclose()

    log = await _wait_for_log(stream_env.db_session, response.headers["x-droutey-request-id"])
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.outcome == Outcome.ABORTED.value
    assert log.error_code == "key_disabled"
    assert log.http_status == 200
    assert log.upstream_status == 200
    assert log.usage_complete is False
    assert stream_env.upstream.close_count == 1

    second = await stream_env.client.post(
        "/v1/messages",
        json={
            "model": "claude-sonnet-4-5",
            "max_tokens": 8,
            "stream": True,
            "messages": [],
        },
        headers=_auth_headers(secret, anthropic=True),
    )
    assert second.status_code == 403
    assert second.headers["x-droutey-error"] == "key_disabled"
    assert stream_env.upstream.call_count == 1


async def test_deadline_mid_stream_emits_native_error_event(stream_env: StreamEnv) -> None:
    provider, key, secret = await _setup(
        stream_env.db_session,
        stream_env.settings,
        key_overrides={"max_request_seconds": 1},
    )
    first_event = _sse_event(
        {
            "id": "chatcmpl-deadline",
            "choices": [{"index": 0, "delta": {"content": "A"}, "finish_reason": None}],
        }
    )
    dropped_event = _sse_event(
        {
            "id": "chatcmpl-deadline",
            "choices": [{"index": 0, "delta": {"content": "B"}, "finish_reason": None}],
        }
    )
    stream_env.upstream.headers = {"content-type": "text/event-stream"}
    stream_env.upstream.send_chunk(first_event)

    request = stream_env.client.build_request(
        "POST",
        "/v1/chat/completions",
        json={"model": "gpt-4o", "stream": True},
        headers=_auth_headers(secret),
    )
    response = await stream_env.client.send(request, stream=True)
    assert response.status_code == 200
    iterator = response.aiter_bytes()
    assert await asyncio.wait_for(anext(iterator), timeout=1.0) == first_event

    stream_env.frozen_clock.advance(2.0)
    stream_env.upstream.send_chunk(dropped_event)
    stream_env.upstream.finish()

    remainder = await _collect(iterator)
    expected_error = get_adapter("openai").stream_error_event(
        ErrorCode.DEADLINE_EXCEEDED, "Request deadline exceeded."
    )
    assert remainder == expected_error
    assert dropped_event not in remainder
    await response.aclose()

    log = await _wait_for_log(stream_env.db_session, response.headers["x-droutey-request-id"])
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.outcome == Outcome.DEADLINE_EXCEEDED.value
    assert log.error_code == "deadline_exceeded"
    assert log.http_status == 200
    assert log.upstream_status == 200
    assert log.duration_ms == 2000
    assert log.ttfb_ms == 0
    assert stream_env.upstream.close_count == 1


async def test_upstream_connection_drop_mid_stream_is_stream_interrupted(
    stream_env: StreamEnv,
) -> None:
    provider, key, secret = await _setup(stream_env.db_session, stream_env.settings)
    first_event = _sse_event(
        {
            "id": "chatcmpl-drop",
            "choices": [{"index": 0, "delta": {"content": "A"}, "finish_reason": None}],
        }
    )
    stream_env.upstream.headers = {"content-type": "text/event-stream"}
    stream_env.upstream.send_chunk(first_event)

    request = stream_env.client.build_request(
        "POST",
        "/v1/chat/completions",
        json={"model": "gpt-4o", "stream": True},
        headers=_auth_headers(secret),
    )
    response = await stream_env.client.send(request, stream=True)
    assert response.status_code == 200
    iterator = response.aiter_bytes()
    assert await asyncio.wait_for(anext(iterator), timeout=1.0) == first_event

    stream_env.upstream.fail(httpx.RemoteProtocolError("peer closed stream"))
    remainder = await _collect(iterator)
    expected_error = get_adapter("openai").stream_error_event(
        ErrorCode.STREAM_INTERRUPTED, "Upstream stream was interrupted."
    )
    assert remainder == expected_error
    await response.aclose()

    log = await _wait_for_log(stream_env.db_session, response.headers["x-droutey-request-id"])
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.stream is True
    assert log.outcome == Outcome.STREAM_INTERRUPTED.value
    assert log.error_code == "stream_interrupted"
    assert log.http_status == 200
    assert log.upstream_status == 200
    assert log.usage_complete is False
    assert stream_env.upstream.closed is True
    assert stream_env.upstream.close_count == 1


async def test_client_disconnect_mid_stream_closes_upstream_and_releases_slot(
    stream_env: StreamEnv,
) -> None:
    provider, key, secret = await _setup(
        stream_env.db_session,
        stream_env.settings,
        key_overrides={"max_concurrency": 1},
    )
    first_event = _sse_event(
        {
            "id": "chatcmpl-disconnect",
            "choices": [{"index": 0, "delta": {"content": "A"}, "finish_reason": None}],
        }
    )
    stream_env.upstream.headers = {"content-type": "text/event-stream"}
    stream_env.upstream.send_chunk(first_event)

    request = stream_env.client.build_request(
        "POST",
        "/v1/chat/completions",
        json={"model": "gpt-4o", "stream": True},
        headers=_auth_headers(secret),
    )
    response = await stream_env.client.send(request, stream=True)
    assert response.status_code == 200
    iterator = response.aiter_bytes()
    assert await asyncio.wait_for(anext(iterator), timeout=1.0) == first_event
    assert len(stream_env.app.state.registry.snapshot()) == 1

    await response.aclose()
    with suppress(BaseException):
        await iterator.aclose()

    request_id = response.headers["x-droutey-request-id"]
    log = await _wait_for_log(stream_env.db_session, request_id)
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.stream is True
    assert log.outcome == Outcome.CLIENT_DISCONNECTED.value
    assert log.error_code is None
    assert log.http_status == 200
    assert log.upstream_status == 200
    assert stream_env.upstream.closed is True
    assert stream_env.upstream.close_count == 1
    assert stream_env.app.state.registry.snapshot() == []

    second_event = _sse_event(
        {
            "id": "chatcmpl-after-disconnect",
            "choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": None}],
        }
    )
    done_event = b"data: [DONE]\n\n"
    stream_env.upstream.queue_sse([second_event, done_event])
    second = await stream_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o", "stream": True},
        headers=_auth_headers(secret),
    )
    assert second.status_code == 200
    assert second.content == second_event + done_event
    assert stream_env.upstream.close_count == 2


# --- upstream failure before stream starts ---


@pytest.mark.parametrize("status", [400, 429, 500])
async def test_upstream_non_2xx_on_stream_request_is_normal_error_response(
    stream_env: StreamEnv,
    status: int,
) -> None:
    provider, key, secret = await _setup(stream_env.db_session, stream_env.settings)
    error_body = _fixture("openai", "error.json")
    stream_env.upstream.status_code = status
    stream_env.upstream.headers = {
        "content-type": "application/json",
        "retry-after": "7",
        "x-request-id": f"req_stream_err_{status}",
        "set-cookie": "upstream=secret",
    }
    stream_env.upstream.body = error_body

    response = await stream_env.client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o", "stream": True},
        headers=_auth_headers(secret),
    )

    assert response.status_code == status
    assert response.content == error_body
    assert response.headers["content-type"] == "application/json"
    assert response.headers["retry-after"] == "7"
    assert response.headers["x-request-id"] == f"req_stream_err_{status}"
    assert "set-cookie" not in response.headers
    assert "x-droutey-error" not in response.headers
    assert "cache-control" not in response.headers
    assert stream_env.upstream.close_count == 1
    log = await _wait_for_log(stream_env.db_session, response.headers["x-droutey-request-id"])
    assert log.local_key_id == key.id
    assert log.provider_id == provider.id
    assert log.stream is True
    assert log.outcome == Outcome.UPSTREAM_ERROR.value
    assert log.error_code is None
    assert log.http_status == status
    assert log.upstream_status == status
    assert log.input_tokens is None
    assert log.usage_complete is False


async def test_ttfb_is_measured_from_request_start(stream_env: StreamEnv) -> None:
    _, _, secret = await _setup(stream_env.db_session, stream_env.settings)
    event = _sse_event(
        {
            "id": "chatcmpl-ttfb",
            "choices": [{"index": 0, "delta": {"content": "hi"}, "finish_reason": "stop"}],
        }
    )
    stream_env.upstream.headers = {"content-type": "text/event-stream"}

    request = stream_env.client.build_request(
        "POST",
        "/v1/chat/completions",
        json={"model": "gpt-4o", "stream": True},
        headers=_auth_headers(secret),
    )
    response = await stream_env.client.send(request, stream=True)
    assert response.status_code == 200
    stream_env.frozen_clock.advance(1.0)
    stream_env.upstream.send_chunk(event)
    stream_env.upstream.finish()
    body = await response.aread()
    await response.aclose()
    assert body == event
    log = await _wait_for_log(stream_env.db_session, response.headers["x-droutey-request-id"])
    assert log.outcome == Outcome.SUCCESS.value
    assert log.ttfb_ms == 1000


# --- memory bound ---


async def _memory_chunks(total_bytes: int, chunk_size: int) -> AsyncIterator[bytes]:
    event = b": " + b"x" * 4092 + b"\n\n"
    assert len(event) == 4096
    remaining = total_bytes
    while remaining > 0:
        parts: list[bytes] = []
        size = 0
        while size < chunk_size and remaining > 0:
            piece = event if remaining >= len(event) else event[:remaining]
            parts.append(piece)
            size += len(piece)
            remaining -= len(piece)
        yield b"".join(parts)


async def test_streaming_50mb_keeps_parser_buffer_under_one_mb(
    stream_env: StreamEnv,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    total_bytes = 50 * 1024 * 1024
    max_buffered = 0

    class TrackingParser(SSEParser):
        def feed(self, chunk: bytes) -> list[Any]:
            nonlocal max_buffered
            events = super().feed(chunk)
            buffered = len(self._buffer) + len(self._raw)
            if buffered > max_buffered:
                max_buffered = buffered
            return events

    monkeypatch.setattr(forwarder_module, "SSEParser", TrackingParser)
    _, _, secret = await _setup(stream_env.db_session, stream_env.settings, kind=ModelProviderKind.ANTHROPIC)
    stream_env.upstream.headers = {"content-type": "text/event-stream"}
    stream_env.upstream.chunk_generator = lambda: _memory_chunks(total_bytes, 65537)

    request_body = json.dumps(
        {
            "model": "claude-sonnet-4-5",
            "max_tokens": 8,
            "stream": True,
            "messages": [{"role": "user", "content": "hi"}],
        }
    )
    response = await stream_env.client.send(
        stream_env.client.build_request(
            "POST",
            "/v1/messages",
            content=request_body,
            headers={
                **_auth_headers(secret, anthropic=True),
                "content-type": "application/json",
            },
        ),
        stream=True,
    )
    assert response.status_code == 200
    received = 0
    async for chunk in response.aiter_bytes():
        received += len(chunk)
    await response.aclose()

    assert received == total_bytes
    assert max_buffered < 1024 * 1024
    assert stream_env.upstream.closed is True
    assert stream_env.upstream.close_count == 1
    log = await _wait_for_log(stream_env.db_session, response.headers["x-droutey-request-id"])
    assert log.outcome == Outcome.SUCCESS.value
    assert log.stream is True
