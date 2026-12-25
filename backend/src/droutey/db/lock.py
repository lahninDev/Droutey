"""The single-instance lock (docs/ARCHITECTURE.md §10; ADR-002, ADR-034)."""

import os
from typing import Final, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

INSTANCE_LOCK_KEY: Final = 7230001


class InstanceLockError(RuntimeError):
    """Another process already holds the single-instance lock."""


class InstanceLock(Protocol):
    """Whatever holds the single-instance lock; closing it releases the lock."""

    async def close(self) -> None: ...


class FileInstanceLock:
    """An exclusive ``flock`` on ``<database>.lock``. The OS drops it when the process exits.

    A separate file is needed: closing any descriptor of the database file itself would drop SQLite's
    own POSIX locks. The file is never deleted, because deleting it would let two processes lock
    different files under the same name.
    """

    def __init__(self, database_path: str) -> None:
        try:
            import fcntl  # not available on Windows; imported here so PostgreSQL users never need it
        except ImportError:
            raise RuntimeError("SQLite mode needs Linux or macOS; use PostgreSQL on this platform") from None
        # Resolve symlinks so every path to one database maps to one lock file.
        path = os.path.realpath(database_path) + ".lock"
        self._fd: int | None = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._release()
            raise InstanceLockError("another Droutey instance is running") from None
        except BaseException:
            self._release()
            raise

    def _release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    async def close(self) -> None:
        self._release()


async def acquire_instance_lock(engine: AsyncEngine) -> InstanceLock:
    """Acquire the process-wide single-instance lock and return its holder.

    PostgreSQL: a session-level advisory lock, held until the returned connection is actually closed
    (or the engine is disposed). SQLite: a file lock next to the database file. Raises
    ``InstanceLockError`` when another instance holds it.
    """
    if engine.dialect.name == "sqlite":
        database = engine.url.database
        if not database:
            raise ValueError("the SQLite instance lock needs a database file")
        return FileInstanceLock(database)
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
