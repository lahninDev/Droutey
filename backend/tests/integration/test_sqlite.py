"""SQLite-only behaviour: migrations, connection setup, instance lock and write concurrency (ADR-034).

Every test uses its own database file, so these run whichever database the suite is configured for.
"""

import asyncio
import logging
import os
import signal
import sqlite3
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from droutey import clock
from droutey.db import (
    InstanceLockError,
    acquire_instance_lock,
    create_engine_from_settings,
    create_sqlite_engine,
    session_factory,
)
from droutey.db.models import KeyStatus, LocalKey, RouterSettings
from tests.conftest import BACKEND_DIR, make_settings
from tests.factories import make_key, make_provider


def _alembic(database: Path) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{database}")
    return config


@pytest.fixture
def database(tmp_path: Path) -> Path:
    """A SQLite file migrated to head."""
    path = tmp_path / "droutey.db"
    command.upgrade(_alembic(path), "head")
    return path


@pytest.fixture
async def engine(database: Path) -> AsyncIterator[AsyncEngine]:
    engine = create_engine_from_settings(make_settings(database_url=f"sqlite+aiosqlite:///{database}"))
    try:
        yield engine
    finally:
        await engine.dispose()


# --- migrations ---


def _schema(path: Path) -> dict[str, str]:
    with closing(sqlite3.connect(path)) as connection:
        return dict(
            connection.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name")
        )


def test_head_schema_keeps_constraints_and_indexes(database: Path) -> None:
    schema = _schema(database)
    assert "ON DELETE CASCADE" in schema["usage_counters"]
    assert schema["usage_counters"].count("CONSTRAINT ck_usage_counters_period CHECK") == 1
    assert "ON DELETE SET NULL" in schema["request_logs"]
    assert "WHERE status <> 'revoked'" in schema["uq_local_keys_name_not_revoked"]
    for index in (
        "ix_request_logs_started_at",
        "ix_request_logs_local_key_id_started_at",
        "ix_request_logs_provider_id_started_at",
    ):
        assert "started_at DESC" in schema[index]
    tables = " ".join(sql for sql in schema.values() if sql.startswith("CREATE TABLE"))
    # Both types have numeric affinity in SQLite: money would become a float, an all-digit id a number.
    assert " NUMERIC" not in tables
    assert " UUID" not in tables


def test_models_match_migrations(database: Path) -> None:
    command.check(_alembic(database))


def test_downgrade_and_upgrade_keep_rows(database: Path) -> None:
    config = _alembic(database)
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute(
            "INSERT INTO request_logs (id, started_at, outcome, estimated_cost) "
            "VALUES ('12345678901234567890123456789012', '2026-01-01 00:00:00.000000', 'success', 100000)"
        )
    before = _schema(database)
    command.downgrade(config, "0002")
    assert "ON DELETE" not in _schema(database)["request_logs"]
    command.upgrade(config, "head")
    assert _schema(database) == before
    with closing(sqlite3.connect(database)) as connection:
        row = connection.execute(
            "SELECT id, estimated_cost, typeof(estimated_cost) FROM request_logs"
        ).fetchone()
    assert row == ("12345678901234567890123456789012", 100000, "integer")
    command.downgrade(config, "base")
    assert set(_schema(database)) == {"alembic_version"}


def test_failed_upgrade_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "droutey.db"
    config = _alembic(path)
    command.upgrade(config, "0001")
    before = _schema(path)

    def fail(self: object, *_: object) -> None:
        raise RuntimeError("disk trouble")

    monkeypatch.setattr("alembic.operations.batch.ApplyBatchImpl._create", fail)
    with pytest.raises(RuntimeError, match="disk trouble"):
        command.upgrade(config, "head")  # 0002 succeeds, 0003 fails
    assert _schema(path) == before


# --- connections ---


async def test_every_connection_is_configured(engine: AsyncEngine) -> None:
    connections = [await engine.connect() for _ in range(3)]
    try:
        for connection in connections:
            values = [
                (await connection.execute(text(f"PRAGMA {name}"))).scalar_one()
                for name in ("foreign_keys", "journal_mode", "synchronous", "busy_timeout")
            ]
            assert values == [1, "wal", 2, 10_000]
    finally:
        for connection in connections:
            await connection.close()


async def test_revoked_name_is_reusable_and_live_name_is_not(engine: AsyncEngine) -> None:
    factory = session_factory(engine)
    async with factory() as session:
        provider = await make_provider(session)
        key, _ = await make_key(session, provider, name="shared")
        await session.commit()
        with pytest.raises(IntegrityError):
            await make_key(session, provider, name="shared")
        await session.rollback()
        await session.refresh(key)
        key.status = KeyStatus.REVOKED
        await session.flush()
        await session.refresh(provider)
        await make_key(session, provider, name="shared")
        await session.commit()
        assert len((await session.scalars(select(LocalKey).where(LocalKey.name == "shared"))).all()) == 2


async def test_driver_never_logs_bound_values(engine: AsyncEngine, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    async with session_factory(engine)() as session:
        await make_provider(session, credential_ciphertext="throwaway-ciphertext-marker")
        await session.commit()
    assert "throwaway-ciphertext-marker" not in caplog.text


# --- write concurrency ---


async def test_read_then_write_survives_a_commit_in_between(engine: AsyncEngine) -> None:
    """A deferred transaction fails here with "database is locked", whatever the busy timeout."""
    factory = session_factory(engine)
    async with factory() as first, factory() as second:
        row = await first.get(RouterSettings, 1)
        assert row is not None
        await second.execute(update(RouterSettings).values(updated_at=clock.utcnow()))
        await second.commit()
        row.proxy_enabled = False
        await first.commit()
    async with factory() as check:
        assert await check.scalar(select(RouterSettings.proxy_enabled)) is False


async def test_many_read_then_write_transactions_all_commit(engine: AsyncEngine) -> None:
    factory = session_factory(engine)
    async with factory() as session:
        provider = await make_provider(session)
        key, _ = await make_key(session, provider, rpm_limit=1)
        await session.commit()
    key_id = key.id

    async def bump() -> None:
        async with factory() as session:
            assert await session.get(LocalKey, key_id) is not None
            await session.execute(
                update(LocalKey)
                .where(LocalKey.id == key_id)
                .values(rpm_limit=LocalKey.rpm_limit + 1)
                .execution_options(synchronize_session=False)
            )
            await session.commit()

    await asyncio.gather(*(bump() for _ in range(60)))
    async with factory() as session:
        assert await session.scalar(select(LocalKey.rpm_limit)) == 61


async def test_readers_are_not_blocked_and_writers_wait(engine: AsyncEngine) -> None:
    factory = session_factory(engine)
    async with factory() as writer, factory() as reader:
        await writer.execute(update(RouterSettings).values(proxy_enabled=False))
        assert await reader.scalar(select(RouterSettings.proxy_enabled)) is True  # last committed value

        async def second_writer() -> None:
            async with factory() as session:
                await session.execute(update(RouterSettings).values(updated_at=clock.utcnow()))
                await session.commit()

        waiting = asyncio.create_task(second_writer())
        await asyncio.sleep(0.05)
        assert not waiting.done()
        await writer.commit()
        await asyncio.wait_for(waiting, timeout=5)
        # The reader's session is still open but holds no snapshot: it sees the commit.
        assert await reader.scalar(select(RouterSettings.proxy_enabled)) is False


async def test_cancelled_write_releases_the_write_lock(engine: AsyncEngine) -> None:
    factory = session_factory(engine)
    wrote = asyncio.Event()

    async def cancelled_writer() -> None:
        async with factory() as session:
            await session.execute(update(RouterSettings).values(proxy_enabled=False))
            wrote.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(cancelled_writer())
    await wrote.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with factory() as session:
        await asyncio.wait_for(
            session.execute(update(RouterSettings).values(updated_at=clock.utcnow())), timeout=2
        )
        await session.commit()
        assert await session.scalar(select(RouterSettings.proxy_enabled)) is True


async def test_missing_directory_fails_instead_of_creating_a_database(tmp_path: Path) -> None:
    engine = create_sqlite_engine(f"sqlite+aiosqlite:///{tmp_path}/missing/droutey.db")
    with pytest.raises(OperationalError):
        async with engine.connect():
            pass
    await engine.dispose()


# --- instance lock ---


async def test_second_instance_on_the_same_file_is_refused(engine: AsyncEngine, database: Path) -> None:
    link = database.with_name("link.db")
    link.symlink_to(database)
    through_link = create_sqlite_engine(f"sqlite+aiosqlite:///{link}")
    holder = await acquire_instance_lock(engine)
    try:
        for contender in (engine, through_link):
            with pytest.raises(InstanceLockError):
                await acquire_instance_lock(contender)
    finally:
        await holder.close()
        await holder.close()  # idempotent
        await through_link.dispose()
    await (await acquire_instance_lock(engine)).close()


async def test_missing_file_locking_support_is_explained(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "fcntl", None)  # what Windows looks like to the import system
    with pytest.raises(RuntimeError, match="needs Linux or macOS"):
        await acquire_instance_lock(engine)


_HOLD_LOCK = """
import asyncio, sys
from droutey.db import acquire_instance_lock, create_sqlite_engine

async def main():
    holder = await acquire_instance_lock(create_sqlite_engine(sys.argv[1]))
    print("locked", flush=True)
    await asyncio.sleep(60)

asyncio.run(main())
"""


async def test_lock_is_released_when_the_process_is_killed(engine: AsyncEngine, database: Path) -> None:
    process = subprocess.Popen(  # noqa: ASYNC220, S603 - fixed arguments, short-lived helper
        [sys.executable, "-c", _HOLD_LOCK, f"sqlite+aiosqlite:///{database}"],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout is not None
        assert process.stdout.readline().strip() == "locked"
        with pytest.raises(InstanceLockError):
            await acquire_instance_lock(engine)
    finally:
        os.kill(process.pid, signal.SIGKILL)
        process.communicate()
    await (await acquire_instance_lock(engine)).close()


def test_migrations_run_while_the_instance_lock_is_held(database: Path) -> None:
    """docker/entrypoint.sh migrates before the app takes the lock; the two must not conflict."""
    engine = create_sqlite_engine(f"sqlite+aiosqlite:///{database}")
    holder = asyncio.run(acquire_instance_lock(engine))
    try:
        command.upgrade(_alembic(database), "head")
    finally:
        asyncio.run(holder.close())
