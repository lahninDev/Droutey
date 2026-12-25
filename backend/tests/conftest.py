"""Shared test fixtures.

Sections are owned by tasks; add fixtures only inside your task's section.
"""

import asyncio
import os
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi import FastAPI
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool
from starlette.types import Receive, Scope, Send

import droutey.db.models  # noqa: F401 - registers all tables on Base.metadata
from droutey import clock
from droutey.config import Settings, get_settings
from droutey.db import Base, create_sqlite_engine
from droutey.main import create_app
from tests.fakes.upstream import FakeUpstream

# --- core (T-101) ---

TEST_DATABASE_URL = os.environ.get(
    "DROUTEY_TEST_DATABASE_URL",
    "postgresql+asyncpg://droutey:droutey@127.0.0.1:5432/droutey_test",
)
TESTING_SQLITE = make_url(TEST_DATABASE_URL).get_backend_name() == "sqlite"
TEST_ENCRYPTION_KEY = Fernet.generate_key().decode()


@pytest.fixture(autouse=True)
def _isolate_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep a developer's exported DROUTEY_* variables out of tests."""
    for name in list(os.environ):
        if name.startswith("DROUTEY_") and name != "DROUTEY_TEST_DATABASE_URL":
            monkeypatch.delenv(name)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "database_url": TEST_DATABASE_URL,
        "encryption_key": TEST_ENCRYPTION_KEY,
        "cookie_secure": False,
        "log_level": "DEBUG",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """HTTP client bound to the app, with the lifespan running."""
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            yield c


@dataclass
class FrozenClock:
    now: datetime
    mono: float

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        self.mono += seconds


@pytest.fixture
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> FrozenClock:
    """Freeze droutey.clock. Use ``frozen_clock.advance(s)`` to move both clocks forward."""
    fc = FrozenClock(now=datetime(2026, 1, 15, 12, 0, tzinfo=UTC), mono=1_000.0)
    monkeypatch.setattr(clock, "_utcnow_impl", lambda: fc.now)
    monkeypatch.setattr(clock, "_monotonic_impl", lambda: fc.mono)
    return fc


# --- db (T-102) ---

BACKEND_DIR = Path(__file__).resolve().parents[1]


def make_test_engine() -> AsyncEngine:
    if TESTING_SQLITE:
        return create_sqlite_engine(TEST_DATABASE_URL)
    return create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)


@pytest.fixture(scope="session")
def _migrated_database() -> None:
    """Build the schema once per test session with the real migrations."""
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(config, "head")


@pytest.fixture
async def db_engine(_migrated_database: None) -> AsyncIterator[AsyncEngine]:
    """A clean database per test: empty every table, then re-seed router_settings."""
    engine = make_test_engine()
    async with engine.begin() as connection:
        if TESTING_SQLITE:
            for table in reversed(Base.metadata.sorted_tables):
                await connection.execute(table.delete())
        else:
            tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
            await connection.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))
        await connection.execute(
            text(
                "INSERT INTO router_settings (id, proxy_enabled, updated_at) "
                "VALUES (1, true, CURRENT_TIMESTAMP)"
            )
        )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def db_session(db_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        yield session


# --- admin auth (T-201) ---

ADMIN_TEST_PASSWORD = "admin-test-password-123"


@pytest.fixture
async def admin_client(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> AsyncIterator[httpx.AsyncClient]:
    """A client on the running app whose cookie jar holds a valid admin session."""
    import anyio

    from droutey.db.models import AdminCredential
    from droutey.security.passwords import hash_password

    now = clock.utcnow()
    password_hash = await anyio.to_thread.run_sync(hash_password, ADMIN_TEST_PASSWORD)
    credential = await db_session.get(AdminCredential, 1)
    if credential is None:
        db_session.add(AdminCredential(id=1, password_hash=password_hash, updated_at=now))
    else:
        credential.password_hash = password_hash
        credential.updated_at = now
    await db_session.commit()

    response = await client.post("/api/v1/auth/login", json={"password": ADMIN_TEST_PASSWORD})
    assert response.status_code == 204
    yield client


# --- SDK compat (T-306) ---


@dataclass
class LiveServer:
    app: FastAPI
    base_url: str
    upstream: FakeUpstream
    settings: Settings
    db_session: AsyncSession
    frozen_clock: FrozenClock
    request_paths: list[str]


class _CountingASGIApp:
    def __init__(self, app: FastAPI) -> None:
        self._app = app
        self.request_paths: list[str] = []

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            self.request_paths.append(scope["path"])
        await self._app(scope, receive, send)


class _TestUvicornServer(uvicorn.Server):
    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


@pytest.fixture
async def live_server(
    settings: Settings,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> AsyncIterator[LiveServer]:
    """Run Droutey under Uvicorn on a random localhost port with a fake upstream."""
    upstream = FakeUpstream()
    upstream_client = httpx.AsyncClient(transport=upstream.transport())
    app = create_app(settings, http_client=upstream_client)
    counting_app = _CountingASGIApp(app)
    config = uvicorn.Config(
        counting_app,
        host="127.0.0.1",
        port=0,
        log_config=None,
        access_log=False,
        lifespan="on",
        timeout_graceful_shutdown=5,
    )
    server = _TestUvicornServer(config)
    task = asyncio.create_task(server.serve())
    try:
        deadline = time.monotonic() + 5.0
        while not server.started:
            if task.done():
                await task
                raise AssertionError("Uvicorn exited before startup completed")
            if time.monotonic() >= deadline:
                raise AssertionError("Uvicorn did not start within 5 seconds")
            await asyncio.sleep(0.01)
        assert server.servers
        port = server.servers[0].sockets[0].getsockname()[1]
        yield LiveServer(
            app=app,
            base_url=f"http://127.0.0.1:{port}",
            upstream=upstream,
            settings=settings,
            db_session=db_session,
            frozen_clock=frozen_clock,
            request_paths=counting_app.request_paths,
        )
    finally:
        server.should_exit = True
        if not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
            except TimeoutError:
                task.cancel()
                with suppress(BaseException):
                    await task
        else:
            with suppress(BaseException):
                await task
        await upstream_client.aclose()
