"""Every admin endpoint needs a session unless it is listed here."""

import re
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from droutey.db import get_session
from droutey.services.auth import LoginThrottle

PUBLIC = {("POST", "/api/v1/auth/login")}


def _admin_operations(app: FastAPI) -> set[tuple[str, str]]:
    return {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if path not in {"/healthz", "/readyz"}
        for method in operations
    }


@pytest.fixture
def client(app: FastAPI) -> httpx.AsyncClient:
    # Without a cookie the check answers before it uses the session, so no database is needed.
    app.dependency_overrides[get_session] = lambda: None
    app.state.login_throttle = LoginThrottle()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def test_only_login_works_without_a_session(app: FastAPI, client: httpx.AsyncClient) -> None:
    operations = _admin_operations(app)
    assert len(operations) > 30
    public = set()
    async with client:
        for method, path in operations:
            response = await client.request(method, re.sub(r"\{\w+\}", str(uuid4()), path))
            if response.status_code != 401:
                public.add((method, path))
    assert public == PUBLIC


async def test_admin_api_is_versioned(app: FastAPI, client: httpx.AsyncClient) -> None:
    assert all(path.startswith("/api/v1/") for _, path in _admin_operations(app))
    async with client:
        assert (await client.get("/api/keys")).status_code == 404
