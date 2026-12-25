"""Proxy request scope, non-streaming forwarding and managed SSE streaming (docs/ARCHITECTURE.md §7).

``RequestScope`` owns the per-request cleanup (concurrency slot, in-flight registry entry, usage
record) and is idempotent because cleanup can be reached from both the route handler and, for
streams, the response's ``__call__``. ``forward_non_stream`` races the upstream exchange against the
entry's abort event inside the request deadline and never retries (ADR-009).
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final
from uuid import UUID

import anyio
import httpx
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from droutey import clock
from droutey.errors import ERROR_STATUS, ErrorCode
from droutey.providers.base import (
    ProviderAdapter,
    StreamObserver,
    Usage,
    filter_response_headers,
)
from droutey.providers.sse import SSEParser
from droutey.proxy.accounting import Outcome, UsageRecord, UsageRecorder
from droutey.proxy.authz import AuthContext
from droutey.proxy.limits import ConcurrencyLimiter
from droutey.proxy.registry import ActiveRequest, ActiveRequestRegistry

logger = logging.getLogger(__name__)

MAX_ERROR_BODY_BYTES: Final = 1024 * 1024
# request_logs.model is VARCHAR(128); a client-supplied model longer than this would fail the usage
# INSERT and silently drop the whole record (no log row, no usage counter). Bound it at the storage edge.
MODEL_LOG_MAX_CHARS: Final = 128


def _loggable_model(model: str) -> str:
    """``model`` as the database can store it: bounded, without NUL characters or unpaired surrogates."""
    return model[:MODEL_LOG_MAX_CHARS].replace("\x00", "?").encode("utf-8", "replace").decode("utf-8")


def _elapsed_ms(started_monotonic: float) -> int:
    return max(0, int((clock.monotonic() - started_monotonic) * 1000))


_ABORT_MESSAGES: Final[Mapping[ErrorCode, str]] = {
    ErrorCode.ROUTER_SUSPENDED: "The proxy is suspended.",
    ErrorCode.PROVIDER_DISABLED: "This key's provider is disabled.",
    ErrorCode.KEY_DISABLED: "This key is disabled.",
    ErrorCode.KEY_REVOKED: "This key has been revoked.",
}


@dataclass(slots=True)
class RequestScope:
    """Mutable per-request state finalized exactly once by ``close()``."""

    request_id: UUID
    client_ip: str | None
    registry: ActiveRequestRegistry
    concurrency_limiter: ConcurrencyLimiter
    recorder: UsageRecorder
    started_at: datetime = field(default_factory=clock.utcnow)
    started_monotonic: float = field(default_factory=clock.monotonic)
    local_key_id: UUID | None = None
    provider_id: UUID | None = None
    endpoint: str | None = None
    model: str | None = None
    stream: bool = False
    outcome: Outcome = Outcome.INTERNAL_ERROR
    error_code: str | None = None
    http_status: int | None = None
    upstream_status: int | None = None
    ttfb_ms: int | None = None
    usage: Usage = field(default_factory=Usage)
    forwarded: bool = False
    billable: bool = False
    _concurrency_key_id: UUID | None = None
    _closed: bool = False

    def apply_context(self, ctx: AuthContext) -> None:
        self.local_key_id = ctx.key_id
        self.provider_id = ctx.provider_id
        self.endpoint = ctx.endpoint.name
        self.model = ctx.model
        self.stream = ctx.stream
        self.billable = ctx.endpoint.billable

    def mark_concurrency_acquired(self, key_id: UUID) -> None:
        self._concurrency_key_id = key_id

    async def close(self) -> None:
        """Release limits, unregister, and submit the usage record; safe to call more than once."""
        if self._closed:
            return
        self._closed = True
        if self._concurrency_key_id is not None:
            self.concurrency_limiter.release(self._concurrency_key_id)
            self._concurrency_key_id = None
        self.registry.unregister(self.request_id)
        duration_ms = _elapsed_ms(self.started_monotonic)
        record = UsageRecord(
            id=self.request_id,
            started_at=self.started_at,
            outcome=self.outcome,
            local_key_id=self.local_key_id,
            provider_id=self.provider_id,
            client_ip=self.client_ip,
            endpoint=self.endpoint,
            model=_loggable_model(self.model) if self.model is not None else None,
            stream=self.stream,
            error_code=self.error_code,
            http_status=self.http_status,
            upstream_status=self.upstream_status,
            duration_ms=duration_ms,
            ttfb_ms=self.ttfb_ms,
            input_tokens=self.usage.input_tokens,
            output_tokens=self.usage.output_tokens,
            cache_read_tokens=self.usage.cache_read_tokens,
            cache_write_tokens=self.usage.cache_write_tokens,
            usage_complete=self.usage.complete,
            forwarded=self.forwarded,
            billable=self.billable,
        )
        self.recorder.submit(record)


class _Aborted(Exception):
    def __init__(self, reason: ErrorCode) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ForwardResult:
    """Outcome of one non-streaming upstream exchange (response or Droutey-mapped failure)."""

    status_code: int
    headers: dict[str, str]
    body: bytes
    outcome: Outcome
    upstream_status: int | None
    error_code: ErrorCode | None = None
    error_message: str | None = None
    retry_after: int | None = None


def abort_message(reason: ErrorCode) -> str:
    return _ABORT_MESSAGES.get(reason, "Request aborted.")


def _error_result(code: ErrorCode, outcome: Outcome, message: str) -> ForwardResult:
    return ForwardResult(
        status_code=ERROR_STATUS[code],
        headers={},
        body=b"",
        outcome=outcome,
        upstream_status=None,
        error_code=code,
        error_message=message,
    )


def _deadline_result() -> ForwardResult:
    return _error_result(
        ErrorCode.DEADLINE_EXCEEDED,
        Outcome.DEADLINE_EXCEEDED,
        "Request deadline exceeded.",
    )


async def _read_capped(response: httpx.Response, limit: int) -> bytes:
    body = bytearray()
    async for chunk in response.aiter_bytes():
        remaining = limit - len(body)
        if remaining <= 0:
            break
        body.extend(chunk[:remaining])
        if len(body) >= limit:
            break
    return bytes(body)


async def _send_and_read(
    client: httpx.AsyncClient, request: httpx.Request
) -> tuple[int, dict[str, str], bytes]:
    response = await client.send(request, stream=True)
    try:
        if 200 <= response.status_code < 300:
            body = await response.aread()
        else:
            body = await _read_capped(response, MAX_ERROR_BODY_BYTES)
        headers = filter_response_headers(response.headers)
        return response.status_code, headers, body
    finally:
        await response.aclose()


async def _exchange(
    client: httpx.AsyncClient,
    request: httpx.Request,
    entry: ActiveRequest,
    timeout_seconds: float,
) -> tuple[int, dict[str, str], bytes]:
    exchange_task = asyncio.create_task(_send_and_read(client, request))
    abort_task = asyncio.create_task(entry.abort_event.wait())
    try:
        async with asyncio.timeout(timeout_seconds):
            done, _ = await asyncio.wait(
                {exchange_task, abort_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if abort_task in done:
                reason = entry.abort_reason
                raise _Aborted(reason if reason is not None else ErrorCode.SERVICE_UNAVAILABLE)
            return await exchange_task
    finally:
        for task in (exchange_task, abort_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(exchange_task, abort_task, return_exceptions=True)


async def forward_non_stream(
    client: httpx.AsyncClient,
    request: httpx.Request,
    *,
    entry: ActiveRequest,
    timeout_seconds: float,
) -> ForwardResult:
    """Send one upstream request, map failures per §7.2, and return the complete response body."""
    if entry.aborted:
        reason = entry.abort_reason if entry.abort_reason is not None else ErrorCode.SERVICE_UNAVAILABLE
        return _error_result(reason, Outcome.ABORTED, abort_message(reason))
    try:
        status_code, headers, body = await _exchange(client, request, entry, timeout_seconds)
    except _Aborted as exc:
        return _error_result(exc.reason, Outcome.ABORTED, abort_message(exc.reason))
    except TimeoutError:
        return _error_result(
            ErrorCode.DEADLINE_EXCEEDED,
            Outcome.DEADLINE_EXCEEDED,
            "Request deadline exceeded.",
        )
    except httpx.TimeoutException:
        return _error_result(
            ErrorCode.UPSTREAM_TIMEOUT,
            Outcome.UPSTREAM_TIMEOUT,
            "Upstream provider timed out.",
        )
    except httpx.TransportError:
        return _error_result(
            ErrorCode.UPSTREAM_UNREACHABLE,
            Outcome.UPSTREAM_UNREACHABLE,
            "Upstream provider is unreachable.",
        )
    outcome = Outcome.SUCCESS if 200 <= status_code < 300 else Outcome.UPSTREAM_ERROR
    return ForwardResult(
        status_code=status_code,
        headers=headers,
        body=body,
        outcome=outcome,
        upstream_status=status_code,
    )


@dataclass(frozen=True, slots=True)
class StreamOpenResult:
    """Either an open SSE upstream response or a fully read non-stream/error result."""

    response: httpx.Response | None = None
    result: ForwardResult | None = None


def _is_sse_response(response: httpx.Response) -> bool:
    content_type = str(response.headers.get("content-type") or "")
    return content_type.lower().startswith("text/event-stream")


async def _open_stream_exchange(
    client: httpx.AsyncClient,
    request: httpx.Request,
    entry: ActiveRequest,
    timeout_seconds: float,
) -> httpx.Response:
    send_task = asyncio.create_task(client.send(request, stream=True))
    abort_task = asyncio.create_task(entry.abort_event.wait())
    keep_response = False
    try:
        async with asyncio.timeout(timeout_seconds):
            done, _ = await asyncio.wait(
                {send_task, abort_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if abort_task in done:
                reason = entry.abort_reason
                raise _Aborted(reason if reason is not None else ErrorCode.SERVICE_UNAVAILABLE)
            response = await send_task
            keep_response = True
            return response
    finally:
        for task in (send_task, abort_task):
            if not task.done():
                task.cancel()
        results = await asyncio.gather(send_task, abort_task, return_exceptions=True)
        if not keep_response:
            for item in results:
                if isinstance(item, httpx.Response):
                    with suppress(Exception):
                        await item.aclose()


async def forward_stream(
    client: httpx.AsyncClient,
    request: httpx.Request,
    *,
    entry: ActiveRequest,
    deadline: float,
) -> StreamOpenResult:
    """Open an upstream stream; return an open SSE response or a complete result (§7.3 step 1)."""
    if entry.aborted:
        reason = entry.abort_reason if entry.abort_reason is not None else ErrorCode.SERVICE_UNAVAILABLE
        return StreamOpenResult(result=_error_result(reason, Outcome.ABORTED, abort_message(reason)))
    remaining = deadline - clock.monotonic()
    if remaining <= 0:
        return StreamOpenResult(result=_deadline_result())
    response: httpx.Response | None = None
    try:
        response = await _open_stream_exchange(client, request, entry, remaining)
        headers = filter_response_headers(response.headers)
        if 200 <= response.status_code < 300 and _is_sse_response(response):
            opened = response
            response = None
            return StreamOpenResult(response=opened)
        remaining = max(0.0, deadline - clock.monotonic())
        async with asyncio.timeout(remaining):
            if 200 <= response.status_code < 300:
                body = await response.aread()
                outcome = Outcome.SUCCESS
            else:
                body = await _read_capped(response, MAX_ERROR_BODY_BYTES)
                outcome = Outcome.UPSTREAM_ERROR
        return StreamOpenResult(
            result=ForwardResult(
                status_code=response.status_code,
                headers=headers,
                body=body,
                outcome=outcome,
                upstream_status=response.status_code,
            )
        )
    except _Aborted as exc:
        return StreamOpenResult(result=_error_result(exc.reason, Outcome.ABORTED, abort_message(exc.reason)))
    except TimeoutError:
        return StreamOpenResult(result=_deadline_result())
    except httpx.TimeoutException:
        return StreamOpenResult(
            result=_error_result(
                ErrorCode.UPSTREAM_TIMEOUT,
                Outcome.UPSTREAM_TIMEOUT,
                "Upstream provider timed out.",
            )
        )
    except httpx.TransportError:
        return StreamOpenResult(
            result=_error_result(
                ErrorCode.UPSTREAM_UNREACHABLE,
                Outcome.UPSTREAM_UNREACHABLE,
                "Upstream provider is unreachable.",
            )
        )
    finally:
        if response is not None:
            with suppress(Exception):
                await response.aclose()


class ManagedStreamingResponse(StreamingResponse):
    """SSE response that owns all streaming cleanup in ``__call__``'s ``finally`` (ARCHITECTURE §7.3)."""

    def __init__(
        self,
        *,
        upstream: httpx.Response,
        scope: RequestScope,
        adapter: ProviderAdapter,
        observer: StreamObserver,
        entry: ActiveRequest,
        deadline: float,
    ) -> None:
        headers = filter_response_headers(upstream.headers)
        headers["cache-control"] = "no-cache"
        headers["x-accel-buffering"] = "no"
        self._upstream = upstream
        self._scope = scope
        self._adapter = adapter
        self._observer = observer
        self._entry = entry
        self._deadline = deadline
        self._parser = SSEParser()
        self._finalized = False
        self._status_code = 200
        scope.http_status = self._status_code
        scope.upstream_status = upstream.status_code
        super().__init__(
            content=self._iterate(),
            status_code=self._status_code,
            headers=headers,
        )

    def _terminal(self) -> tuple[ErrorCode, str, Outcome] | None:
        if self._entry.aborted:
            reason = (
                self._entry.abort_reason
                if self._entry.abort_reason is not None
                else ErrorCode.SERVICE_UNAVAILABLE
            )
            return reason, abort_message(reason), Outcome.ABORTED
        if clock.monotonic() > self._deadline:
            return (
                ErrorCode.DEADLINE_EXCEEDED,
                "Request deadline exceeded.",
                Outcome.DEADLINE_EXCEEDED,
            )
        return None

    def _finish(self, outcome: Outcome, code: ErrorCode | None) -> None:
        self._scope.outcome = outcome
        self._scope.error_code = code.value if code is not None else None
        self._scope.http_status = self._status_code
        self._scope.usage = self._observer.usage()
        self._finalized = True

    def _emit(self, chunk: bytes) -> bytes:
        if self._scope.ttfb_ms is None:
            self._scope.ttfb_ms = _elapsed_ms(self._scope.started_monotonic)
        return chunk

    def _emit_terminal(self, terminal: tuple[ErrorCode, str, Outcome]) -> bytes:
        code, message, outcome = terminal
        self._finish(outcome, code)
        return self._emit(self._adapter.stream_error_event(code, message))

    async def _iterate(self) -> AsyncIterator[bytes]:
        try:
            async for chunk in self._upstream.aiter_bytes():
                terminal = self._terminal()
                if terminal is not None:
                    yield self._emit_terminal(terminal)
                    return
                for event in self._parser.feed(chunk):
                    forwarded = self._observer.on_event(event)
                    if forwarded is not None:
                        yield self._emit(forwarded)
                terminal = self._terminal()
                if terminal is not None:
                    yield self._emit_terminal(terminal)
                    return
            remainder = self._parser.flush()
            if remainder:
                terminal = self._terminal()
                if terminal is not None:
                    yield self._emit_terminal(terminal)
                    return
                yield self._emit(remainder)
            self._finish(Outcome.SUCCESS, None)
        except asyncio.CancelledError:
            raise
        except httpx.HTTPError:
            self._finish(Outcome.STREAM_INTERRUPTED, ErrorCode.STREAM_INTERRUPTED)
            yield self._emit(
                self._adapter.stream_error_event(
                    ErrorCode.STREAM_INTERRUPTED,
                    "Upstream stream was interrupted.",
                )
            )
        except Exception:
            logger.exception(
                "unhandled streaming error",
                extra={"request_id": str(self._scope.request_id)},
            )
            self._finish(Outcome.INTERNAL_ERROR, ErrorCode.INTERNAL_ERROR)
            yield self._emit(self._adapter.stream_error_event(ErrorCode.INTERNAL_ERROR, "Internal error."))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            if not self._finalized:
                self._scope.outcome = Outcome.CLIENT_DISCONNECTED
                self._scope.error_code = None
            self._scope.usage = self._observer.usage()
            with anyio.CancelScope(shield=True):
                try:
                    await self._upstream.aclose()
                except Exception:
                    logger.warning(
                        "failed to close upstream streaming response",
                        extra={"request_id": str(self._scope.request_id)},
                    )
                finally:
                    await self._scope.close()
