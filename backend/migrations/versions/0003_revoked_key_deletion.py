"""Allow deleting revoked keys (ADR-030).

usage_counters rows go with their key; request_logs keep their history with local_key_id set to NULL.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-20
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COUNTERS_FK = "fk_usage_counters_local_key_id_local_keys"
_LOGS_FK = "fk_request_logs_local_key_id_local_keys"


def upgrade() -> None:
    op.drop_constraint(_COUNTERS_FK, "usage_counters", type_="foreignkey")
    op.create_foreign_key(
        _COUNTERS_FK, "usage_counters", "local_keys", ["local_key_id"], ["id"], ondelete="CASCADE"
    )
    op.drop_constraint(_LOGS_FK, "request_logs", type_="foreignkey")
    op.create_foreign_key(
        _LOGS_FK, "request_logs", "local_keys", ["local_key_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint(_LOGS_FK, "request_logs", type_="foreignkey")
    op.create_foreign_key(_LOGS_FK, "request_logs", "local_keys", ["local_key_id"], ["id"])
    op.drop_constraint(_COUNTERS_FK, "usage_counters", type_="foreignkey")
    op.create_foreign_key(_COUNTERS_FK, "usage_counters", "local_keys", ["local_key_id"], ["id"])
