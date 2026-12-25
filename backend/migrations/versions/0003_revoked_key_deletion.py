"""Allow deleting revoked keys (ADR-030).

usage_counters rows go with their key; request_logs keep their history with local_key_id set to NULL.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COUNTERS_FK = "fk_usage_counters_local_key_id_local_keys"
_LOGS_FK = "fk_request_logs_local_key_id_local_keys"


_LOGS_INDEXES = {
    "ix_request_logs_local_key_id_started_at": ["local_key_id", sa.literal_column("started_at DESC")],
    "ix_request_logs_provider_id_started_at": ["provider_id", sa.literal_column("started_at DESC")],
    "ix_request_logs_started_at": [sa.literal_column("started_at DESC")],
}


def _sqlite_set_ondelete(counters: str | None, logs: str | None) -> None:
    """SQLite cannot alter a foreign key, so batch mode copies each table into a new one.

    Batch mode does not keep DESC on the reflected indexes, so they are recreated explicitly.
    """
    with op.batch_alter_table("usage_counters") as batch:
        batch.drop_constraint(_COUNTERS_FK, type_="foreignkey")
        batch.create_foreign_key(_COUNTERS_FK, "local_keys", ["local_key_id"], ["id"], ondelete=counters)
    for name in _LOGS_INDEXES:
        op.drop_index(name, table_name="request_logs")
    with op.batch_alter_table("request_logs") as batch:
        batch.drop_constraint(_LOGS_FK, type_="foreignkey")
        batch.create_foreign_key(_LOGS_FK, "local_keys", ["local_key_id"], ["id"], ondelete=logs)
    for name, columns in _LOGS_INDEXES.items():
        op.create_index(name, "request_logs", columns, unique=False)


def upgrade() -> None:
    if op.get_context().dialect.name == "sqlite":
        _sqlite_set_ondelete(counters="CASCADE", logs="SET NULL")
        return
    op.drop_constraint(_COUNTERS_FK, "usage_counters", type_="foreignkey")
    op.create_foreign_key(
        _COUNTERS_FK, "usage_counters", "local_keys", ["local_key_id"], ["id"], ondelete="CASCADE"
    )
    op.drop_constraint(_LOGS_FK, "request_logs", type_="foreignkey")
    op.create_foreign_key(
        _LOGS_FK, "request_logs", "local_keys", ["local_key_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    if op.get_context().dialect.name == "sqlite":
        _sqlite_set_ondelete(counters=None, logs=None)
        return
    op.drop_constraint(_LOGS_FK, "request_logs", type_="foreignkey")
    op.create_foreign_key(_LOGS_FK, "request_logs", "local_keys", ["local_key_id"], ["id"])
    op.drop_constraint(_COUNTERS_FK, "usage_counters", type_="foreignkey")
    op.create_foreign_key(_COUNTERS_FK, "usage_counters", "local_keys", ["local_key_id"], ["id"])
