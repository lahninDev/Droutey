"""Alembic environment: async engine and all ORM metadata (docs/ARCHITECTURE.md §3)."""

import asyncio
from logging.config import fileConfig
from typing import Any

from alembic import context
from sqlalchemy import Connection, event, pool
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

import droutey.db.models  # noqa: F401 - registers all tables on Base.metadata
from droutey.config import Settings
from droutey.db import SQLITE_BUSY_TIMEOUT_SECONDS, Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    configured = config.get_main_option("sqlalchemy.url")
    if configured:
        return configured
    return Settings().database_url.get_secret_value()


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _use_transactional_ddl(engine: AsyncEngine) -> None:
    """Run all SQLite migrations in one write transaction, so a failed upgrade changes nothing.

    Foreign keys stay off here: batch mode drops and recreates tables, and with enforcement on, dropping a
    parent table deletes its rows and cascades. ``foreign_key_check`` runs before the commit instead.
    """

    @event.listens_for(engine.sync_engine, "connect")
    def _configure(dbapi_connection: Any, _: Any) -> None:
        dbapi_connection.isolation_level = None  # the driver must not open or commit transactions itself
        cursor = dbapi_connection.cursor()
        cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_SECONDS * 1000}")
        cursor.execute("PRAGMA foreign_keys=OFF")
        cursor.close()

    @event.listens_for(engine.sync_engine, "begin")
    def _begin(connection: Connection) -> None:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def do_run_migrations(connection: Connection) -> None:
    is_sqlite = connection.dialect.name == "sqlite"
    options: dict[str, Any] = {"transactional_ddl": True, "render_as_batch": True} if is_sqlite else {}
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        **options,
    )
    with context.begin_transaction():
        context.run_migrations()
        if is_sqlite and connection.exec_driver_sql("PRAGMA foreign_key_check").first() is not None:
            raise RuntimeError("migration left rows that violate a foreign key; nothing was changed")


async def run_async_migrations() -> None:
    engine = create_async_engine(_database_url(), poolclass=pool.NullPool)
    if engine.dialect.name == "sqlite":
        _use_transactional_ddl(engine)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
