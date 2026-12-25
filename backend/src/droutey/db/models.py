"""All ORM models (docs/ARCHITECTURE.md §5). One file, linear migrations (ADR-015)."""

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from droutey import clock
from droutey.db.types import EmptyDefault, json_document, money, text_list, utc_datetime, uuid_type

# Deterministic constraint/index names keep Alembic autogenerate output reviewable.
NAMING_CONVENTION: Final = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class ProviderKind(StrEnum):
    OPENAI = "openai"
    ANTHROPIC = "anthropic"


class KeyStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"
    REVOKED = "revoked"


class UsagePeriod(StrEnum):
    DAY = "day"
    MONTH = "month"


class AuditActor(StrEnum):
    ADMIN = "admin"
    CLI = "cli"
    SYSTEM = "system"


def _enum_values(enum_cls: type[enum.Enum]) -> list[str]:
    return [str(member.value) for member in enum_cls]


def _enum_column(enum_cls: type[StrEnum], *, name: str, length: int) -> SAEnum:
    # VARCHAR + CHECK constraint, never a PostgreSQL native enum (ARCHITECTURE §5).
    return SAEnum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=length,
        values_callable=_enum_values,
    )


class RouterSettings(Base):
    """Exactly one row, id=1, seeded by migration 0001."""

    __tablename__ = "router_settings"
    __table_args__ = (CheckConstraint("id = 1", name="id_is_one"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    proxy_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    updated_at: Mapped[datetime] = mapped_column(
        utc_datetime(), nullable=False, default=clock.utcnow, onupdate=clock.utcnow
    )


class AdminCredential(Base):
    """Zero or one row, id=1."""

    __tablename__ = "admin_credentials"
    __table_args__ = (CheckConstraint("id = 1", name="id_is_one"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        utc_datetime(), nullable=False, default=clock.utcnow, onupdate=clock.utcnow
    )


class AdminSession(Base):
    __tablename__ = "admin_sessions"

    id: Mapped[uuid.UUID] = mapped_column(uuid_type(), primary_key=True, default=uuid.uuid4)
    token_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(utc_datetime(), nullable=False, default=clock.utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(utc_datetime(), nullable=False, default=clock.utcnow)
    expires_at: Mapped[datetime] = mapped_column(utc_datetime(), nullable=False)
    user_agent: Mapped[str | None] = mapped_column(String(200), nullable=True)


class Provider(Base):
    __tablename__ = "providers"

    id: Mapped[uuid.UUID] = mapped_column(uuid_type(), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    kind: Mapped[ProviderKind] = mapped_column(
        _enum_column(ProviderKind, name="kind", length=16), nullable=False
    )
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    credential_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    credential_hint: Mapped[str] = mapped_column(String(16), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    daily_cost_limit: Mapped[Decimal | None] = mapped_column(money(), nullable=True)
    monthly_cost_limit: Mapped[Decimal | None] = mapped_column(money(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(utc_datetime(), nullable=False, default=clock.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        utc_datetime(), nullable=False, default=clock.utcnow, onupdate=clock.utcnow
    )

    def __repr__(self) -> str:
        return f"Provider(id={self.id!r}, name={self.name!r}, kind={self.kind!r}, enabled={self.enabled!r})"


class LocalKey(Base):
    __tablename__ = "local_keys"
    __table_args__ = (
        CheckConstraint("rpm_limit > 0", name="rpm_limit_positive"),
        CheckConstraint("max_concurrency > 0", name="max_concurrency_positive"),
        CheckConstraint("daily_request_limit > 0", name="daily_request_limit_positive"),
        CheckConstraint("daily_cost_limit >= 0", name="daily_cost_limit_non_negative"),
        CheckConstraint("monthly_cost_limit >= 0", name="monthly_cost_limit_non_negative"),
        CheckConstraint("max_request_seconds > 0", name="max_request_seconds_positive"),
        Index(
            "uq_local_keys_name_not_revoked",
            "name",
            unique=True,
            postgresql_where=text("status <> 'revoked'"),
            sqlite_where=text("status <> 'revoked'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(uuid_type(), primary_key=True, default=uuid.uuid4)
    provider_id: Mapped[uuid.UUID] = mapped_column(
        uuid_type(),
        ForeignKey("providers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    key_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False, unique=True)
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[KeyStatus] = mapped_column(
        _enum_column(KeyStatus, name="status", length=16),
        nullable=False,
        default=KeyStatus.ACTIVE,
        server_default=text("'active'"),
    )
    allowed_models: Mapped[list[str]] = mapped_column(
        text_list(),
        nullable=False,
        default=list,
        server_default=EmptyDefault(postgresql="'{}'::text[]", sqlite="'[]'"),
    )
    rpm_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_concurrency: Mapped[int | None] = mapped_column(Integer, nullable=True)
    daily_request_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    daily_cost_limit: Mapped[Decimal | None] = mapped_column(money(), nullable=True)
    monthly_cost_limit: Mapped[Decimal | None] = mapped_column(money(), nullable=True)
    max_request_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(utc_datetime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(utc_datetime(), nullable=False, default=clock.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        utc_datetime(), nullable=False, default=clock.utcnow, onupdate=clock.utcnow
    )
    last_used_at: Mapped[datetime | None] = mapped_column(utc_datetime(), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(utc_datetime(), nullable=True)


class ModelPrice(Base):
    __tablename__ = "model_prices"
    __table_args__ = (UniqueConstraint("provider_id", "model_pattern"),)

    id: Mapped[uuid.UUID] = mapped_column(uuid_type(), primary_key=True, default=uuid.uuid4)
    provider_id: Mapped[uuid.UUID] = mapped_column(
        uuid_type(),
        ForeignKey("providers.id", ondelete="CASCADE"),
        nullable=False,
    )
    model_pattern: Mapped[str] = mapped_column(String(128), nullable=False)
    input_per_mtok: Mapped[Decimal] = mapped_column(money(), nullable=False)
    output_per_mtok: Mapped[Decimal] = mapped_column(money(), nullable=False)
    cache_read_per_mtok: Mapped[Decimal | None] = mapped_column(money(), nullable=True)
    cache_write_per_mtok: Mapped[Decimal | None] = mapped_column(money(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(utc_datetime(), nullable=False, default=clock.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        utc_datetime(), nullable=False, default=clock.utcnow, onupdate=clock.utcnow
    )


class UsageCounter(Base):
    __tablename__ = "usage_counters"

    local_key_id: Mapped[uuid.UUID] = mapped_column(
        uuid_type(), ForeignKey("local_keys.id", ondelete="CASCADE"), primary_key=True
    )
    period: Mapped[UsagePeriod] = mapped_column(
        _enum_column(UsagePeriod, name="period", length=8), primary_key=True
    )
    period_start: Mapped[date] = mapped_column(Date, primary_key=True)
    requests: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    cache_read_tokens: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    cache_write_tokens: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    estimated_cost: Mapped[Decimal] = mapped_column(
        money(), nullable=False, default=Decimal("0"), server_default=text("0")
    )


class RequestLog(Base):
    __tablename__ = "request_logs"

    id: Mapped[uuid.UUID] = mapped_column(uuid_type(), primary_key=True, default=uuid.uuid4)
    started_at: Mapped[datetime] = mapped_column(utc_datetime(), nullable=False, default=clock.utcnow)
    local_key_id: Mapped[uuid.UUID | None] = mapped_column(
        uuid_type(), ForeignKey("local_keys.id", ondelete="SET NULL"), nullable=True
    )
    provider_id: Mapped[uuid.UUID | None] = mapped_column(
        uuid_type(), ForeignKey("providers.id"), nullable=True
    )
    client_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    endpoint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    stream: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    upstream_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ttfb_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cache_read_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cache_write_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    usage_complete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    estimated_cost: Mapped[Decimal | None] = mapped_column(money(), nullable=True)

    __table_args__ = (
        Index("ix_request_logs_started_at", started_at.desc()),
        Index(
            "ix_request_logs_local_key_id_started_at",
            local_key_id,
            started_at.desc(),
        ),
        Index(
            "ix_request_logs_provider_id_started_at",
            provider_id,
            started_at.desc(),
        ),
    )


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[uuid.UUID] = mapped_column(uuid_type(), primary_key=True, default=uuid.uuid4)
    at: Mapped[datetime] = mapped_column(utc_datetime(), nullable=False, default=clock.utcnow)
    actor: Mapped[AuditActor] = mapped_column(
        _enum_column(AuditActor, name="actor", length=16), nullable=False
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target_id: Mapped[uuid.UUID | None] = mapped_column(uuid_type(), nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(
        json_document(),
        nullable=False,
        default=dict,
        server_default=EmptyDefault(postgresql="'{}'::jsonb", sqlite="'{}'"),
    )

    __table_args__ = (Index("ix_audit_events_at", at.desc()),)


class TemplateCatalog(Base):
    """Cached provider/model template catalog refreshed from OpenCode's models.dev."""

    __tablename__ = "template_catalog"
    __table_args__ = (CheckConstraint("id = 1", name="id_is_one"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    source_url: Mapped[str] = mapped_column(String(512), nullable=False)
    snapshot_date: Mapped[str] = mapped_column(String(16), nullable=False)
    stale_notice: Mapped[str] = mapped_column(Text, nullable=False)
    providers: Mapped[list[dict[str, Any]]] = mapped_column(json_document(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(utc_datetime(), nullable=False, default=clock.utcnow)
