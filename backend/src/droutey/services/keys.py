"""Local key management (docs/API.md §3.5, docs/ARCHITECTURE.md §5).

Services never commit; callers own the transaction. Audit events are recorded in the same
transaction as the change. The raw key is returned only by ``create_key`` and is never logged.
"""

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.errors import DrouteyError, ErrorCode
from droutey.models import AuditActor, KeyStatus, LocalKey, Provider
from droutey.proxy.registry import Effects
from droutey.security.keys import generate_local_key, hash_secret, key_prefix
from droutey.services.audit import record_audit

MAX_ALLOWED_MODELS = 50
_INT32_MAX = 2_147_483_647
MAX_MODEL_PATTERN_LENGTH = 128
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

_MONEY_QUANTUM = Decimal("0.000001")
_MAX_MONEY = Decimal("999999999999.999999")

_POSITIVE_INT_FIELDS = frozenset(
    {"rpm_limit", "max_concurrency", "daily_request_limit", "max_request_seconds"}
)
_MONEY_FIELDS = frozenset({"daily_cost_limit", "monthly_cost_limit"})
_UPDATE_FIELDS = frozenset(
    {
        "name",
        "allowed_models",
        "status",
        "rpm_limit",
        "max_concurrency",
        "daily_request_limit",
        "daily_cost_limit",
        "monthly_cost_limit",
        "max_request_seconds",
        "expires_at",
    }
)


@dataclass(frozen=True, slots=True)
class KeyView:
    """A local key together with its provider's display name."""

    key: LocalKey
    provider_name: str


def _validation_error(field: str, message: str) -> DrouteyError:
    return DrouteyError(
        ErrorCode.VALIDATION_ERROR,
        message,
        details=[{"loc": ["body", field], "msg": message}],
    )


def _validate_name(value: Any) -> str:
    if not isinstance(value, str) or NAME_PATTERN.fullmatch(value) is None:
        raise _validation_error("name", "Name must match ^[a-z0-9][a-z0-9-]{0,63}$.")
    return value


def _validate_allowed_models(value: Any) -> list[str]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise _validation_error("allowed_models", "allowed_models must be a list of model patterns.")
    items = list(value)
    if len(items) > MAX_ALLOWED_MODELS:
        raise _validation_error(
            "allowed_models",
            f"allowed_models may contain at most {MAX_ALLOWED_MODELS} entries.",
        )
    result: list[str] = []
    for item in items:
        if not isinstance(item, str) or not 1 <= len(item) <= MAX_MODEL_PATTERN_LENGTH:
            raise _validation_error(
                "allowed_models",
                f"Each model pattern must be between 1 and {MAX_MODEL_PATTERN_LENGTH} characters.",
            )
        result.append(item)
    return result


def _validate_positive_int(field: str, value: Any) -> int:
    # Upper bound = int32 max: these map to INTEGER columns; a larger value would fail the INSERT.
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= _INT32_MAX:
        raise _validation_error(field, f"{field} must be a positive integer <= {_INT32_MAX}.")
    return value


def _validate_money(field: str, value: Any) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise _validation_error(field, f"{field} must be a finite non-negative amount.")
    if value < 0 or value > _MAX_MONEY:
        raise _validation_error(field, f"{field} must be between 0 and {_MAX_MONEY}.")
    quantized = value.quantize(_MONEY_QUANTUM)
    if quantized != value:
        raise _validation_error(field, f"{field} may have at most 6 decimal places.")
    if quantized == 0:
        return Decimal("0.000000")
    return quantized


def _validate_datetime(field: str, value: Any, *, must_be_future: bool) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise _validation_error(field, f"{field} must be a timezone-aware timestamp.")
    if must_be_future and value <= clock.utcnow():
        raise _validation_error(field, f"{field} must be in the future.")
    return value


async def _name_in_use(session: AsyncSession, name: str, *, exclude_id: uuid.UUID | None = None) -> bool:
    statement = select(LocalKey.id).where(LocalKey.name == name, LocalKey.status != KeyStatus.REVOKED)
    if exclude_id is not None:
        statement = statement.where(LocalKey.id != exclude_id)
    return (await session.execute(statement)).first() is not None


async def _get_view(session: AsyncSession, key_id: uuid.UUID) -> KeyView | None:
    result = await session.execute(
        select(LocalKey, Provider.name)
        .join(Provider, LocalKey.provider_id == Provider.id)
        .where(LocalKey.id == key_id)
    )
    row = result.first()
    if row is None:
        return None
    return KeyView(key=row[0], provider_name=row[1])


async def list_keys(
    session: AsyncSession,
    *,
    provider_id: uuid.UUID | None = None,
    status: KeyStatus | str | None = None,
    include_revoked: bool = False,
) -> list[KeyView]:
    """List keys ordered by name, optionally filtered by provider and status."""
    statement = select(LocalKey, Provider.name).join(Provider, LocalKey.provider_id == Provider.id)
    if provider_id is not None:
        statement = statement.where(LocalKey.provider_id == provider_id)
    if status is not None:
        statement = statement.where(LocalKey.status == KeyStatus(status))
    if not include_revoked:
        statement = statement.where(LocalKey.status != KeyStatus.REVOKED)
    statement = statement.order_by(LocalKey.name, LocalKey.created_at, LocalKey.id)
    result = await session.execute(statement)
    return [KeyView(key=row[0], provider_name=row[1]) for row in result.all()]


async def get_key(session: AsyncSession, key_id: uuid.UUID) -> KeyView:
    """Return one key with its provider name; raise ``not_found`` when it does not exist."""
    view = await _get_view(session, key_id)
    if view is None:
        raise DrouteyError(ErrorCode.NOT_FOUND, "Key not found.")
    return view


async def create_key(
    session: AsyncSession,
    *,
    name: str,
    provider_id: uuid.UUID,
    allowed_models: Sequence[str] | None = None,
    rpm_limit: int | None = None,
    max_concurrency: int | None = None,
    daily_request_limit: int | None = None,
    daily_cost_limit: Decimal | None = None,
    monthly_cost_limit: Decimal | None = None,
    max_request_seconds: int | None = None,
    expires_at: datetime | None = None,
    actor: AuditActor | str = AuditActor.ADMIN,
) -> tuple[LocalKey, str]:
    """Create an active key and return ``(row, raw_secret)``; the raw secret is never stored."""
    validated_name = _validate_name(name)
    models = _validate_allowed_models(allowed_models if allowed_models is not None else [])
    validated_rpm = _validate_positive_int("rpm_limit", rpm_limit) if rpm_limit is not None else None
    validated_concurrency = (
        _validate_positive_int("max_concurrency", max_concurrency) if max_concurrency is not None else None
    )
    validated_daily_requests = (
        _validate_positive_int("daily_request_limit", daily_request_limit)
        if daily_request_limit is not None
        else None
    )
    validated_daily_cost = (
        _validate_money("daily_cost_limit", daily_cost_limit) if daily_cost_limit is not None else None
    )
    validated_monthly_cost = (
        _validate_money("monthly_cost_limit", monthly_cost_limit) if monthly_cost_limit is not None else None
    )
    validated_max_seconds = (
        _validate_positive_int("max_request_seconds", max_request_seconds)
        if max_request_seconds is not None
        else None
    )
    validated_expires_at = (
        _validate_datetime("expires_at", expires_at, must_be_future=True) if expires_at is not None else None
    )

    provider_name = await session.scalar(select(Provider.name).where(Provider.id == provider_id))
    if provider_name is None:
        raise DrouteyError(ErrorCode.NOT_FOUND, "Provider not found.")
    if await _name_in_use(session, validated_name):
        raise DrouteyError(ErrorCode.CONFLICT, "A key with this name already exists.")

    secret = generate_local_key()
    now = clock.utcnow()
    key = LocalKey(
        id=uuid.uuid4(),
        provider_id=provider_id,
        name=validated_name,
        key_hash=hash_secret(secret),
        key_prefix=key_prefix(secret),
        status=KeyStatus.ACTIVE,
        allowed_models=models,
        rpm_limit=validated_rpm,
        max_concurrency=validated_concurrency,
        daily_request_limit=validated_daily_requests,
        daily_cost_limit=validated_daily_cost,
        monthly_cost_limit=validated_monthly_cost,
        max_request_seconds=validated_max_seconds,
        expires_at=validated_expires_at,
        created_at=now,
        updated_at=now,
        last_used_at=None,
        revoked_at=None,
    )
    session.add(key)
    try:
        await session.flush()
    except IntegrityError:
        raise DrouteyError(ErrorCode.CONFLICT, "A key with this name already exists.") from None

    await record_audit(
        session,
        actor,
        "key.created",
        target_type="key",
        target_id=key.id,
        details={"name": validated_name, "provider_id": str(provider_id)},
    )
    return key, secret


def _normalize_update_changes(changes: Mapping[str, Any]) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for field, raw in changes.items():
        if field == "provider_id":
            raise _validation_error("provider_id", "provider_id cannot be changed.")
        if field not in _UPDATE_FIELDS:
            raise _validation_error(field, "This field cannot be updated.")
        if field == "name":
            if raw is None:
                raise _validation_error("name", "name cannot be null.")
            normalized[field] = _validate_name(raw)
        elif field == "allowed_models":
            if raw is None:
                raise _validation_error("allowed_models", "allowed_models cannot be null.")
            normalized[field] = _validate_allowed_models(raw)
        elif field == "status":
            if raw is None:
                raise _validation_error("status", "status cannot be null.")
            try:
                status = raw if isinstance(raw, KeyStatus) else KeyStatus(raw)
            except ValueError:
                raise _validation_error("status", "status must be 'active' or 'disabled'.") from None
            if status is KeyStatus.REVOKED:
                raise _validation_error(
                    "status", "status must be 'active' or 'disabled'; use the revoke endpoint."
                )
            normalized[field] = status
        elif field in _POSITIVE_INT_FIELDS:
            normalized[field] = None if raw is None else _validate_positive_int(field, raw)
        elif field in _MONEY_FIELDS:
            normalized[field] = None if raw is None else _validate_money(field, raw)
        elif field == "expires_at":
            normalized[field] = None if raw is None else _validate_datetime(field, raw, must_be_future=False)
    return normalized


async def update_key(
    session: AsyncSession,
    key_id: uuid.UUID,
    changes: Mapping[str, Any],
    *,
    actor: AuditActor | str = AuditActor.ADMIN,
) -> tuple[KeyView, Effects]:
    """Apply a PATCH to a non-revoked key, returning the view and post-commit effects."""
    view = await get_key(session, key_id)
    key = view.key
    if key.status is KeyStatus.REVOKED:
        raise DrouteyError(ErrorCode.CONFLICT, "Revoked keys cannot be modified.")

    normalized = _normalize_update_changes(changes)
    changed_fields = [field for field, value in normalized.items() if getattr(key, field) != value]
    if not changed_fields:
        return view, Effects()

    if "name" in changed_fields and await _name_in_use(session, normalized["name"], exclude_id=key.id):
        raise DrouteyError(ErrorCode.CONFLICT, "A key with this name already exists.")

    old_status = key.status
    for field in changed_fields:
        setattr(key, field, normalized[field])
    key.updated_at = clock.utcnow()

    try:
        await session.flush()
    except IntegrityError:
        raise DrouteyError(ErrorCode.CONFLICT, "A key with this name already exists.") from None

    new_status = key.status
    if new_status is not old_status:
        action = "key.disabled" if new_status is KeyStatus.DISABLED else "key.enabled"
    else:
        action = "key.updated"
    await record_audit(
        session,
        actor,
        action,
        target_type="key",
        target_id=key.id,
        details={"fields": sorted(changed_fields)},
    )

    effects = Effects()
    if new_status is KeyStatus.DISABLED and old_status is not KeyStatus.DISABLED:
        effects = Effects(abort_keys=[(key.id, ErrorCode.KEY_DISABLED)])
    return KeyView(key=key, provider_name=view.provider_name), effects


async def revoke_key(
    session: AsyncSession,
    key_id: uuid.UUID,
    *,
    actor: AuditActor | str = AuditActor.ADMIN,
) -> tuple[KeyView, Effects]:
    """Permanently revoke a key; revoking an already-revoked key is an idempotent no-op."""
    view = await get_key(session, key_id)
    key = view.key
    if key.status is KeyStatus.REVOKED:
        return view, Effects()

    now = clock.utcnow()
    key.status = KeyStatus.REVOKED
    key.revoked_at = now
    key.updated_at = now
    await session.flush()
    await record_audit(session, actor, "key.revoked", target_type="key", target_id=key.id)
    return KeyView(key=key, provider_name=view.provider_name), Effects(
        abort_keys=[(key.id, ErrorCode.KEY_REVOKED)]
    )


async def delete_revoked_key(
    session: AsyncSession,
    key_id: uuid.UUID,
    *,
    actor: AuditActor | str = AuditActor.ADMIN,
) -> None:
    """Permanently delete a revoked key (ADR-030). Only revoked keys can be deleted.

    Its usage counters go with it; request logs keep their history with no key attached. A deleted
    key's secret authenticates as ``invalid_api_key``, so it can never become valid again.
    """
    view = await get_key(session, key_id)
    key = view.key
    if key.status is not KeyStatus.REVOKED:
        raise DrouteyError(ErrorCode.CONFLICT, "Only revoked keys can be deleted. Revoke the key first.")
    name = key.name
    await session.delete(key)
    await session.flush()
    await record_audit(
        session, actor, "key.deleted", target_type="key", target_id=key_id, details={"name": name}
    )


async def purge_revoked_keys(
    session: AsyncSession,
    *,
    revoked_before: datetime | None = None,
    actor: AuditActor | str = AuditActor.ADMIN,
) -> int:
    """Delete every revoked key, optionally only those revoked before ``revoked_before``; return the count."""
    statement = delete(LocalKey).where(LocalKey.status == KeyStatus.REVOKED)
    if revoked_before is not None:
        statement = statement.where(LocalKey.revoked_at < revoked_before)
    result = await session.execute(statement.returning(LocalKey.id))
    deleted = len(result.all())
    if deleted > 0:
        details: dict[str, Any] = {"count": deleted}
        if revoked_before is not None:
            details["revoked_before"] = revoked_before.isoformat()
        await record_audit(session, actor, "key.purged", target_type="key", details=details)
    return deleted


def revoked_key_cutoff(now: datetime, retention_days: int) -> datetime | None:
    """Revocation time before which keys are discarded automatically; None when retention is 0 (keep)."""
    return None if retention_days <= 0 else now - timedelta(days=retention_days)
