"""Application factory.

Run with:  uvicorn droutey.main:create_app --factory --host 0.0.0.0 --port 8000 --workers 1

There is deliberately no module-level ``app``: importing this module must not require configuration.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import APIRouter, FastAPI

from droutey import __version__
from droutey.config import Settings, get_settings
from droutey.errors import install_error_handlers
from droutey.logging import configure_logging

health_router = APIRouter(tags=["health"])


@health_router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. Never touches the database."""
    return {"status": "ok"}


@health_router.get("/readyz")
async def readyz() -> dict[str, str]:
    """Readiness. TODO(T-102): SELECT 1 against the database, 503 {"status": "unavailable"} on failure."""
    return {"status": "ok"}


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Startup order is fixed by docs/ARCHITECTURE.md §10. Each task adds its step in place:
    #   1. engine + single-instance advisory lock      (T-102)
    #   2. bootstrap admin password from env           (T-201)
    #   3. registry, limiters                          (T-107, T-302)
    #   4. shared HTTP client                          (T-304; an injected client is never closed here)
    #   5. usage recorder worker, maintenance task     (T-303)
    # Shutdown runs in reverse order.
    yield


def create_app(settings: Settings | None = None, *, http_client: httpx.AsyncClient | None = None) -> FastAPI:
    """Build the Droutey ASGI app.

    ``settings`` defaults to the environment. ``http_client`` lets tests inject an ``httpx.AsyncClient``
    with a fake upstream transport.
    """
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    docs_enabled = settings.enable_api_docs
    app = FastAPI(
        title="Droutey",
        version=__version__,
        lifespan=_lifespan,
        docs_url="/api/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs_enabled else None,
    )
    app.state.settings = settings
    app.state.http_client = http_client  # TODO(T-304): created in lifespan when not injected

    install_error_handlers(app)

    # --- routers (each task adds its include in its own line) ---
    app.include_router(health_router)

    return app
