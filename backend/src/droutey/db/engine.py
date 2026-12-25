"""Database engine and sessions (docs/ARCHITECTURE.md §2, §10; ADR-034)."""

import logging
from collections.abc import AsyncIterator
from typing import Any, Final

from fastapi import Request
from sqlalchemy import event, make_url, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from droutey.config import Settings

logger = logging.getLogger(__name__)

# One process (ADR-002): 30 connections cover bursts; PostgreSQL defaults to max_connections=100.
DB_POOL_SIZE: Final = 10
DB_POOL_OVERFLOW: Final = 20
DB_POOL_TIMEOUT_SECONDS: Final = 10
# How long a SQLite write waits for another writer before failing with "database is locked".
SQLITE_BUSY_TIMEOUT_SECONDS: Final = 10


def create_engine_from_settings(settings: Settings) -> AsyncEngine:
    # No pool_pre_ping (ADR-032): it cost a round trip per checkout. A connection broken by a database
    # restart fails its next statement, which fails closed (service_unavailable) and invalidates the pool.
    url = settings.database_url.get_secret_value()
    if make_url(url).get_backend_name() == "sqlite":
        return create_sqlite_engine(url)
    return create_async_engine(
        url,
        pool_size=DB_POOL_SIZE,
        max_overflow=DB_POOL_OVERFLOW,
        pool_timeout=DB_POOL_TIMEOUT_SECONDS,
    )


def create_sqlite_engine(url: str) -> AsyncEngine:
    """Engine for a SQLite file (ADR-034).

    ``isolation_level="IMMEDIATE"`` makes the driver run SELECTs in autocommit and emit
    ``BEGIN IMMEDIATE`` before the first write. Reads therefore see the latest commit, like PostgreSQL's
    READ COMMITTED, and never pin a snapshot. A transaction that reads and then writes waits for the write
    lock under ``busy_timeout``; a deferred transaction would fail at once with "database is locked" if
    another writer had committed in between.
    """
    # At DEBUG, aiosqlite logs every statement with its values, including key hashes and ciphertexts.
    logging.getLogger("aiosqlite").setLevel(logging.WARNING)
    engine = create_async_engine(
        url,
        pool_size=DB_POOL_SIZE,
        max_overflow=DB_POOL_OVERFLOW,
        pool_timeout=DB_POOL_TIMEOUT_SECONDS,
        connect_args={"timeout": SQLITE_BUSY_TIMEOUT_SECONDS, "isolation_level": "IMMEDIATE"},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _configure(dbapi_connection: Any, _: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            mode = cursor.fetchone()[0]
            # FULL syncs every commit: a revoked key or suspended proxy must survive a power loss.
            cursor.execute("PRAGMA synchronous=FULL")
        finally:
            cursor.close()
        if mode != "wal":
            logger.warning("SQLite WAL mode is unavailable on this filesystem; readers will block on writes")

    return engine


def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def check_connection(engine: AsyncEngine) -> None:
    """Run ``SELECT 1``; raises when the database cannot be reached."""
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: yield a session, and always roll back and close on exit.

    Routes own commits explicitly (ARCHITECTURE §2); this dependency never commits.
    """
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    session = factory()
    try:
        yield session
    finally:
        try:
            await session.rollback()
        finally:
            await session.close()
