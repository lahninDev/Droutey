"""Integration tests for static UI serving and the SPA fallback (T-401, ARCHITECTURE §11.2)."""

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from droutey.main import create_app
from tests.conftest import make_settings

INDEX_MARKER = '<div id="root">Droutey test SPA</div>'


@pytest.fixture
def static_files(tmp_path: Path) -> Path:
    (tmp_path / "index.html").write_text(
        f"<!doctype html><html><body>{INDEX_MARKER}</body></html>",
        encoding="utf-8",
    )
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "app.js").write_text("console.log('droutey');", encoding="utf-8")
    return tmp_path


@pytest.fixture
async def static_client(
    static_files: Path,
    db_session: AsyncSession,
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(make_settings(static_dir=static_files))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


async def test_spa_routes_serve_index_html(static_client: httpx.AsyncClient) -> None:
    for path in ("/", "/keys/123", "/providers/abc/prices"):
        response = await static_client.get(path)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert INDEX_MARKER in response.text


async def test_built_asset_is_served(static_client: httpx.AsyncClient) -> None:
    response = await static_client.get("/assets/app.js")
    assert response.status_code == 200
    assert response.text == "console.log('droutey');"


async def test_precompressed_asset_served_when_gzip_accepted(
    static_client: httpx.AsyncClient, static_files: Path
) -> None:
    import gzip

    body = "console.log('droutey');"
    (static_files / "assets" / "app.js.gz").write_bytes(gzip.compress(body.encode()))
    gz = await static_client.get("/assets/app.js", headers={"Accept-Encoding": "gzip, br"})
    assert gz.status_code == 200
    assert gz.headers["content-encoding"] == "gzip"
    assert gz.headers["content-type"].startswith("text/javascript")
    assert gz.headers["vary"] == "Accept-Encoding"
    assert gz.text == body  # httpx decodes it
    assert gz.headers["cache-control"] == "public, max-age=31536000, immutable"

    plain = await static_client.get("/assets/app.js", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers
    assert plain.text == body
    refused = await static_client.get("/assets/app.js", headers={"Accept-Encoding": "gzip;q=0"})
    assert "content-encoding" not in refused.headers


async def test_index_is_revalidated_and_assets_are_immutable(static_client: httpx.AsyncClient) -> None:
    index = await static_client.get("/keys/123")
    assert index.headers["cache-control"] == "no-cache"
    asset = await static_client.get("/assets/app.js")
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"


async def test_health_route_is_not_shadowed_by_static_mount(static_client: httpx.AsyncClient) -> None:
    response = await static_client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_api_and_proxy_paths_do_not_fall_back_to_index(
    static_client: httpx.AsyncClient,
) -> None:
    api_response = await static_client.get("/api/does-not-exist")
    assert api_response.status_code == 404
    assert INDEX_MARKER not in api_response.text

    proxy_response = await static_client.get("/v1/does-not-exist")
    assert proxy_response.status_code == 401
    assert INDEX_MARKER not in proxy_response.text


async def test_missing_static_dir_returns_404(tmp_path: Path) -> None:
    app = create_app(make_settings(static_dir=tmp_path / "missing"))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/")
    assert response.status_code == 404
