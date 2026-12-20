"""Fake upstream HTTP transport for integration tests (docs/DEVELOPMENT.md §4.3).

Inject with ``create_app(http_client=httpx.AsyncClient(transport=fake.transport()))``.
The fake records requests and exposes configurable status, body, streaming chunks, delays and errors.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Iterable
from typing import Any

import httpx


class _FakeChunkStream(httpx.AsyncByteStream):
    def __init__(
        self,
        chunks: list[bytes],
        *,
        delay: float,
        on_close: Callable[[], None],
    ) -> None:
        self._chunks = chunks
        self._delay = delay
        self._on_close = on_close
        self._closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            if self._delay > 0:
                await asyncio.sleep(self._delay)
            yield chunk

    async def aclose(self) -> None:
        if not self._closed:
            self._closed = True
            self._on_close()


class FakeUpstream:
    """Configurable fake upstream returned through an ``httpx.MockTransport``."""

    def __init__(
        self,
        *,
        status_code: int = 200,
        body: bytes | str | None = None,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
        chunks: Iterable[bytes | str] | None = None,
        chunk_delay: float = 0.0,
        delay: float = 0.0,
        gate: asyncio.Event | None = None,
        error: Exception | None = None,
    ) -> None:
        self.status_code = status_code
        if json_body is not None:
            self.body = json.dumps(json_body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        elif body is None:
            self.body = b"{}"
        elif isinstance(body, str):
            self.body = body.encode("utf-8")
        else:
            self.body = body
        self.headers = dict(headers) if headers is not None else {}
        self.chunks = (
            [chunk.encode("utf-8") if isinstance(chunk, str) else chunk for chunk in chunks]
            if chunks is not None
            else None
        )
        self.chunk_delay = chunk_delay
        self.delay = delay
        self.gate = gate
        self.error = error
        self.requests: list[httpx.Request] = []
        self.closed = False
        self.close_count = 0

    @property
    def call_count(self) -> int:
        return len(self.requests)

    @property
    def last_request(self) -> httpx.Request | None:
        return self.requests[-1] if self.requests else None

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _on_stream_close(self) -> None:
        self.closed = True
        self.close_count += 1

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.gate is not None:
            await self.gate.wait()
        if self.delay > 0:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        if self.chunks is not None:
            headers = dict(self.headers)
            if not any(name.lower() == "content-type" for name in headers):
                headers["content-type"] = "text/event-stream"
            stream = _FakeChunkStream(self.chunks, delay=self.chunk_delay, on_close=self._on_stream_close)
            return httpx.Response(self.status_code, headers=headers, stream=stream, request=request)
        return httpx.Response(self.status_code, headers=self.headers, content=self.body, request=request)
