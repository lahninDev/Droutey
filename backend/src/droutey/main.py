"""Application factory.

Run with:  uvicorn droutey.main:create_app --factory --host 0.0.0.0 --port 8000 --workers 1

There is deliberately no module-level ``app``: importing this module must not require configuration.
"""

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import NoReturn

import httpx
from fastapi import APIRouter, FastAPI, Request, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from droutey import __version__
from droutey.config import Settings, get_settings
from droutey.db import (
    InstanceLockError,
    acquire_instance_lock,
    create_engine_from_settings,
    session_factory,
)
from droutey.errors import install_error_handlers
from droutey.logging import configure_logging
from droutey.proxy.registry import ActiveRequestRegistry

logger = logging.getLogger(__name__)

health_router = APIRouter(tags=["health"])


@health_router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. Never touches the database."""
    return {"status": "ok"}


@health_router.get("/readyz")
async def readyz(request: Request, response: Response) -> dict[str, str]:
    """Readiness: SELECT 1 must succeed within 2 s (ARCHITECTURE §12)."""
    engine = getattr(request.app.state, "engine", None)
    if engine is None:
        response.status_code = 503
        return {"status": "unavailable"}
    try:
        async with asyncio.timeout(2):
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
    except Exception:
        logger.warning("readiness check failed")
        response.status_code = 503
        return {"status": "unavailable"}
    return {"status": "ok"}


def _exit_duplicate_instance() -> NoReturn:
    logger.error("another Droutey instance is running; refusing to start")
    os._exit(1)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Startup order is fixed by docs/ARCHITECTURE.md §10. Each task adds its step in place:
    #   1. engine + single-instance advisory lock      (T-102)
    #   2. bootstrap admin password from env           (T-201)
    #   3. registry, limiters                          (T-107, T-302)
    #   4. shared HTTP client                          (T-304; an injected client is never closed here)
    #   5. usage recorder worker, maintenance task     (T-303)
    # Shutdown runs in reverse order.
    settings: Settings = app.state.settings
    engine = create_engine_from_settings(settings)
    app.state.engine = engine
    app.state.session_factory = session_factory(engine)
    lock_connection: AsyncConnection | None = None
    try:
        try:
            lock_connection = await acquire_instance_lock(engine)
        except InstanceLockError:
            _exit_duplicate_instance()
        app.state.lock_connection = lock_connection
        app.state.registry = ActiveRequestRegistry()
        yield
    finally:
        if lock_connection is not None:
            await lock_connection.close()
        await engine.dispose()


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
