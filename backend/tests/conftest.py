"""Shared test fixtures.

Sections are owned by tasks; add fixtures only inside your task's section.
"""

import os
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

import droutey.models  # noqa: F401 - registers all tables on Base.metadata
from droutey import clock
from droutey.config import Settings, get_settings
from droutey.db import Base
from droutey.main import create_app

# --- core (T-101) ---

TEST_DATABASE_URL = os.environ.get(
    "DROUTEY_TEST_DATABASE_URL",
    "postgresql+asyncpg://droutey:droutey@127.0.0.1:5432/droutey_test",
)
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


@pytest.fixture(scope="session")
def _migrated_database() -> None:
    """Build the schema once per test session with the real migrations."""
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(config, "head")


@pytest.fixture
async def db_engine(_migrated_database: None) -> AsyncIterator[AsyncEngine]:
    """A clean database per test: truncate everything, then re-seed router_settings."""
    engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    async with engine.begin() as connection:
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
