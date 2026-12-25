"""The proxy's key lookup, and queries on the admin password and admin sessions."""

import uuid
from dataclasses import dataclass, field, fields
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, cast

from sqlalchemy import delete, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from droutey.db.models import (
    AdminCredential,
    AdminSession,
    KeyStatus,
    LocalKey,
    Provider,
    ProviderKind,
    RouterSettings,
)

# --- proxy key lookup (runs on every request) ---


@dataclass(frozen=True, slots=True)
class KeyRow:
    """The local-key columns authorization needs (plain values, no ORM identity map; T-902)."""

    id: uuid.UUID
    provider_id: uuid.UUID
    name: str
    status: KeyStatus
    allowed_models: list[str]
    rpm_limit: int | None
    max_concurrency: int | None
    daily_request_limit: int | None
    daily_cost_limit: Decimal | None
    monthly_cost_limit: Decimal | None
    max_request_seconds: int | None
    expires_at: datetime | None


@dataclass(frozen=True, slots=True)
class ProviderRow:
    """The provider columns authorization and forwarding need. The ciphertext never appears in repr."""

    id: uuid.UUID
    name: str
    kind: ProviderKind | str
    base_url: str
    enabled: bool
    daily_cost_limit: Decimal | None
    monthly_cost_limit: Decimal | None
    credential_ciphertext: str = field(repr=False)


_KEY_COLUMNS: Final = tuple(f.name for f in fields(KeyRow))
_PROVIDER_COLUMNS: Final = tuple(f.name for f in fields(ProviderRow))


@dataclass(frozen=True, slots=True)
class AuthRow:
    """The single joined row loaded for a local key (key, provider, router switch)."""

    key: KeyRow | LocalKey
    provider: ProviderRow | Provider
    proxy_enabled: bool
    credential: str | None = None

    def __repr__(self) -> str:
        # Never include key_hash, credential_ciphertext or decrypted credentials.
        return (
            f"AuthRow(key_id={self.key.id!r}, key_name={self.key.name!r}, "
            f"provider_id={self.provider.id!r}, provider_name={self.provider.name!r}, "
            f"proxy_enabled={self.proxy_enabled!r})"
        )


async def find_auth_row(session: AsyncSession, key_hash: str) -> AuthRow | None:
    """Load key, provider and router state in one query (ARCHITECTURE §4.2 step 3)."""
    keys = LocalKey.__table__.c
    providers = Provider.__table__.c
    router = RouterSettings.__table__.c
    # Core select of plain columns: no ORM entity loading (about 2x cheaper per request, T-902).
    statement = (
        select(
            *(keys[name].label(f"k_{name}") for name in _KEY_COLUMNS),
            *(providers[name].label(f"p_{name}") for name in _PROVIDER_COLUMNS),
            router.proxy_enabled,
        )
        .select_from(LocalKey.__table__)
        .join(Provider.__table__, providers.id == keys.provider_id)
        .join(RouterSettings.__table__, router.id == 1)
        .where(keys.key_hash == key_hash)
    )
    row = (await session.execute(statement)).first()
    if row is None:
        return None
    values = row._mapping
    key = KeyRow(**{name: values[f"k_{name}"] for name in _KEY_COLUMNS})
    provider = ProviderRow(**{name: values[f"p_{name}"] for name in _PROVIDER_COLUMNS})
    return AuthRow(key=key, provider=provider, proxy_enabled=bool(values["proxy_enabled"]))


# --- admin password and sessions ---


async def get_admin_credential(session: AsyncSession) -> AdminCredential | None:
    """The single admin password row, or ``None`` when no password is set."""
    return await session.get(AdminCredential, 1)


async def get_session_by_token_hash(session: AsyncSession, token_hash: str) -> AdminSession | None:
    """The matching session, expired or not. The caller checks the expiry."""
    result = await session.execute(select(AdminSession).where(AdminSession.token_hash == token_hash))
    return result.scalar_one_or_none()


async def delete_session(session: AsyncSession, session_id: uuid.UUID) -> None:
    await session.execute(delete(AdminSession).where(AdminSession.id == session_id))


async def delete_sessions_except(session: AsyncSession, keep_session_id: uuid.UUID | None) -> int:
    """Delete every session but one (every session when it is ``None``); return how many."""
    statement = delete(AdminSession)
    if keep_session_id is not None:
        statement = statement.where(AdminSession.id != keep_session_id)
    result = await session.execute(statement)
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def delete_expired_sessions(session: AsyncSession, now: datetime) -> int:
    result = await session.execute(delete(AdminSession).where(AdminSession.expires_at <= now))
    return int(cast(CursorResult[Any], result).rowcount or 0)
