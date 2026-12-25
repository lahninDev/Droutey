"""Security properties of the production upstream client (ADR-032).

Runs a tiny aiohttp server on 127.0.0.1 (loopback only, no external network).
"""

import asyncio
import resource
from collections.abc import AsyncIterator

import httpx
import pytest
from aiohttp import web

from droutey.lifespan import build_upstream_client, raise_open_file_limit
from tests.conftest import make_settings


@pytest.fixture
async def origin() -> AsyncIterator[str]:
    seen: list[str] = []

    async def redirect(request: web.Request) -> web.Response:
        response = web.Response(status=302, headers={"Location": "/target"})
        response.set_cookie("session", "upstream-cookie")
        return response

    async def target(request: web.Request) -> web.Response:
        seen.append("target")
        return web.Response(text="followed")

    async def echo(request: web.Request) -> web.Response:
        return web.json_response(
            {"cookie": request.headers.get("Cookie"), "encoding": request.headers.get("Accept-Encoding")}
        )

    async def gzipped(request: web.Request) -> web.Response:
        return web.Response(body=b"\x1f\x8b-not-really-gzip", headers={"Content-Encoding": "gzip"})

    app = web.Application()
    app.add_routes(
        [
            web.get("/redirect", redirect),
            web.get("/target", target),
            web.get("/echo", echo),
            web.get("/gzip", gzipped),
        ]
    )
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


async def test_redirects_are_not_followed_and_cookies_are_not_kept(origin: str) -> None:
    client = build_upstream_client(make_settings())
    try:
        redirected = await client.get(origin + "/redirect", headers={"Authorization": "Bearer sk-upstream"})
        assert redirected.status_code == 302  # returned to the agent, credential never sent elsewhere
        assert len(client.cookies.jar) == 0
        # Droutey's forwarder builds requests itself and calls send(); check both paths.
        sent = await client.send(httpx.Request("GET", origin + "/echo"))
        assert sent.json()["cookie"] is None  # upstream cookies never shared between requests/keys
        assert sent.json()["encoding"] is None  # the transport injects no Accept-Encoding
        echoed = await client.get(origin + "/echo")
        assert echoed.json()["cookie"] is None
    finally:
        await client.aclose()


async def test_bodies_are_forwarded_undecoded(origin: str) -> None:
    client = build_upstream_client(make_settings())
    try:
        async with client.stream("GET", origin + "/gzip") as response:
            raw = b"".join([chunk async for chunk in response.aiter_raw()])
        assert raw == b"\x1f\x8b-not-really-gzip"
        assert response.headers["content-encoding"] == "gzip"
    finally:
        await client.aclose()


async def test_tls_verification_is_on() -> None:
    client = build_upstream_client(make_settings())
    try:
        transport = client._transport
        ssl_context = transport.ssl_context  # type: ignore[attr-defined]
        assert ssl_context.verify_mode.name == "CERT_REQUIRED"
        assert ssl_context.check_hostname is True
    finally:
        await client.aclose()


async def _raw_server(payload: bytes) -> tuple[asyncio.AbstractServer, str]:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(payload)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, f"http://127.0.0.1:{port}"


@pytest.mark.parametrize(
    "payload",
    [
        b"HTTP/1.1 200 OK\r\nX-Big: " + b"secret-upstream-bytes" * 600 + b"\r\n\r\n",
        b"NOT-HTTP secret-upstream-bytes\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nZZ secret-upstream-bytes\r\n",
    ],
)
async def test_malformed_upstream_responses_map_to_httpx_errors_without_upstream_bytes(
    payload: bytes,
) -> None:
    server, url = await _raw_server(payload)
    client = build_upstream_client(make_settings())
    try:
        with pytest.raises(httpx.TransportError) as exc_info:
            async with client.stream("POST", url + "/v1/chat/completions", content=b"{}") as response:
                async for _ in response.aiter_raw():
                    pass
        error = exc_info.value
        assert "secret-upstream-bytes" not in str(error)
        assert "secret-upstream-bytes" not in repr(error)
        assert error.__cause__ is None or "secret-upstream-bytes" not in str(error.__cause__)
    finally:
        await client.aclose()
        server.close()
        await server.wait_closed()


def test_open_file_limit_is_raised() -> None:
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    try:
        lowered = min(256, hard)
        resource.setrlimit(resource.RLIMIT_NOFILE, (lowered, hard))
        raise_open_file_limit(target=1024)
        new_soft, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
        assert new_soft == min(1024, hard)
    finally:
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
