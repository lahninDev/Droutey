"""Initial schema (ARCHITECTURE §5).

Revision ID: 0001
Revises:
Create Date: 2026-12-20 11:03:54.269289

"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _uuid() -> sa.types.TypeEngine[Any]:
    # A SQLite column declared UUID has numeric affinity and would turn an all-digit id into a number.
    return sa.UUID().with_variant(sa.CHAR(length=32), "sqlite")


def _money() -> sa.types.TypeEngine[Any]:
    # SQLite has no exact decimal type: it stores integer micro-units (ADR-034).
    return sa.Numeric(precision=18, scale=6).with_variant(sa.BigInteger(), "sqlite")


def upgrade() -> None:
    is_sqlite = op.get_context().dialect.name == "sqlite"
    op.create_table(
        "admin_credentials",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_admin_credentials_id_is_one")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_credentials")),
    )
    op.create_table(
        "admin_sessions",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("token_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user_agent", sa.String(length=200), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_admin_sessions_token_hash")),
    )
    op.create_table(
        "audit_events",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "actor",
            sa.Enum(
                "admin", "cli", "system", name="actor", native_enum=False, create_constraint=True, length=16
            ),
            nullable=False,
        ),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=True),
        sa.Column("target_id", _uuid(), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite"),
            server_default=sa.text("'{}'" if is_sqlite else "'{}'::jsonb"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
    )
    op.create_index("ix_audit_events_at", "audit_events", [sa.literal_column("at DESC")], unique=False)
    op.create_table(
        "providers",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("openai", "anthropic", name="kind", native_enum=False, create_constraint=True, length=16),
            nullable=False,
        ),
        sa.Column("base_url", sa.String(length=512), nullable=False),
        sa.Column("credential_ciphertext", sa.Text(), nullable=False),
        sa.Column("credential_hint", sa.String(length=16), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("daily_cost_limit", _money(), nullable=True),
        sa.Column("monthly_cost_limit", _money(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_providers")),
        sa.UniqueConstraint("name", name=op.f("uq_providers_name")),
    )
    op.create_table(
        "router_settings",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("proxy_enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_router_settings_id_is_one")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_router_settings")),
    )
    op.create_table(
        "local_keys",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("provider_id", _uuid(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("key_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("key_prefix", sa.String(length=16), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "active",
                "disabled",
                "revoked",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column(
            "allowed_models",
            postgresql.ARRAY(sa.Text()).with_variant(sa.JSON(), "sqlite"),
            server_default=sa.text("'[]'" if is_sqlite else "'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("rpm_limit", sa.Integer(), nullable=True),
        sa.Column("max_concurrency", sa.Integer(), nullable=True),
        sa.Column("daily_request_limit", sa.Integer(), nullable=True),
        sa.Column("daily_cost_limit", _money(), nullable=True),
        sa.Column("monthly_cost_limit", _money(), nullable=True),
        sa.Column("max_request_seconds", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("daily_cost_limit >= 0", name=op.f("ck_local_keys_daily_cost_limit_non_negative")),
        sa.CheckConstraint(
            "daily_request_limit > 0", name=op.f("ck_local_keys_daily_request_limit_positive")
        ),
        sa.CheckConstraint("max_concurrency > 0", name=op.f("ck_local_keys_max_concurrency_positive")),
        sa.CheckConstraint(
            "max_request_seconds > 0", name=op.f("ck_local_keys_max_request_seconds_positive")
        ),
        sa.CheckConstraint(
            "monthly_cost_limit >= 0", name=op.f("ck_local_keys_monthly_cost_limit_non_negative")
        ),
        sa.CheckConstraint("rpm_limit > 0", name=op.f("ck_local_keys_rpm_limit_positive")),
        sa.ForeignKeyConstraint(
            ["provider_id"],
            ["providers.id"],
            name=op.f("fk_local_keys_provider_id_providers"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_local_keys")),
        sa.UniqueConstraint("key_hash", name=op.f("uq_local_keys_key_hash")),
    )
    op.create_index(
        "uq_local_keys_name_not_revoked",
        "local_keys",
        ["name"],
        unique=True,
        postgresql_where=sa.text("status <> 'revoked'"),
        sqlite_where=sa.text("status <> 'revoked'"),
    )
    op.create_table(
        "model_prices",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("provider_id", _uuid(), nullable=False),
        sa.Column("model_pattern", sa.String(length=128), nullable=False),
        sa.Column("input_per_mtok", _money(), nullable=False),
        sa.Column("output_per_mtok", _money(), nullable=False),
        sa.Column("cache_read_per_mtok", _money(), nullable=True),
        sa.Column("cache_write_per_mtok", _money(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["provider_id"],
            ["providers.id"],
            name=op.f("fk_model_prices_provider_id_providers"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_prices")),
        sa.UniqueConstraint(
            "provider_id", "model_pattern", name=op.f("uq_model_prices_provider_id_model_pattern")
        ),
    )
    op.create_table(
        "request_logs",
        sa.Column("id", _uuid(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("local_key_id", _uuid(), nullable=True),
        sa.Column("provider_id", _uuid(), nullable=True),
        sa.Column("client_ip", sa.String(length=45), nullable=True),
        sa.Column("endpoint", sa.String(length=64), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("stream", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("upstream_status", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("ttfb_ms", sa.Integer(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cache_read_tokens", sa.Integer(), nullable=True),
        sa.Column("cache_write_tokens", sa.Integer(), nullable=True),
        sa.Column("usage_complete", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("estimated_cost", _money(), nullable=True),
        sa.ForeignKeyConstraint(
            ["local_key_id"], ["local_keys.id"], name=op.f("fk_request_logs_local_key_id_local_keys")
        ),
        sa.ForeignKeyConstraint(
            ["provider_id"], ["providers.id"], name=op.f("fk_request_logs_provider_id_providers")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_request_logs")),
    )
    op.create_index(
        "ix_request_logs_local_key_id_started_at",
        "request_logs",
        ["local_key_id", sa.literal_column("started_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_request_logs_provider_id_started_at",
        "request_logs",
        ["provider_id", sa.literal_column("started_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_request_logs_started_at", "request_logs", [sa.literal_column("started_at DESC")], unique=False
    )
    op.create_table(
        "usage_counters",
        sa.Column("local_key_id", _uuid(), nullable=False),
        sa.Column(
            "period",
            sa.Enum("day", "month", name="period", native_enum=False, create_constraint=True, length=8),
            nullable=False,
        ),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("requests", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("input_tokens", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("output_tokens", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("cache_read_tokens", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("cache_write_tokens", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("estimated_cost", _money(), server_default=sa.text("0"), nullable=False),
        sa.ForeignKeyConstraint(
            ["local_key_id"], ["local_keys.id"], name=op.f("fk_usage_counters_local_key_id_local_keys")
        ),
        sa.PrimaryKeyConstraint("local_key_id", "period", "period_start", name=op.f("pk_usage_counters")),
    )
    # The single router_settings row drives the global kill switch.
    op.execute(
        sa.text(
            "INSERT INTO router_settings (id, proxy_enabled, updated_at) VALUES (1, true, CURRENT_TIMESTAMP)"
        )
    )


def downgrade() -> None:
    op.drop_table("usage_counters")
    op.drop_index("ix_request_logs_started_at", table_name="request_logs")
    op.drop_index("ix_request_logs_provider_id_started_at", table_name="request_logs")
    op.drop_index("ix_request_logs_local_key_id_started_at", table_name="request_logs")
    op.drop_table("request_logs")
    op.drop_table("model_prices")
    op.drop_index(
        "uq_local_keys_name_not_revoked",
        table_name="local_keys",
        postgresql_where=sa.text("status <> 'revoked'"),
    )
    op.drop_table("local_keys")
    op.drop_table("router_settings")
    op.drop_table("providers")
    op.drop_index("ix_audit_events_at", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_table("admin_sessions")
    op.drop_table("admin_credentials")
