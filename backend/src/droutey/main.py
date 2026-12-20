"""Application factory.

Run with:  uvicorn droutey.main:create_app --factory --host 0.0.0.0 --port 8000 --workers 1

There is deliberately no module-level ``app``: importing this module must not require configuration.
"""

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import NoReturn

import httpx
from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection
from starlette.exceptions import HTTPException
from starlette.types import Scope

from droutey import __version__
from droutey.admin.deps import AdminBodyLimitMiddleware
from droutey.admin.routes_auth import router as auth_router
from droutey.admin.routes_keys import router as keys_router
from droutey.admin.routes_prices import router as prices_router
from droutey.admin.routes_providers import router as providers_router
from droutey.admin.routes_settings import router as settings_router
from droutey.admin.routes_templates import router as templates_router
from droutey.admin.routes_usage import router as usage_router
from droutey.config import Settings, get_settings
from droutey.db import (
    InstanceLockError,
    acquire_instance_lock,
    create_engine_from_settings,
    session_factory,
)
from droutey.errors import install_error_handlers
from droutey.logging import configure_logging
from droutey.proxy.accounting import UsageRecorder
from droutey.proxy.limits import ConcurrencyLimiter, RateLimiter  # T-302
from droutey.proxy.registry import ActiveRequestRegistry
from droutey.proxy.routes import router as proxy_router  # T-304
from droutey.services.auth import LoginThrottle, bootstrap_password_from_env
from droutey.services.maintenance import maintenance_loop

logger = logging.getLogger(__name__)

_SPA_EXCLUDED_SEGMENTS = frozenset({"api", "v1", "healthz", "readyz"})


class _SPAStaticFiles(StaticFiles):
    """Serve built assets, falling back to index.html for client-side routes (ARCHITECTURE §11.2)."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        first_segment = path.lstrip("/").split("/", 1)[0]
        if first_segment in _SPA_EXCLUDED_SEGMENTS:
            raise HTTPException(status_code=404)
        if scope["method"] in ("GET", "HEAD"):
            try:
                return await super().get_response(path, scope)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                return await super().get_response("index.html", scope)
        return await super().get_response(path, scope)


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
    # --- T-303: usage recorder and maintenance (lifespan) ---
    usage_recorder: UsageRecorder | None = None
    maintenance_task: asyncio.Task[None] | None = None
    # --- end T-303 ---
    # --- T-304: shared upstream HTTP client (lifespan) ---
    owned_http_client: httpx.AsyncClient | None = None
    # --- end T-304 ---
    try:
        try:
            lock_connection = await acquire_instance_lock(engine)
        except InstanceLockError:
            _exit_duplicate_instance()
        app.state.lock_connection = lock_connection
        if settings.admin_password is not None:
            async with app.state.session_factory() as bootstrap_session:
                if await bootstrap_password_from_env(bootstrap_session, settings):
                    await bootstrap_session.commit()
        app.state.registry = ActiveRequestRegistry()
        app.state.login_throttle = LoginThrottle()
        # --- T-302: rate and concurrency limiters (startup) ---
        app.state.rate_limiter = RateLimiter()
        app.state.concurrency_limiter = ConcurrencyLimiter()
        # --- end T-302 ---
        # --- T-304: shared upstream HTTP client (startup) ---
        if app.state.http_client is None:
            owned_http_client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    connect=settings.upstream_connect_timeout,
                    read=settings.upstream_read_timeout,
                    write=60.0,
                    pool=10.0,
                ),
                limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
                follow_redirects=False,
            )
            app.state.http_client = owned_http_client
        # --- end T-304 ---
        # --- T-303: usage recorder and maintenance task (startup) ---
        usage_recorder = UsageRecorder(app.state.session_factory)
        usage_recorder.start()
        app.state.usage_recorder = usage_recorder
        maintenance_ready = asyncio.Event()
        maintenance_task = asyncio.create_task(
            maintenance_loop(
                app.state.session_factory,
                settings,
                startup_done=maintenance_ready,
            ),
            name="droutey-maintenance",
        )
        await maintenance_ready.wait()
        # --- end T-303 ---
        yield
    finally:
        # --- T-303: stop background tasks before disposing the engine (shutdown) ---
        if maintenance_task is not None:
            maintenance_task.cancel()
            with suppress(asyncio.CancelledError):
                await maintenance_task
        if usage_recorder is not None:
            await usage_recorder.drain(5.0)
        # --- end T-303 ---
        # --- T-304: close owned upstream HTTP client (shutdown) ---
        if owned_http_client is not None:
            await owned_http_client.aclose()
            if app.state.http_client is owned_http_client:
                app.state.http_client = None
        # --- end T-304 ---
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
    app.state.http_client = http_client  # T-304: created in lifespan when not injected

    app.add_middleware(AdminBodyLimitMiddleware, max_bytes=settings.admin_max_request_bytes)
    install_error_handlers(app)

    # --- routers (each task adds its include in its own line) ---
    app.include_router(health_router)
    app.include_router(auth_router)  # T-201
    app.include_router(settings_router)  # T-202
    app.include_router(providers_router)  # T-203
    app.include_router(keys_router)  # T-204
    app.include_router(prices_router)  # T-205
    app.include_router(usage_router)  # T-206
    app.include_router(templates_router)  # model templates
    app.include_router(proxy_router)  # T-304

    # --- T-401: static UI mount with SPA fallback (keep last) ---
    if settings.static_dir.is_dir():
        app.mount("/", _SPAStaticFiles(directory=settings.static_dir, html=True), name="frontend")
    # --- end T-401 ---

    return app
