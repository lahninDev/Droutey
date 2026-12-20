"""Admin password, session and login-throttle operations (SECURITY §4, API §3.2).

Services never commit; callers own the transaction. No function here logs passwords or session tokens.
"""

import logging
import math
import secrets
import uuid
from collections import deque
from datetime import timedelta
from typing import Any, cast

import anyio
from sqlalchemy import delete, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.config import Settings
from droutey.errors import DrouteyError, ErrorCode
from droutey.models import AdminCredential, AdminSession, AuditActor
from droutey.security.keys import hash_secret
from droutey.security.passwords import hash_password, needs_rehash, verify_password
from droutey.services.audit import record_audit

logger = logging.getLogger(__name__)

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 256

LOGIN_FAILURE_WINDOW_SECONDS = 5 * 60
MAX_FAILURES_PER_IP = 5
MAX_FAILURES_GLOBAL = 30


def _validate_password_length(password: str) -> None:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise DrouteyError(
            ErrorCode.VALIDATION_ERROR,
            f"Password must be between {MIN_PASSWORD_LENGTH} and {MAX_PASSWORD_LENGTH} characters.",
        )


async def set_password(
    session: AsyncSession,
    password: str,
    *,
    actor: AuditActor | str = AuditActor.ADMIN,
) -> None:
    """Hash and store the single admin password, recording an audit event in the same transaction."""
    _validate_password_length(password)
    password_hash = await anyio.to_thread.run_sync(hash_password, password)
    now = clock.utcnow()
    credential = await session.get(AdminCredential, 1)
    if credential is None:
        session.add(AdminCredential(id=1, password_hash=password_hash, updated_at=now))
    else:
        credential.password_hash = password_hash
        credential.updated_at = now
    await record_audit(session, actor, "auth.password_changed", target_type="admin")


async def verify_current_password(session: AsyncSession, password: str) -> bool:
    """Return whether ``password`` matches the stored admin password, without auditing or rehashing."""
    credential = await session.get(AdminCredential, 1)
    if credential is None or len(password) > MAX_PASSWORD_LENGTH:
        return False
    return await anyio.to_thread.run_sync(verify_password, credential.password_hash, password)


async def verify_login(
    session: AsyncSession,
    password: str,
    *,
    client_ip: str | None = None,
) -> bool:
    """Verify a login attempt, rehash on login if parameters changed, and audit failures."""
    credential = await session.get(AdminCredential, 1)
    if credential is None:
        logger.warning(
            "admin login attempted but no admin password is set; run 'droutey set-password' to set one"
        )
        await record_audit(
            session,
            AuditActor.SYSTEM,
            "auth.login_failed",
            target_type="admin",
            details={"ip": client_ip},
        )
        return False

    valid = False
    if len(password) <= MAX_PASSWORD_LENGTH:
        valid = await anyio.to_thread.run_sync(verify_password, credential.password_hash, password)
    if not valid:
        await record_audit(
            session,
            AuditActor.SYSTEM,
            "auth.login_failed",
            target_type="admin",
            details={"ip": client_ip},
        )
        return False

    if needs_rehash(credential.password_hash):
        credential.password_hash = await anyio.to_thread.run_sync(hash_password, password)
        credential.updated_at = clock.utcnow()
    return True


async def create_session(
    session: AsyncSession,
    *,
    ttl_hours: int,
    user_agent: str | None = None,
) -> tuple[AdminSession, str]:
    """Create a server-side session and return ``(row, raw_token)``; only the token hash is stored."""
    raw_token = secrets.token_urlsafe(32)
    now = clock.utcnow()
    admin_session = AdminSession(
        id=uuid.uuid4(),
        token_hash=hash_secret(raw_token),
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(hours=ttl_hours),
        user_agent=user_agent[:200] if user_agent else None,
    )
    session.add(admin_session)
    await session.flush()
    return admin_session, raw_token


async def get_valid_session(session: AsyncSession, token: str) -> AdminSession | None:
    """Return the non-expired session matching a cookie token, or ``None``."""
    if not token:
        return None
    result = await session.execute(select(AdminSession).where(AdminSession.token_hash == hash_secret(token)))
    admin_session = result.scalar_one_or_none()
    if admin_session is None or admin_session.expires_at <= clock.utcnow():
        return None
    return admin_session


async def delete_session(session: AsyncSession, session_id: uuid.UUID) -> None:
    """Delete the session row with ``session_id`` (logout)."""
    await session.execute(delete(AdminSession).where(AdminSession.id == session_id))


async def delete_other_sessions(
    session: AsyncSession,
    keep_session_id: uuid.UUID | None = None,
) -> int:
    """Delete every session except ``keep_session_id`` (all sessions when it is ``None``)."""
    statement = delete(AdminSession)
    if keep_session_id is not None:
        statement = statement.where(AdminSession.id != keep_session_id)
    result = await session.execute(statement)
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def bootstrap_password_from_env(
    session: AsyncSession,
    settings_or_password: Settings | str | None,
) -> bool:
    """Set the password from ``DROUTEY_ADMIN_PASSWORD`` only when no password exists yet."""
    if isinstance(settings_or_password, Settings):
        secret = settings_or_password.admin_password
        env_password = secret.get_secret_value() if secret is not None else None
    else:
        env_password = settings_or_password
    if env_password is None:
        return False
    existing = await session.get(AdminCredential, 1)
    if existing is not None:
        logger.info("admin password is already set; ignoring DROUTEY_ADMIN_PASSWORD")
        return False
    await set_password(session, env_password, actor=AuditActor.SYSTEM)
    logger.info("admin password bootstrapped from DROUTEY_ADMIN_PASSWORD")
    return True


class LoginThrottle:
    """In-memory sliding-window login failure throttle, per client IP and globally.

    Failed attempts are counted over a five-minute window. More than ``max_per_ip`` from one IP or
    ``max_global`` in total causes login attempts to be rejected until enough entries expire.
    """

    def __init__(
        self,
        *,
        max_per_ip: int = MAX_FAILURES_PER_IP,
        max_global: int = MAX_FAILURES_GLOBAL,
        window_seconds: float = LOGIN_FAILURE_WINDOW_SECONDS,
    ) -> None:
        self._max_per_ip = max_per_ip
        self._max_global = max_global
        self._window_seconds = window_seconds
        self._by_ip: dict[str, deque[float]] = {}
        self._global: deque[float] = deque()

    def retry_after(self, client_ip: str) -> int | None:
        """Return ``Retry-After`` seconds when ``client_ip`` is currently throttled, else ``None``."""
        now = clock.monotonic()
        self._prune(now)
        waits: list[float] = []
        ip_attempts = self._by_ip.get(client_ip)
        if ip_attempts is not None and len(ip_attempts) >= self._max_per_ip:
            waits.append(ip_attempts[len(ip_attempts) - self._max_per_ip] + self._window_seconds - now)
        if len(self._global) >= self._max_global:
            waits.append(self._global[len(self._global) - self._max_global] + self._window_seconds - now)
        if not waits:
            return None
        return max(1, math.ceil(max(waits)))

    def record_failure(self, client_ip: str) -> None:
        """Record one failed login attempt for ``client_ip``."""
        now = clock.monotonic()
        self._prune(now)
        self._global.append(now)
        self._by_ip.setdefault(client_ip, deque()).append(now)

    def record_success(self, client_ip: str) -> None:
        """Clear the per-IP failure history after a successful login."""
        self._by_ip.pop(client_ip, None)

    def reset(self) -> None:
        """Clear all in-memory throttle state."""
        self._by_ip.clear()
        self._global.clear()

    def _prune(self, now: float) -> None:
        cutoff = now - self._window_seconds
        while self._global and self._global[0] <= cutoff:
            self._global.popleft()
        for client_ip in list(self._by_ip):
            attempts = self._by_ip[client_ip]
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()
            if not attempts:
                del self._by_ip[client_ip]
