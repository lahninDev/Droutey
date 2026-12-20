from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from droutey import __version__
from droutey.main import create_app
from tests.conftest import make_settings


@asynccontextmanager
async def _lifespan_free_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """Drive the app without its lifespan so the unit suite stays database-free."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


async def test_healthz(app: FastAPI) -> None:
    async with _lifespan_free_client(app) as client:
        r = await client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


async def test_readyz_without_database_is_unavailable(app: FastAPI) -> None:
    async with _lifespan_free_client(app) as client:
        r = await client.get("/readyz")
    assert r.status_code == 503
    assert r.json() == {"status": "unavailable"}


async def test_api_docs_disabled_by_default(app: FastAPI) -> None:
    async with _lifespan_free_client(app) as client:
        assert (await client.get("/api/docs")).status_code == 404
        assert (await client.get("/api/openapi.json")).status_code == 404


async def test_api_docs_can_be_enabled() -> None:
    app = create_app(make_settings(enable_api_docs=True))
    async with _lifespan_free_client(app) as client:
        r = await client.get("/api/openapi.json")
    assert r.status_code == 200
    assert r.json()["info"]["version"] == __version__
