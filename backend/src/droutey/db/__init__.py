"""Everything that talks to the database (docs/ARCHITECTURE.md §2).

Importing this package loads every model, so ``Base.metadata`` is always complete. Models are imported
from ``droutey.db.models``.
"""

from droutey.db.engine import (
    SQLITE_BUSY_TIMEOUT_SECONDS,
    check_connection,
    create_engine_from_settings,
    create_sqlite_engine,
    get_session,
    session_factory,
)
from droutey.db.lock import InstanceLock, InstanceLockError, acquire_instance_lock
from droutey.db.models import Base

__all__ = [
    "SQLITE_BUSY_TIMEOUT_SECONDS",
    "Base",
    "InstanceLock",
    "InstanceLockError",
    "acquire_instance_lock",
    "check_connection",
    "create_engine_from_settings",
    "create_sqlite_engine",
    "get_session",
    "session_factory",
]
