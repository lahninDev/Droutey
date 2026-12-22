"""Application factory.

Run with:  uvicorn droutey.main:create_app --factory --host 0.0.0.0 --port 8000 --workers 1

There is deliberately no module-level ``app``: importing this module must not require configuration.
"""

import asyncio
import http.cookiejar
import logging
import os
import resource
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Final, NoReturn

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
from droutey.proxy.upstream_transport import UpstreamTransport
from droutey.services.auth import LoginThrottle, bootstrap_password_from_env
from droutey.services.maintenance import maintenance_loop

logger = logging.getLogger(__name__)

# No ceiling below what one process can serve; idle connections are reused (TLS handshakes are costly).
OPEN_FILE_TARGET: Final = 65_536
UPSTREAM_LIMITS: Final = httpx.Limits(
    max_connections=2000, max_keepalive_connections=2000, keepalive_expiry=60.0
)


def raise_open_file_limit(target: int = OPEN_FILE_TARGET) -> None:
    """Raise the soft RLIMIT_NOFILE towards the hard limit (Docker's default soft limit is 1024).

    Each proxied stream holds two sockets (agent + upstream), so 1024 caps a process near 500 streams.
    """
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        wanted = target if hard == resource.RLIM_INFINITY else min(target, hard)
        if soft != resource.RLIM_INFINITY and soft < wanted:
            resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))
    except (ValueError, OSError):
        logger.warning("could not raise the open file limit")


def build_upstream_client(settings: Settings) -> httpx.AsyncClient:
    """The shared upstream client (ADR-032): aiohttp-backed httpx transport.

    The transport never follows redirects, keeps no cookies (``DummyCookieJar``), verifies TLS and
    forwards bodies undecoded; ``trust_env=False`` ignores ``HTTP(S)_PROXY``/``.netrc``.
    """
    client = httpx.AsyncClient(
        timeout=httpx.Timeout(
            connect=settings.upstream_connect_timeout,
            read=settings.upstream_read_timeout,
            write=60.0,
            pool=10.0,
        ),
        transport=UpstreamTransport(limits=UPSTREAM_LIMITS),
        follow_redirects=False,
        trust_env=False,
    )
    # httpx keeps its own cookie jar per client: refuse every cookie so nothing an upstream sets is
    # stored or ever sent with another key's request.
    client.cookies.jar.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))
    return client


_SPA_EXCLUDED_SEGMENTS = frozenset({"api", "v1", "healthz", "readyz"})


_IMMUTABLE_CACHE = "public, max-age=31536000, immutable"


def _accepts_gzip(scope: Scope) -> bool:
    for name, value in scope.get("headers", []):
        if name != b"accept-encoding":
            continue
        for part in value.decode("latin-1").lower().split(","):
            token, _, params = part.strip().partition(";")
            if token.strip() in ("gzip", "*"):
                quality = params.strip()
                return not (quality.startswith("q=") and quality[2:].strip() in ("0", "0.0", "0.00", "0.000"))
    return False


class _SPAStaticFiles(StaticFiles):
    """Serve built assets, falling back to index.html for client-side routes (ARCHITECTURE §11.2).

    Static files only (never ``/v1`` or ``/api``): a precompressed ``<file>.gz`` written at build time is
    served when the client accepts gzip; content-hashed ``assets/`` are cacheable for a year, everything
    else (index.html) must be revalidated.
    """

    async def get_response(self, path: str, scope: Scope) -> Response:
        first_segment = path.lstrip("/").split("/", 1)[0]
        if first_segment in _SPA_EXCLUDED_SEGMENTS:
            raise HTTPException(status_code=404)
        if scope["method"] not in ("GET", "HEAD"):
            return await super().get_response(path, scope)
        served = path
        try:
            response = await self._maybe_gzip(path, scope)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            served = "index.html"
            response = await self._maybe_gzip(served, scope)
        is_asset = served.lstrip("/").startswith("assets/")
        response.headers["cache-control"] = _IMMUTABLE_CACHE if is_asset else "no-cache"
        return response

    async def _maybe_gzip(self, path: str, scope: Scope) -> Response:
        original = await super().get_response(path, scope)
        if original.status_code != 200 or not _accepts_gzip(scope) or path.endswith(".gz"):
            if original.status_code == 200:
                original.headers.setdefault("vary", "Accept-Encoding")
            return original
        try:
            compressed = await super().get_response(path + ".gz", scope)
        except HTTPException:
            original.headers.setdefault("vary", "Accept-Encoding")
            return original
        if compressed.status_code != 200:
            return original
        compressed.headers["content-type"] = original.headers.get("content-type", "application/octet-stream")
        compressed.headers["content-encoding"] = "gzip"
        compressed.headers["vary"] = "Accept-Encoding"
        return compressed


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
            raise_open_file_limit()
            owned_http_client = build_upstream_client(settings)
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
