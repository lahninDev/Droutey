"""Integration tests for admin authentication and sessions (T-201, API §3.2)."""

import asyncio
import io
import json
import logging
import sys
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.cli import main as cli_main
from droutey.config import get_settings
from droutey.db.models import AdminCredential, AdminSession, AuditActor, AuditEvent
from droutey.errors import DrouteyError
from droutey.main import create_app
from droutey.security.keys import hash_secret
from droutey.security.passwords import hash_password, verify_password
from droutey.services import auth as auth_service
from tests.conftest import (
    ADMIN_TEST_PASSWORD,
    TEST_DATABASE_URL,
    TEST_ENCRYPTION_KEY,
    FrozenClock,
    make_settings,
)


async def _store_password(session: AsyncSession, password: str) -> None:
    session.add(
        AdminCredential(
            id=1,
            password_hash=await asyncio.to_thread(hash_password, password),
            updated_at=clock.utcnow(),
        )
    )
    await session.commit()


async def _audit_events(session: AsyncSession, action: str | None = None) -> list[AuditEvent]:
    statement = select(AuditEvent).order_by(AuditEvent.at)
    if action is not None:
        statement = statement.where(AuditEvent.action == action)
    result = await session.scalars(statement)
    return list(result.all())


async def _session_count(session: AsyncSession) -> int:
    count = await session.scalar(select(func.count()).select_from(AdminSession))
    return int(count or 0)


async def test_login_ok_sets_cookie_and_returns_session(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _store_password(db_session, ADMIN_TEST_PASSWORD)
    caplog.set_level(logging.DEBUG)

    response = await client.post(
        "/api/v1/auth/login",
        json={"password": ADMIN_TEST_PASSWORD},
        headers={"User-Agent": "droutey-test-agent"},
    )

    assert response.status_code == 204
    assert response.content == b""
    set_cookie = response.headers["set-cookie"]
    lowered = set_cookie.lower()
    assert set_cookie.startswith("droutey_session=")
    assert "httponly" in lowered
    assert "samesite=strict" in lowered
    assert "path=/api" in lowered
    assert "domain=" not in lowered
    assert "secure" not in lowered
    assert "max-age=43200" in lowered

    token = response.cookies["droutey_session"]
    assert len(token) >= 43
    assert ADMIN_TEST_PASSWORD not in caplog.text
    assert token not in caplog.text

    admin_session = await db_session.scalar(select(AdminSession))
    assert admin_session is not None
    assert admin_session.token_hash == hash_secret(token)
    assert admin_session.token_hash != token
    assert admin_session.user_agent == "droutey-test-agent"
    assert admin_session.created_at == frozen_clock.now
    assert admin_session.last_seen_at == frozen_clock.now
    assert admin_session.expires_at == frozen_clock.now + timedelta(hours=12)

    session_response = await client.get("/api/v1/auth/session")
    assert session_response.status_code == 200
    assert session_response.json() == {"expires_at": "2026-01-16T00:00:00.000Z"}


async def test_cookie_is_secure_when_configured(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    app = create_app(make_settings(cookie_secure=True, admin_password=ADMIN_TEST_PASSWORD))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/v1/auth/login", json={"password": ADMIN_TEST_PASSWORD})
    assert response.status_code == 204
    lowered = response.headers["set-cookie"].lower()
    assert "secure" in lowered
    assert "httponly" in lowered
    assert "samesite=strict" in lowered
    assert "path=/api" in lowered
    assert "domain=" not in lowered


async def test_login_failure_returns_401_and_writes_ip_only_audit(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _store_password(db_session, ADMIN_TEST_PASSWORD)
    caplog.set_level(logging.DEBUG)
    wrong = "wrong-password-999"

    response = await client.post("/api/v1/auth/login", json={"password": wrong})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"
    assert await _session_count(db_session) == 0
    events = await _audit_events(db_session, "auth.login_failed")
    assert len(events) == 1
    assert events[0].actor is AuditActor.SYSTEM
    assert events[0].target_type == "admin"
    assert events[0].details == {"ip": "127.0.0.1"}
    assert wrong not in response.text
    assert ADMIN_TEST_PASSWORD not in response.text
    assert wrong not in caplog.text
    assert ADMIN_TEST_PASSWORD not in caplog.text
    assert wrong not in json.dumps(events[0].details)


async def test_no_default_password_every_login_fails_and_logs_how_to_set(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="droutey.services.auth")
    attempted = "some-attempted-password"

    response = await client.post("/api/v1/auth/login", json={"password": attempted})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"
    assert await _session_count(db_session) == 0
    assert "set-password" in caplog.text
    assert attempted not in caplog.text
    events = await _audit_events(db_session, "auth.login_failed")
    assert len(events) == 1
    assert events[0].details == {"ip": "127.0.0.1"}


async def test_login_throttle_returns_429_with_retry_after(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    await _store_password(db_session, ADMIN_TEST_PASSWORD)

    for _ in range(5):
        response = await client.post("/api/v1/auth/login", json={"password": "wrong-password-123"})
        assert response.status_code == 401

    throttled = await client.post("/api/v1/auth/login", json={"password": ADMIN_TEST_PASSWORD})
    assert throttled.status_code == 429
    assert throttled.json()["error"]["code"] == "too_many_login_attempts"
    assert int(throttled.headers["retry-after"]) >= 1
    assert await _session_count(db_session) == 0

    frozen_clock.advance(300)
    response = await client.post("/api/v1/auth/login", json={"password": ADMIN_TEST_PASSWORD})
    assert response.status_code == 204


async def test_expired_session_returns_401(
    admin_client: httpx.AsyncClient,
    frozen_clock: FrozenClock,
) -> None:
    assert (await admin_client.get("/api/v1/auth/session")).status_code == 200
    frozen_clock.advance(12 * 3600 + 1)
    response = await admin_client.get("/api/v1/auth/session")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


async def test_request_without_session_returns_401(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/auth/session")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


async def test_logout_deletes_session_and_clears_cookie(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    token = admin_client.cookies.get("droutey_session")
    assert token is not None
    assert await _session_count(db_session) == 1

    response = await admin_client.post("/api/v1/auth/logout")

    assert response.status_code == 204
    set_cookie = response.headers["set-cookie"].lower()
    assert "droutey_session=" in set_cookie
    assert "max-age=0" in set_cookie
    assert "path=/api" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=strict" in set_cookie
    assert await _session_count(db_session) == 0

    response = await admin_client.get("/api/v1/auth/session", headers={"cookie": f"droutey_session={token}"})
    assert response.status_code == 401


async def test_password_change_keeps_current_session_and_kills_others(
    admin_client: httpx.AsyncClient,
    app: object,
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
    other = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    async with other:
        login = await other.post("/api/v1/auth/login", json={"password": ADMIN_TEST_PASSWORD})
        assert login.status_code == 204
        assert (await other.get("/api/v1/auth/session")).status_code == 200
        assert await _session_count(db_session) == 2

        new_password = "New-Admin-Password-456"
        caplog.set_level(logging.DEBUG)
        response = await admin_client.post(
            "/api/v1/auth/password",
            json={"current_password": ADMIN_TEST_PASSWORD, "new_password": new_password},
        )
        assert response.status_code == 204

        assert (await admin_client.get("/api/v1/auth/session")).status_code == 200
        assert (await other.get("/api/v1/auth/session")).status_code == 401
        assert await _session_count(db_session) == 1
        current_token = admin_client.cookies.get("droutey_session")
        assert current_token is not None
        remaining_hash = await db_session.scalar(select(AdminSession.token_hash))
        assert remaining_hash == hash_secret(current_token)

        stored_hash = await db_session.scalar(
            select(AdminCredential.password_hash).where(AdminCredential.id == 1)
        )
        assert stored_hash is not None
        assert verify_password(stored_hash, new_password)
        assert not verify_password(stored_hash, ADMIN_TEST_PASSWORD)

        events = await _audit_events(db_session, "auth.password_changed")
        assert len(events) == 1
        assert events[0].actor is AuditActor.ADMIN
        assert events[0].target_type == "admin"
        assert events[0].details == {}
        assert new_password not in json.dumps(events[0].details)
        assert new_password not in caplog.text
        assert ADMIN_TEST_PASSWORD not in caplog.text

        old_login = await other.post("/api/v1/auth/login", json={"password": ADMIN_TEST_PASSWORD})
        assert old_login.status_code == 401
        new_login = await other.post("/api/v1/auth/login", json={"password": new_password})
        assert new_login.status_code == 204


async def test_password_change_rejects_wrong_current_and_short_new(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    original_hash = await db_session.scalar(
        select(AdminCredential.password_hash).where(AdminCredential.id == 1)
    )
    assert original_hash is not None

    wrong = await admin_client.post(
        "/api/v1/auth/password",
        json={"current_password": "not-the-password", "new_password": "New-Admin-Password-456"},
    )
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "invalid_credentials"

    short_secret = "short-pass"
    short = await admin_client.post(
        "/api/v1/auth/password",
        json={"current_password": ADMIN_TEST_PASSWORD, "new_password": short_secret},
    )
    assert short.status_code == 422
    assert short.json()["error"]["code"] == "validation_error"
    assert short_secret not in short.text
    assert "new_password" in json.dumps(short.json()["error"]["details"])

    assert (
        await db_session.scalar(select(AdminCredential.password_hash).where(AdminCredential.id == 1))
        == original_hash
    )
    assert await _audit_events(db_session, "auth.password_changed") == []


async def test_password_change_rejects_extra_fields(admin_client: httpx.AsyncClient) -> None:
    response = await admin_client.post(
        "/api/v1/auth/password",
        json={
            "current_password": ADMIN_TEST_PASSWORD,
            "new_password": "New-Admin-Password-456",
            "username": "admin",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_origin_mismatch_returns_403_and_match_is_allowed(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    await _store_password(db_session, ADMIN_TEST_PASSWORD)

    mismatched = await client.post(
        "/api/v1/auth/login",
        json={"password": ADMIN_TEST_PASSWORD},
        headers={"Origin": "http://evil.example"},
    )
    assert mismatched.status_code == 403
    assert mismatched.json()["error"]["code"] == "forbidden_origin"
    assert await _session_count(db_session) == 0

    null_origin = await client.post(
        "/api/v1/auth/login",
        json={"password": ADMIN_TEST_PASSWORD},
        headers={"Origin": "null"},
    )
    assert null_origin.status_code == 403

    matched = await client.post(
        "/api/v1/auth/login",
        json={"password": ADMIN_TEST_PASSWORD},
        headers={"Origin": "http://testserver"},
    )
    assert matched.status_code == 204
    assert await _session_count(db_session) == 1


async def test_origin_mismatch_is_enforced_on_authenticated_post(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    response = await admin_client.post("/api/v1/auth/logout", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden_origin"
    assert await _session_count(db_session) == 1


async def test_non_json_content_type_returns_415(
    client: httpx.AsyncClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "password-in-text-body"
    body = json.dumps({"password": secret}).encode()

    response = await client.post("/api/v1/auth/login", content=body, headers={"Content-Type": "text/plain"})
    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported_media_type"
    assert secret not in response.text
    assert secret not in caplog.text

    missing = await client.post("/api/v1/auth/login", content=body)
    assert missing.status_code == 415
    assert missing.json()["error"]["code"] == "unsupported_media_type"


async def test_json_content_type_with_charset_is_accepted(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/login",
        content=json.dumps({"password": "wrong-password-123"}).encode(),
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"


async def test_admin_body_larger_than_limit_returns_413(
    client: httpx.AsyncClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "x" * 70_000
    response = await client.post("/api/v1/auth/login", json={"password": secret})
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request_too_large"
    assert secret not in response.text
    assert secret not in caplog.text


async def test_admin_invalid_oversized_body_is_rejected_before_parsing(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/login",
        content=b"{" + b"x" * 70_000,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request_too_large"


async def test_admin_chunked_oversized_body_is_rejected(client: httpx.AsyncClient) -> None:
    async def chunks():
        for _ in range(8):
            yield b"x" * 10_000

    response = await client.post(
        "/api/v1/auth/login",
        content=chunks(),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "request_too_large"


async def test_last_seen_at_updates_at_most_once_per_minute(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    login_time = frozen_clock.now
    assert (await admin_client.get("/api/v1/auth/session")).status_code == 200
    assert await db_session.scalar(select(AdminSession.last_seen_at)) == login_time

    frozen_clock.advance(30)
    assert (await admin_client.get("/api/v1/auth/session")).status_code == 200
    assert await db_session.scalar(select(AdminSession.last_seen_at)) == login_time

    frozen_clock.advance(31)
    updated_at = frozen_clock.now
    assert (await admin_client.get("/api/v1/auth/session")).status_code == 200
    assert await db_session.scalar(select(AdminSession.last_seen_at)) == updated_at

    frozen_clock.advance(30)
    assert (await admin_client.get("/api/v1/auth/session")).status_code == 200
    assert await db_session.scalar(select(AdminSession.last_seen_at)) == updated_at


async def test_env_bootstrap_only_when_no_password_exists(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    no_env_app = create_app(make_settings())
    async with no_env_app.router.lifespan_context(no_env_app):
        pass
    assert await db_session.scalar(select(func.count()).select_from(AdminCredential)) == 0

    first_password = "First-Bootstrap-Password-123"
    first_app = create_app(make_settings(admin_password=first_password))
    async with first_app.router.lifespan_context(first_app):
        pass
    stored_hash = await db_session.scalar(select(AdminCredential.password_hash))
    assert stored_hash is not None
    assert verify_password(stored_hash, first_password)
    events = await _audit_events(db_session, "auth.password_changed")
    assert len(events) == 1
    assert events[0].actor is AuditActor.SYSTEM

    second_password = "Second-Bootstrap-Password-456"
    second_app = create_app(make_settings(admin_password=second_password))
    async with second_app.router.lifespan_context(second_app):
        pass
    stored_hash = await db_session.scalar(select(AdminCredential.password_hash))
    assert stored_hash is not None
    assert verify_password(stored_hash, first_password)
    assert not verify_password(stored_hash, second_password)
    events = await _audit_events(db_session, "auth.password_changed")
    assert len(events) == 1


async def test_env_bootstrap_rejects_short_password(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    app = create_app(make_settings(admin_password="short"))
    with pytest.raises(DrouteyError) as exc_info:
        async with app.router.lifespan_context(app):
            pass
    assert exc_info.value.code.value == "validation_error"
    assert "short" not in exc_info.value.message
    assert await db_session.scalar(select(func.count()).select_from(AdminCredential)) == 0


async def test_cli_set_password_stdin(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    frozen_clock: FrozenClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    password = "Cli-Password-123456"
    monkeypatch.setenv("DROUTEY_DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("DROUTEY_ENCRYPTION_KEY", TEST_ENCRYPTION_KEY)
    monkeypatch.setattr(sys, "stdin", io.StringIO(password + "\n"))
    get_settings.cache_clear()
    caplog.set_level(logging.DEBUG)
    try:
        assert await asyncio.to_thread(cli_main, ["set-password", "--stdin"]) == 0
    finally:
        get_settings.cache_clear()

    stored_hash = await db_session.scalar(select(AdminCredential.password_hash))
    assert stored_hash is not None
    assert verify_password(stored_hash, password)
    events = await _audit_events(db_session, "auth.password_changed")
    assert len(events) == 1
    assert events[0].actor is AuditActor.CLI
    assert password not in json.dumps(events[0].details)
    assert password not in caplog.text

    login = await client.post("/api/v1/auth/login", json={"password": password})
    assert login.status_code == 204


async def test_cli_set_password_rejects_short_input(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DROUTEY_DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("DROUTEY_ENCRYPTION_KEY", TEST_ENCRYPTION_KEY)
    monkeypatch.setattr(sys, "stdin", io.StringIO("short\n"))
    get_settings.cache_clear()
    try:
        assert await asyncio.to_thread(cli_main, ["set-password", "--stdin"]) == 1
    finally:
        get_settings.cache_clear()

    captured = capsys.readouterr()
    assert "between 12 and 256" in captured.err
    assert await db_session.scalar(select(func.count()).select_from(AdminCredential)) == 0


async def test_cli_set_password_interactive_and_mismatch(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    frozen_clock: FrozenClock,
) -> None:
    password = "Interactive-Pass-123"
    monkeypatch.setenv("DROUTEY_DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("DROUTEY_ENCRYPTION_KEY", TEST_ENCRYPTION_KEY)
    responses = iter([password, password])
    monkeypatch.setattr("droutey.cli.getpass.getpass", lambda _prompt="": next(responses))
    get_settings.cache_clear()
    try:
        assert await asyncio.to_thread(cli_main, ["set-password"]) == 0
    finally:
        get_settings.cache_clear()
    stored_hash = await db_session.scalar(select(AdminCredential.password_hash))
    assert stored_hash is not None
    assert verify_password(stored_hash, password)

    mismatch = iter([password, "Different-Pass-123"])
    monkeypatch.setattr("droutey.cli.getpass.getpass", lambda _prompt="": next(mismatch))
    get_settings.cache_clear()
    try:
        assert await asyncio.to_thread(cli_main, ["set-password"]) == 1
    finally:
        get_settings.cache_clear()
    assert "match" in capsys.readouterr().err
    assert await db_session.scalar(select(AdminCredential.password_hash)) == stored_hash


async def test_password_change_service_deletes_all_sessions_when_no_keep(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    assert await _session_count(db_session) == 1
    deleted = await auth_service.delete_other_sessions(db_session)
    await db_session.commit()
    assert deleted == 1
    assert await _session_count(db_session) == 0
