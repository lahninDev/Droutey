"""Cross-cutting integration and concurrency scenarios (T-502, ARCHITECTURE §4, §7, §8)."""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from droutey import clock
from droutey.config import Settings
from droutey.db.models import (
    AdminCredential,
    KeyStatus,
    LocalKey,
    Provider,
    RequestLog,
    UsageCounter,
)
from droutey.errors import ErrorCode
from droutey.main import create_app
from droutey.providers.registry import get_adapter
from droutey.proxy.accounting import Outcome
from droutey.security.crypto import CredentialCipher, credential_hint
from droutey.security.keys import generate_local_key
from droutey.security.passwords import hash_password
from tests.conftest import ADMIN_TEST_PASSWORD, TESTING_SQLITE, FrozenClock, make_settings
from tests.factories import make_key, make_provider

UPSTREAM_CREDENTIAL = "sk-upstream-secret-scenario-value-9Qz2"
DONE_EVENT = b"data: [DONE]\n\n"
_END: Any = object()


def _sse_event(content: str, *, marker: str) -> bytes:
    payload = {
        "id": f"chatcmpl-{marker}",
        "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}],
    }
    return b"data: " + json.dumps(payload, separators=(",", ":")).encode() + b"\n\n"


# --- streaming ASGI test transport ---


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
    """ASGI transport that streams response chunks and supports concurrent requests."""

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


@dataclass
class StreamSession:
    model: str | None
    queue: asyncio.Queue[bytes | BaseException | None] = field(default_factory=asyncio.Queue)
    closed: bool = False
    close_count: int = 0

    def send(self, chunk: bytes | str) -> None:
        self.queue.put_nowait(chunk.encode() if isinstance(chunk, str) else chunk)

    def finish(self) -> None:
        self.queue.put_nowait(None)

    def fail(self, error: BaseException) -> None:
        self.queue.put_nowait(error)


class _QueueStream(httpx.AsyncByteStream):
    def __init__(self, session: StreamSession) -> None:
        self._session = session

    async def __aiter__(self) -> AsyncIterator[bytes]:
        while True:
            item = await self._session.queue.get()
            if item is None:
                return
            if isinstance(item, BaseException):
                raise item
            yield item

    async def aclose(self) -> None:
        if not self._session.closed:
            self._session.closed = True
            self._session.close_count += 1


class ScenarioUpstream:
    """Fake upstream with per-request scripted SSE streams and an optional non-stream gate."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.sessions: list[StreamSession] = []
        self.sessions_by_model: dict[str, list[StreamSession]] = {}
        self.gate: asyncio.Event | None = None
        self.non_stream_body = json.dumps(
            {"id": "chatcmpl-ok", "object": "chat.completion", "choices": []},
            separators=(",", ":"),
        ).encode()

    @property
    def call_count(self) -> int:
        return len(self.requests)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body: dict[str, Any] = {}
        if request.content:
            try:
                parsed = json.loads(request.content)
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, dict):
                body = parsed
        if body.get("stream") is True:
            raw_model = body.get("model")
            model = raw_model if isinstance(raw_model, str) else None
            session = StreamSession(model=model)
            self.sessions.append(session)
            if model is not None:
                self.sessions_by_model.setdefault(model, []).append(session)
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=_QueueStream(session),
                request=request,
            )
        if self.gate is not None:
            await self.gate.wait()
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            content=self.non_stream_body,
            request=request,
        )


@dataclass
class ScenarioEnv:
    app: FastAPI
    client: httpx.AsyncClient
    upstream: ScenarioUpstream
    settings: Settings
    db_session: AsyncSession
    frozen_clock: FrozenClock


@pytest.fixture
def settings() -> Settings:
    return make_settings(max_request_bytes=4096)


@pytest.fixture
async def scenario_env(
    settings: Settings,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> AsyncIterator[ScenarioEnv]:
    upstream = ScenarioUpstream()
    upstream_client = httpx.AsyncClient(transport=upstream.transport())
    app = create_app(settings, http_client=upstream_client)
    try:
        async with app.router.lifespan_context(app):
            transport = StreamingASGITransport(app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                yield ScenarioEnv(
                    app=app,
                    client=client,
                    upstream=upstream,
                    settings=settings,
                    db_session=db_session,
                    frozen_clock=frozen_clock,
                )
    finally:
        await upstream_client.aclose()


# --- helpers ---


async def _login_admin(env: ScenarioEnv) -> None:
    now = clock.utcnow()
    password_hash = await asyncio.to_thread(hash_password, ADMIN_TEST_PASSWORD)
    credential = await env.db_session.get(AdminCredential, 1)
    if credential is None:
        env.db_session.add(AdminCredential(id=1, password_hash=password_hash, updated_at=now))
    else:
        credential.password_hash = password_hash
        credential.updated_at = now
    await env.db_session.commit()

    response = await env.client.post("/api/v1/auth/login", json={"password": ADMIN_TEST_PASSWORD})
    assert response.status_code == 204


async def _setup_provider_and_keys(
    env: ScenarioEnv,
    *,
    key_count: int,
    key_overrides: Sequence[dict[str, Any]] | None = None,
) -> tuple[Provider, list[tuple[LocalKey, str]], str]:
    cipher = CredentialCipher(env.settings.encryption_key.get_secret_value())
    ciphertext = cipher.encrypt(UPSTREAM_CREDENTIAL)
    provider = await make_provider(
        env.db_session,
        credential_ciphertext=ciphertext,
        credential_hint=credential_hint(UPSTREAM_CREDENTIAL),
    )
    pairs: list[tuple[LocalKey, str]] = []
    for index in range(key_count):
        values: dict[str, Any] = {"name": f"agent-{index}"}
        if key_overrides is not None and index < len(key_overrides):
            values.update(key_overrides[index])
        key, secret = await make_key(env.db_session, provider, **values)
        pairs.append((key, secret))
    await env.db_session.commit()
    return provider, pairs, ciphertext


def _auth_headers(secret: str) -> dict[str, str]:
    return {"authorization": f"Bearer {secret}"}


def _assert_clean_logs(
    caplog: pytest.LogCaptureFixture,
    secrets: Sequence[str],
    ciphertext: str,
    settings: Settings,
) -> None:
    for secret in secrets:
        assert secret not in caplog.text
    assert UPSTREAM_CREDENTIAL not in caplog.text
    assert ciphertext not in caplog.text
    assert settings.encryption_key.get_secret_value() not in caplog.text
    assert ADMIN_TEST_PASSWORD not in caplog.text


async def _wait_until(predicate: Callable[[], bool], message: str, wait_seconds: float = 3.0) -> None:
    deadline = time.monotonic() + wait_seconds
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError(message)
        await asyncio.sleep(0.005)


async def _collect(iterator: AsyncIterator[bytes], wait_seconds: float = 2.0) -> bytes:
    chunks: list[bytes] = []
    while True:
        try:
            chunk = await asyncio.wait_for(anext(iterator), timeout=wait_seconds)
        except StopAsyncIteration:
            break
        chunks.append(chunk)
    return b"".join(chunks)


async def _wait_for_logs(
    session: AsyncSession,
    request_ids: Sequence[uuid.UUID],
    wait_seconds: float = 5.0,
) -> list[RequestLog]:
    unique_ids = set(request_ids)
    statement = (
        select(RequestLog).where(RequestLog.id.in_(unique_ids)).execution_options(populate_existing=True)
    )
    deadline = time.monotonic() + wait_seconds
    while True:
        rows = list((await session.scalars(statement)).all())
        if len(rows) >= len(unique_ids):
            return rows
        if time.monotonic() >= deadline:
            raise AssertionError(f"expected {len(unique_ids)} request logs, found {len(rows)}")
        await asyncio.sleep(0.01)


@dataclass
class StreamTaskResult:
    index: int
    status_code: int
    request_id: str | None
    first_chunk: bytes
    rest: bytes


async def _stream_request_task(
    env: ScenarioEnv,
    *,
    index: int,
    secret: str,
    model: str,
    firsts: asyncio.Queue[tuple[int, bytes]],
    release: asyncio.Event,
) -> StreamTaskResult:
    request = env.client.build_request(
        "POST",
        "/v1/chat/completions",
        json={"model": model, "stream": True},
        headers=_auth_headers(secret),
    )
    response = await env.client.send(request, stream=True)
    try:
        if response.status_code != 200:
            body = await response.aread()
            raise AssertionError(f"stream request failed: {response.status_code} {body!r}")
        request_id = response.headers.get("x-droutey-request-id")
        iterator = response.aiter_bytes()
        first = await asyncio.wait_for(anext(iterator), timeout=2.0)
        await firsts.put((index, first))
        await release.wait()
        rest = await _collect(iterator)
        return StreamTaskResult(
            index=index,
            status_code=response.status_code,
            request_id=request_id,
            first_chunk=first,
            rest=rest,
        )
    finally:
        await response.aclose()


async def _start_held_streams(
    env: ScenarioEnv,
    *,
    secrets_by_owner: Sequence[str],
    models_by_owner: Sequence[str],
    owners: Sequence[int],
    first_event: bytes,
) -> tuple[list[asyncio.Task[StreamTaskResult]], asyncio.Event]:
    release = asyncio.Event()
    firsts: asyncio.Queue[tuple[int, bytes]] = asyncio.Queue()
    tasks = [
        asyncio.create_task(
            _stream_request_task(
                env,
                index=index,
                secret=secrets_by_owner[owner],
                model=models_by_owner[owner],
                firsts=firsts,
                release=release,
            )
        )
        for index, owner in enumerate(owners)
    ]
    await _wait_until(
        lambda: len(env.upstream.sessions) == len(owners),
        "streams did not reach upstream",
    )
    for session in env.upstream.sessions:
        session.send(first_event)

    received: dict[int, bytes] = {}
    for _ in range(len(owners)):
        index, chunk = await asyncio.wait_for(firsts.get(), timeout=5.0)
        received[index] = chunk
    assert len(received) == len(owners)
    assert all(chunk == first_event for chunk in received.values())
    return tasks, release


async def _complete_held_streams(
    env: ScenarioEnv,
    tasks: list[asyncio.Task[StreamTaskResult]],
    release: asyncio.Event,
    *,
    second_event: bytes,
    done_event: bytes | None,
) -> list[StreamTaskResult]:
    for session in env.upstream.sessions:
        session.send(second_event)
        if done_event is not None:
            session.send(done_event)
        session.finish()
    release.set()
    return list(await asyncio.wait_for(asyncio.gather(*tasks), timeout=5.0))


# --- scenarios ---


async def test_twenty_concurrent_streams_disable_one_key_aborts_only_its_streams(
    scenario_env: ScenarioEnv,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    await _login_admin(scenario_env)
    _, pairs, ciphertext = await _setup_provider_and_keys(scenario_env, key_count=3)
    models = ["model-a", "model-b", "model-c"]
    secrets = [pair[1] for pair in pairs]
    key_ids = [pair[0].id for pair in pairs]
    owners = [0] * 7 + [1] * 7 + [2] * 6
    assert len(owners) == 20

    first_event = _sse_event("first", marker="first")
    second_event = _sse_event("second", marker="second")
    tasks, release = await _start_held_streams(
        scenario_env,
        secrets_by_owner=secrets,
        models_by_owner=models,
        owners=owners,
        first_event=first_event,
    )

    disabled_key = pairs[1][0]
    disabled = await scenario_env.client.patch(
        f"/api/v1/keys/{disabled_key.id}",
        json={"status": "disabled"},
    )
    assert disabled.status_code == 200, disabled.text
    mutation = disabled.json()
    assert mutation["status"] == "disabled"
    assert mutation["aborted_requests"] == 7

    results = await _complete_held_streams(
        scenario_env,
        tasks,
        release,
        second_event=second_event,
        done_event=DONE_EVENT,
    )
    expected_abort = get_adapter("openai").stream_error_event(ErrorCode.KEY_DISABLED, "This key is disabled.")
    aborted_ids: list[uuid.UUID] = []
    success_ids: list[uuid.UUID] = []
    for result, owner in zip(results, owners, strict=True):
        assert result.status_code == 200
        assert result.first_chunk == first_event
        assert result.request_id is not None
        request_id = uuid.UUID(result.request_id)
        if owner == 1:
            assert result.rest == expected_abort
            assert second_event not in result.rest
            aborted_ids.append(request_id)
        else:
            assert result.rest == second_event + DONE_EVENT
            success_ids.append(request_id)
    assert len(aborted_ids) == 7
    assert len(success_ids) == 13
    assert all(session.closed for session in scenario_env.upstream.sessions)
    assert scenario_env.app.state.registry.snapshot() == []
    assert scenario_env.upstream.call_count == 20

    rejected = await scenario_env.client.post(
        "/v1/chat/completions",
        json={"model": "model-b", "messages": []},
        headers=_auth_headers(secrets[1]),
    )
    assert rejected.status_code == 403
    assert rejected.headers["x-droutey-error"] == "key_disabled"
    assert rejected.json()["error"]["code"] == "key_disabled"
    assert scenario_env.upstream.call_count == 20

    still_works = await scenario_env.client.post(
        "/v1/chat/completions",
        json={"model": "model-a", "messages": []},
        headers=_auth_headers(secrets[0]),
    )
    assert still_works.status_code == 200
    assert scenario_env.upstream.call_count == 21

    rows = await _wait_for_logs(scenario_env.db_session, aborted_ids + success_ids)
    assert len(rows) == 20
    by_id = {row.id: row for row in rows}
    for request_id in aborted_ids:
        log = by_id[request_id]
        assert log.outcome == Outcome.ABORTED.value
        assert log.error_code == "key_disabled"
        assert log.local_key_id == key_ids[1]
    for request_id in success_ids:
        log = by_id[request_id]
        assert log.outcome == Outcome.SUCCESS.value
        assert log.error_code is None
    for response in (rejected, still_works):
        for secret in secrets:
            assert secret not in response.text
    _assert_clean_logs(caplog, secrets, ciphertext, scenario_env.settings)


async def test_kill_switch_aborts_all_streams_rejects_new_requests_and_resume_works(
    scenario_env: ScenarioEnv,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    await _login_admin(scenario_env)
    _, pairs, ciphertext = await _setup_provider_and_keys(scenario_env, key_count=2)
    models = ["model-a", "model-b"]
    secrets = [pair[1] for pair in pairs]
    owners = [0, 1, 0, 1, 0, 1]

    first_event = _sse_event("first", marker="first")
    second_event = _sse_event("second", marker="second")
    tasks, release = await _start_held_streams(
        scenario_env,
        secrets_by_owner=secrets,
        models_by_owner=models,
        owners=owners,
        first_event=first_event,
    )

    suspended = await scenario_env.client.patch("/api/v1/settings", json={"proxy_enabled": False})
    assert suspended.status_code == 200, suspended.text
    suspend_body = suspended.json()
    assert suspend_body["proxy_enabled"] is False
    assert suspend_body["aborted_requests"] == 6

    results = await _complete_held_streams(
        scenario_env,
        tasks,
        release,
        second_event=second_event,
        done_event=DONE_EVENT,
    )
    expected_abort = get_adapter("openai").stream_error_event(
        ErrorCode.ROUTER_SUSPENDED, "The proxy is suspended."
    )
    aborted_ids: list[uuid.UUID] = []
    for result in results:
        assert result.status_code == 200
        assert result.first_chunk == first_event
        assert result.rest == expected_abort
        assert second_event not in result.rest
        assert result.request_id is not None
        aborted_ids.append(uuid.UUID(result.request_id))
    assert len(aborted_ids) == 6
    assert all(session.closed for session in scenario_env.upstream.sessions)
    assert scenario_env.app.state.registry.snapshot() == []
    assert scenario_env.upstream.call_count == 6

    for owner in (0, 1):
        for stream in (False, True):
            rejected = await scenario_env.client.post(
                "/v1/chat/completions",
                json={"model": models[owner], "stream": stream, "messages": []},
                headers=_auth_headers(secrets[owner]),
            )
            assert rejected.status_code == 403
            assert rejected.headers["x-droutey-error"] == "router_suspended"
            assert rejected.json()["error"]["code"] == "router_suspended"
    assert scenario_env.upstream.call_count == 6

    resumed = await scenario_env.client.patch("/api/v1/settings", json={"proxy_enabled": True})
    assert resumed.status_code == 200
    resume_body = resumed.json()
    assert resume_body["proxy_enabled"] is True
    assert resume_body["aborted_requests"] == 0

    after_resume_event = _sse_event("resumed", marker="resumed")
    post_task = asyncio.create_task(
        scenario_env.client.post(
            "/v1/chat/completions",
            json={"model": "model-a", "stream": True},
            headers=_auth_headers(secrets[0]),
        )
    )
    await _wait_until(
        lambda: len(scenario_env.upstream.sessions) == 7,
        "resumed stream did not reach upstream",
    )
    resumed_session = scenario_env.upstream.sessions[-1]
    resumed_session.send(after_resume_event)
    resumed_session.send(DONE_EVENT)
    resumed_session.finish()
    response = await asyncio.wait_for(post_task, timeout=5.0)
    assert response.status_code == 200
    assert response.content == after_resume_event + DONE_EVENT
    assert resumed_session.closed

    plain = await scenario_env.client.post(
        "/v1/chat/completions",
        json={"model": "model-b", "messages": []},
        headers=_auth_headers(secrets[1]),
    )
    assert plain.status_code == 200
    assert scenario_env.upstream.call_count == 8

    resumed_id = uuid.UUID(response.headers["x-droutey-request-id"])
    rows = await _wait_for_logs(scenario_env.db_session, [*aborted_ids, resumed_id])
    assert len(rows) == 7
    by_id = {row.id: row for row in rows}
    for request_id in aborted_ids:
        assert by_id[request_id].outcome == Outcome.ABORTED.value
        assert by_id[request_id].error_code == "router_suspended"
    assert by_id[resumed_id].outcome == Outcome.SUCCESS.value
    _assert_clean_logs(caplog, secrets, ciphertext, scenario_env.settings)


async def test_database_outage_fails_closed_with_503(
    scenario_env: ScenarioEnv,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _, pairs, ciphertext = await _setup_provider_and_keys(scenario_env, key_count=1)
    _, secret = pairs[0]

    original_factory = scenario_env.app.state.session_factory
    dead_engine = create_async_engine(
        "sqlite+aiosqlite:////nonexistent/droutey.db"
        if TESTING_SQLITE
        else "postgresql+asyncpg://droutey:droutey@127.0.0.1:1/droutey_test",
        poolclass=NullPool,
        connect_args={"timeout": 0.5},
    )
    scenario_env.app.state.session_factory = async_sessionmaker(dead_engine, expire_on_commit=False)
    try:
        response = await scenario_env.client.post(
            "/v1/chat/completions",
            json={"model": "model-a", "messages": []},
            headers=_auth_headers(secret),
        )
        assert response.status_code == 503
        assert response.headers["x-droutey-error"] == "service_unavailable"
        assert response.json()["error"]["code"] == "service_unavailable"
        assert scenario_env.upstream.call_count == 0
        assert secret not in response.text
        assert UPSTREAM_CREDENTIAL not in response.text
        assert "droutey:droutey" not in response.text

        request_id = uuid.UUID(response.headers["x-droutey-request-id"])
        rows = await _wait_for_logs(scenario_env.db_session, [request_id])
        assert rows[0].error_code == "service_unavailable"
        assert rows[0].http_status == 503
    finally:
        scenario_env.app.state.session_factory = original_factory
        await dead_engine.dispose()

    assert scenario_env.upstream.call_count == 0
    _assert_clean_logs(caplog, [secret], ciphertext, scenario_env.settings)


async def test_revoke_during_concurrent_bursts_blocks_everything_after_commit(
    scenario_env: ScenarioEnv,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    await _login_admin(scenario_env)
    _, pairs, ciphertext = await _setup_provider_and_keys(scenario_env, key_count=1)
    key, secret = pairs[0]
    gate = asyncio.Event()
    scenario_env.upstream.gate = gate
    headers = _auth_headers(secret)

    def _request() -> Any:
        return scenario_env.client.post(
            "/v1/chat/completions",
            json={"model": "model-a", "messages": []},
            headers=headers,
        )

    burst_size = 12
    in_flight = [asyncio.create_task(_request()) for _ in range(burst_size)]
    await _wait_until(
        lambda: (
            scenario_env.upstream.call_count == burst_size
            and len(scenario_env.app.state.registry.snapshot()) == burst_size
        ),
        "burst requests did not reach upstream",
    )

    revoked = await scenario_env.client.post(f"/api/v1/keys/{key.id}/revoke")
    assert revoked.status_code == 200, revoked.text
    revoke_body = revoked.json()
    assert revoke_body["status"] == "revoked"
    assert revoke_body["aborted_requests"] == burst_size

    in_flight_responses = await asyncio.wait_for(asyncio.gather(*in_flight), timeout=5.0)
    for response in in_flight_responses:
        assert response.status_code == 401
        assert response.headers["x-droutey-error"] == "key_revoked"
        assert response.json()["error"]["code"] == "key_revoked"
    assert scenario_env.upstream.call_count == burst_size
    gate.set()

    post_commit = [asyncio.create_task(_request()) for _ in range(20)]
    post_responses = await asyncio.wait_for(asyncio.gather(*post_commit), timeout=5.0)
    for response in post_responses:
        assert response.status_code == 401
        assert response.headers["x-droutey-error"] == "key_revoked"
        assert response.json()["error"]["code"] == "key_revoked"
    stream_rejected = await scenario_env.client.post(
        "/v1/chat/completions",
        json={"model": "model-a", "stream": True},
        headers=headers,
    )
    assert stream_rejected.status_code == 401
    assert stream_rejected.headers["x-droutey-error"] == "key_revoked"
    assert scenario_env.upstream.call_count == burst_size
    assert scenario_env.upstream.sessions == []
    assert scenario_env.app.state.registry.snapshot() == []

    rejected = await scenario_env.client.get("/api/v1/keys/" + str(key.id))
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "revoked"
    again = await scenario_env.client.post(f"/api/v1/keys/{key.id}/revoke")
    assert again.status_code == 200
    assert again.json()["aborted_requests"] == 0

    in_flight_ids = [uuid.UUID(response.headers["x-droutey-request-id"]) for response in in_flight_responses]
    post_ids = [uuid.UUID(response.headers["x-droutey-request-id"]) for response in post_responses]
    stream_id = uuid.UUID(stream_rejected.headers["x-droutey-request-id"])
    rows = await _wait_for_logs(scenario_env.db_session, [*in_flight_ids, *post_ids, stream_id])
    by_id = {row.id: row for row in rows}
    for request_id in in_flight_ids:
        log = by_id[request_id]
        assert log.outcome == Outcome.ABORTED.value
        assert log.error_code == "key_revoked"
        assert log.http_status == 401
        assert log.local_key_id == key.id
    for request_id in [*post_ids, stream_id]:
        log = by_id[request_id]
        assert log.outcome == Outcome.REJECTED.value
        assert log.error_code == "key_revoked"
        assert log.http_status == 401
        assert log.local_key_id == key.id
    _assert_clean_logs(caplog, [secret], ciphertext, scenario_env.settings)


async def test_recorder_under_load_writes_exactly_one_log_row_per_request(
    scenario_env: ScenarioEnv,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _, pairs, ciphertext = await _setup_provider_and_keys(
        scenario_env,
        key_count=2,
        key_overrides=[{}, {"status": KeyStatus.DISABLED}],
    )
    valid_key, valid_secret = pairs[0]
    disabled_key, disabled_secret = pairs[1]
    invalid_secrets = [generate_local_key() for _ in range(10)]
    valid_count = 40
    disabled_count = 10
    invalid_count = 10

    tasks: list[asyncio.Task[httpx.Response]] = []

    def _submit(secret: str) -> None:
        tasks.append(
            asyncio.create_task(
                scenario_env.client.post(
                    "/v1/chat/completions",
                    json={"model": "model-a", "messages": []},
                    headers=_auth_headers(secret),
                )
            )
        )

    for _ in range(valid_count):
        _submit(valid_secret)
    for _ in range(disabled_count):
        _submit(disabled_secret)
    for secret in invalid_secrets:
        _submit(secret)

    responses = await asyncio.wait_for(asyncio.gather(*tasks), timeout=10.0)
    assert len(responses) == valid_count + disabled_count + invalid_count == 60
    valid_responses = responses[:valid_count]
    disabled_responses = responses[valid_count : valid_count + disabled_count]
    invalid_responses = responses[valid_count + disabled_count :]

    for response in valid_responses:
        assert response.status_code == 200
    for response in disabled_responses:
        assert response.status_code == 403
        assert response.headers["x-droutey-error"] == "key_disabled"
        assert response.json()["error"]["code"] == "key_disabled"
    for response in invalid_responses:
        assert response.status_code == 401
        assert response.headers["x-droutey-error"] == "invalid_api_key"
        assert response.json()["error"]["code"] == "invalid_api_key"

    request_ids = [uuid.UUID(response.headers["x-droutey-request-id"]) for response in responses]
    assert len(set(request_ids)) == len(request_ids) == 60
    rows = await _wait_for_logs(scenario_env.db_session, request_ids, wait_seconds=10.0)
    assert len(rows) == 60
    assert {row.id for row in rows} == set(request_ids)
    total = await scenario_env.db_session.scalar(select(func.count()).select_from(RequestLog))
    assert total == 60
    assert scenario_env.app.state.usage_recorder.dropped == 0

    by_id = {row.id: row for row in rows}
    for request_id in request_ids[:valid_count]:
        log = by_id[request_id]
        assert log.outcome == Outcome.SUCCESS.value
        assert log.error_code is None
        assert log.http_status == 200
        assert log.local_key_id == valid_key.id
    for request_id in request_ids[valid_count : valid_count + disabled_count]:
        log = by_id[request_id]
        assert log.outcome == Outcome.REJECTED.value
        assert log.error_code == "key_disabled"
        assert log.http_status == 403
        assert log.local_key_id == disabled_key.id
    for request_id in request_ids[valid_count + disabled_count :]:
        log = by_id[request_id]
        assert log.outcome == Outcome.REJECTED.value
        assert log.error_code == "invalid_api_key"
        assert log.http_status == 401
        assert log.local_key_id is None

    counters = list(
        (
            await scenario_env.db_session.scalars(
                select(UsageCounter).execution_options(populate_existing=True)
            )
        ).all()
    )
    assert len(counters) == 2
    assert all(counter.requests == valid_count for counter in counters)

    response_text = "".join(response.text for response in responses)
    all_secrets = [valid_secret, disabled_secret, *invalid_secrets]
    for secret in all_secrets:
        assert secret not in response_text
    _assert_clean_logs(caplog, all_secrets, ciphertext, scenario_env.settings)
