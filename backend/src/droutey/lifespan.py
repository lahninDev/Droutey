"""Startup and shutdown: everything that lives as long as the process (ARCHITECTURE §10)."""

import asyncio
import http.cookiejar
import logging
import os
import resource
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Final, NoReturn

import httpx
from fastapi import FastAPI

from droutey.config import Settings
from droutey.db import (
    InstanceLock,
    InstanceLockError,
    acquire_instance_lock,
    create_engine_from_settings,
    session_factory,
)
from droutey.proxy.accounting import UsageRecorder
from droutey.proxy.limits import ConcurrencyLimiter, RateLimiter
from droutey.proxy.registry import ActiveRequestRegistry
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


def _exit_duplicate_instance() -> NoReturn:
    logger.error("another Droutey instance is running; refusing to start")
    os._exit(1)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Startup order is fixed by docs/ARCHITECTURE.md §10:
    #   1. engine + single-instance lock
    #   2. bootstrap admin password from env
    #   3. registry, limiters
    #   4. shared HTTP client (an injected client is never closed here)
    #   5. usage recorder worker, maintenance task
    # Shutdown runs in reverse order.
    settings: Settings = app.state.settings
    engine = create_engine_from_settings(settings)
    app.state.engine = engine
    app.state.session_factory = session_factory(engine)
    lock_connection: InstanceLock | None = None
    usage_recorder: UsageRecorder | None = None
    maintenance_task: asyncio.Task[None] | None = None
    owned_http_client: httpx.AsyncClient | None = None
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
        app.state.rate_limiter = RateLimiter()
        app.state.concurrency_limiter = ConcurrencyLimiter()
        if app.state.http_client is None:
            raise_open_file_limit()
            owned_http_client = build_upstream_client(settings)
            app.state.http_client = owned_http_client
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
        yield
    finally:
        if maintenance_task is not None:
            maintenance_task.cancel()
            with suppress(asyncio.CancelledError):
                await maintenance_task
        if usage_recorder is not None:
            await usage_recorder.drain(5.0)
        if owned_http_client is not None:
            await owned_http_client.aclose()
            if app.state.http_client is owned_http_client:
                app.state.http_client = None
        if lock_connection is not None:
            await lock_connection.close()
        await engine.dispose()
