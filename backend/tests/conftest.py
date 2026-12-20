"""Shared test fixtures.

Sections are owned by tasks; add fixtures only inside your task's section.
"""

import os
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI

from droutey import clock
from droutey.config import Settings, get_settings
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
