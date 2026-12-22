"""Production upstream transport (ADR-032): aiohttp-backed httpx transport with strict error mapping.

``httpx_aiohttp`` maps most aiohttp errors to httpx ones but lets some escape (e.g.
``ClientResponseError`` for a malformed status line or an oversized header). Their messages echo
upstream bytes, so they are replaced here by httpx errors with fixed messages and no exception chain:
nothing from the upstream response can reach logs or tracebacks, and the forwarder's httpx error
handling (upstream_unreachable / stream_interrupted) applies as before.
"""

from collections.abc import AsyncIterator

import aiohttp
import httpx
from httpx_aiohttp import AiohttpTransport

_PROTOCOL_ERROR = "Upstream protocol error."


class _MappedStream(httpx.AsyncByteStream):
    def __init__(self, inner: httpx.AsyncByteStream) -> None:
        self._inner = inner

    async def __aiter__(self) -> AsyncIterator[bytes]:
        try:
            async for chunk in self._inner:
                yield chunk
        except aiohttp.ClientError:
            raise httpx.RemoteProtocolError(_PROTOCOL_ERROR) from None

    async def aclose(self) -> None:
        try:
            await self._inner.aclose()
        except aiohttp.ClientError:
            raise httpx.RemoteProtocolError(_PROTOCOL_ERROR) from None


class UpstreamTransport(AiohttpTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        try:
            response = await super().handle_async_request(request)
        except httpx.HTTPError:
            raise
        except aiohttp.ClientError:
            raise httpx.RemoteProtocolError(_PROTOCOL_ERROR) from None
        except ValueError:
            # aiohttp refuses to serialise invalid header values; nothing was sent.
            raise httpx.LocalProtocolError("Invalid upstream request.") from None
        stream = response.stream
        if isinstance(stream, httpx.AsyncByteStream):
            response.stream = _MappedStream(stream)
        return response
