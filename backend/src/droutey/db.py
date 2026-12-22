"""Database engine, sessions, and the single-instance advisory lock (docs/ARCHITECTURE.md §2, §10)."""

from collections.abc import AsyncIterator
from typing import Final

from fastapi import Request
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from droutey.config import Settings

# Deterministic constraint/index names keep Alembic autogenerate output reviewable.
NAMING_CONVENTION: Final = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

INSTANCE_LOCK_KEY: Final = 7230001
# One process (ADR-002): 30 connections cover bursts; PostgreSQL defaults to max_connections=100.
DB_POOL_SIZE: Final = 10
DB_POOL_OVERFLOW: Final = 20
DB_POOL_TIMEOUT_SECONDS: Final = 10


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class InstanceLockError(RuntimeError):
    """Another process already holds the single-instance advisory lock."""


def create_engine_from_settings(settings: Settings) -> AsyncEngine:
    # No pool_pre_ping (ADR-032): it cost a round trip per checkout. A connection broken by a database
    # restart fails its next statement, which fails closed (service_unavailable) and invalidates the pool.
    return create_async_engine(
        settings.database_url.get_secret_value(),
        pool_size=DB_POOL_SIZE,
        max_overflow=DB_POOL_OVERFLOW,
        pool_timeout=DB_POOL_TIMEOUT_SECONDS,
    )


def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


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


async def acquire_instance_lock(engine: AsyncEngine) -> AsyncConnection:
    """Acquire the process-wide PostgreSQL advisory lock, returning the holding connection.

    The session-level lock is held until the returned connection is actually closed (or the
    engine is disposed). Raises ``InstanceLockError`` when another instance holds it.
    """
    connection = await engine.connect()
    try:
        result = await connection.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": INSTANCE_LOCK_KEY}
        )
        acquired = bool(result.scalar_one())
    except BaseException:
        await connection.close()
        raise
    if not acquired:
        await connection.close()
        raise InstanceLockError("another Droutey instance is running")
    return connection
