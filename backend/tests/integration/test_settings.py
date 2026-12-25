"""Integration tests for router settings, audit listing and the proxy CLI (T-202)."""

import asyncio
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from droutey.cli import main as cli_main
from droutey.config import get_settings
from droutey.db.models import AuditActor, AuditEvent, RouterSettings
from droutey.errors import DrouteyError, ErrorCode
from tests.conftest import TEST_DATABASE_URL, TEST_ENCRYPTION_KEY, FrozenClock


async def _audit_events(session: AsyncSession) -> list[AuditEvent]:
    await session.rollback()
    result = await session.scalars(select(AuditEvent).order_by(AuditEvent.at, AuditEvent.action))
    return list(result.all())


async def _settings_row(session: AsyncSession) -> RouterSettings:
    await session.rollback()
    row = await session.get(RouterSettings, 1)
    assert row is not None
    return row


def _read_committed_proxy_enabled() -> bool:
    async def read() -> bool:
        engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
        try:
            async with engine.connect() as connection:
                value = await connection.scalar(
                    text("SELECT proxy_enabled FROM router_settings WHERE id = 1")
                )
            return bool(value)
        finally:
            await engine.dispose()

    return asyncio.run(read())


class CheckingRegistry:
    """Fake registry that observes committed DB state at the moment abort_all is called."""

    def __init__(self) -> None:
        self.calls: list[ErrorCode] = []
        self.observed_proxy_enabled: bool | None = None

    def abort_all(self, reason: ErrorCode) -> int:
        self.calls.append(reason)
        with ThreadPoolExecutor(max_workers=1) as executor:
            self.observed_proxy_enabled = executor.submit(_read_committed_proxy_enabled).result()
        return 3


async def test_get_settings_returns_kill_switch_state(
    admin_client: httpx.AsyncClient,
) -> None:
    response = await admin_client.get("/api/v1/settings")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"proxy_enabled", "updated_at", "aborted_requests"}
    assert body["proxy_enabled"] is True
    assert body["aborted_requests"] == 0
    assert body["updated_at"].endswith("Z")


async def test_toggle_writes_audit_and_same_value_is_noop(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    suspended = await admin_client.patch("/api/v1/settings", json={"proxy_enabled": False})
    assert suspended.status_code == 200
    body = suspended.json()
    assert body == {
        "proxy_enabled": False,
        "updated_at": "2026-01-15T12:00:00.000Z",
        "aborted_requests": 0,
    }
    row = await _settings_row(db_session)
    assert row.proxy_enabled is False
    assert row.updated_at == frozen_clock.now

    events = await _audit_events(db_session)
    assert len(events) == 1
    assert events[0].action == "router.suspended"
    assert events[0].actor is AuditActor.ADMIN
    assert events[0].target_type == "router"
    assert events[0].target_id is None
    assert events[0].details == {"proxy_enabled": False}
    assert events[0].at == frozen_clock.now

    frozen_clock.advance(60)
    noop = await admin_client.patch("/api/v1/settings", json={"proxy_enabled": False})
    assert noop.status_code == 200
    assert noop.json()["updated_at"] == "2026-01-15T12:00:00.000Z"
    row = await _settings_row(db_session)
    assert row.updated_at == frozen_clock.now - timedelta(seconds=60)
    assert len(await _audit_events(db_session)) == 1

    frozen_clock.advance(60)
    resumed = await admin_client.patch("/api/v1/settings", json={"proxy_enabled": True})
    assert resumed.status_code == 200
    assert resumed.json() == {
        "proxy_enabled": True,
        "updated_at": "2026-01-15T12:02:00.000Z",
        "aborted_requests": 0,
    }
    row = await _settings_row(db_session)
    assert row.proxy_enabled is True
    assert row.updated_at == frozen_clock.now

    events = await _audit_events(db_session)
    assert [event.action for event in events] == ["router.suspended", "router.resumed"]
    assert all(event.actor is AuditActor.ADMIN for event in events)
    assert events[1].details == {"proxy_enabled": True}


async def test_suspend_aborts_registry_after_commit(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
    db_session: AsyncSession,
) -> None:
    registry = CheckingRegistry()
    app.state.registry = registry

    response = await admin_client.patch("/api/v1/settings", json={"proxy_enabled": False})

    assert response.status_code == 200
    assert response.json()["aborted_requests"] == 3
    assert registry.calls == [ErrorCode.ROUTER_SUSPENDED]
    assert registry.observed_proxy_enabled is False
    assert (await _settings_row(db_session)).proxy_enabled is False

    resumed = await admin_client.patch("/api/v1/settings", json={"proxy_enabled": True})
    assert resumed.status_code == 200
    assert resumed.json()["aborted_requests"] == 0
    assert registry.calls == [ErrorCode.ROUTER_SUSPENDED]


async def test_settings_patch_validates_body_and_requires_auth(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
    db_session: AsyncSession,
) -> None:
    extra = await admin_client.patch(
        "/api/v1/settings",
        json={"proxy_enabled": False, "unexpected": True},
    )
    assert extra.status_code == 422
    assert extra.json()["error"]["code"] == "validation_error"
    assert (await _settings_row(db_session)).proxy_enabled is True
    assert await _audit_events(db_session) == []

    missing = await admin_client.patch("/api/v1/settings", json={})
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "validation_error"

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as anonymous:
        for path in ("/api/v1/settings", "/api/v1/audit-events"):
            response = await anonymous.get(path)
            assert response.status_code == 401
            assert response.json()["error"]["code"] == "unauthorized"


async def test_audit_pagination_is_stable_across_pages_with_timestamp_ties(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    base = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    rows = [
        (base, uuid.UUID(int=100), "event.100"),
        (base, uuid.UUID(int=101), "event.101"),
        (base + timedelta(seconds=10), uuid.UUID(int=102), "event.102"),
        (base + timedelta(seconds=20), uuid.UUID(int=103), "event.103"),
        (base + timedelta(seconds=20), uuid.UUID(int=104), "event.104"),
    ]
    for at, event_id, action in rows:
        db_session.add(
            AuditEvent(
                id=event_id,
                at=at,
                actor=AuditActor.ADMIN,
                action=action,
                target_type="key" if action == "event.103" else None,
                target_id=uuid.UUID(int=999) if action == "event.103" else None,
                details={"field": action},
            )
        )
    await db_session.commit()

    expected = [
        str(event_id) for _, event_id, _ in sorted(rows, key=lambda row: (row[0], row[1]), reverse=True)
    ]
    seen: list[str] = []
    pages: list[dict[str, object]] = []
    cursor: str | None = None
    while True:
        params: dict[str, object] = {"limit": 2}
        if cursor is not None:
            params["cursor"] = cursor
        response = await admin_client.get("/api/v1/audit-events", params=params)
        assert response.status_code == 200
        body = response.json()
        pages.append(body)
        seen.extend(item["id"] for item in body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert seen == expected
    assert [len(page["items"]) for page in pages] == [2, 2, 1]
    assert pages[-1]["next_cursor"] is None

    first = pages[0]["items"][0]
    assert set(first) == {"id", "at", "actor", "action", "target_type", "target_id", "details"}
    assert first == {
        "id": str(uuid.UUID(int=104)),
        "at": "2026-01-15T12:00:20.000Z",
        "actor": "admin",
        "action": "event.104",
        "target_type": None,
        "target_id": None,
        "details": {"field": "event.104"},
    }
    target = next(item for page in pages for item in page["items"] if item["action"] == "event.103")
    assert target["target_type"] == "key"
    assert target["target_id"] == str(uuid.UUID(int=999))


async def test_audit_pagination_does_not_shift_when_new_events_arrive(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    base = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    ids = [uuid.UUID(int=200 + i) for i in range(4)]
    for offset, event_id in enumerate(ids):
        db_session.add(
            AuditEvent(
                id=event_id,
                at=base + timedelta(seconds=offset),
                actor=AuditActor.SYSTEM,
                action=f"event.{offset}",
            )
        )
    await db_session.commit()

    first = await admin_client.get("/api/v1/audit-events", params={"limit": 2})
    assert first.status_code == 200
    assert [item["id"] for item in first.json()["items"]] == [str(ids[3]), str(ids[2])]

    newer_id = uuid.UUID(int=999)
    db_session.add(
        AuditEvent(
            id=newer_id,
            at=base + timedelta(seconds=100),
            actor=AuditActor.ADMIN,
            action="event.new",
        )
    )
    await db_session.commit()

    second = await admin_client.get(
        "/api/v1/audit-events",
        params={"limit": 2, "cursor": first.json()["next_cursor"]},
    )
    assert second.status_code == 200
    assert [item["id"] for item in second.json()["items"]] == [str(ids[1]), str(ids[0])]
    assert second.json()["next_cursor"] is None


async def test_audit_pagination_rejects_bad_cursor_and_limit(
    admin_client: httpx.AsyncClient,
) -> None:
    bad_cursor = await admin_client.get("/api/v1/audit-events", params={"cursor": "not-a-cursor"})
    assert bad_cursor.status_code == 422
    assert bad_cursor.json()["error"]["code"] == "validation_error"

    too_many = await admin_client.get("/api/v1/audit-events", params={"limit": 201})
    assert too_many.status_code == 422
    assert too_many.json()["error"]["code"] == "validation_error"

    zero = await admin_client.get("/api/v1/audit-events", params={"limit": 0})
    assert zero.status_code == 422


async def test_cli_proxy_suspend_resume_status(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    frozen_clock: FrozenClock,
) -> None:
    monkeypatch.setenv("DROUTEY_DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("DROUTEY_ENCRYPTION_KEY", TEST_ENCRYPTION_KEY)
    get_settings.cache_clear()
    try:
        assert await asyncio.to_thread(cli_main, ["proxy", "status"]) == 0
        assert capsys.readouterr().out.strip() == "enabled"

        assert await asyncio.to_thread(cli_main, ["proxy", "suspend"]) == 0
        assert (await _settings_row(db_session)).proxy_enabled is False
        assert await asyncio.to_thread(cli_main, ["proxy", "status"]) == 0
        assert capsys.readouterr().out.strip() == "suspended"

        assert await asyncio.to_thread(cli_main, ["proxy", "suspend"]) == 0
        events = await _audit_events(db_session)
        assert [event.action for event in events] == ["router.suspended"]
        assert events[0].actor is AuditActor.CLI
        assert events[0].target_type == "router"
        assert events[0].details == {"proxy_enabled": False}
        assert events[0].at == frozen_clock.now

        frozen_clock.advance(30)
        assert await asyncio.to_thread(cli_main, ["proxy", "resume"]) == 0
        assert (await _settings_row(db_session)).proxy_enabled is True
        assert await asyncio.to_thread(cli_main, ["proxy", "status"]) == 0
        assert capsys.readouterr().out.strip() == "enabled"

        events = await _audit_events(db_session)
        assert [event.action for event in events] == ["router.suspended", "router.resumed"]
        assert all(event.actor is AuditActor.CLI for event in events)
        assert events[1].details == {"proxy_enabled": True}
    finally:
        get_settings.cache_clear()


def test_cli_proxy_requires_subcommand() -> None:
    with pytest.raises(SystemExit):
        cli_main(["proxy"])


async def test_cli_proxy_reports_errors(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DROUTEY_DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("DROUTEY_ENCRYPTION_KEY", TEST_ENCRYPTION_KEY)
    get_settings.cache_clear()
    try:
        from droutey import cli

        async def failing_status() -> bool:
            raise DrouteyError(ErrorCode.INTERNAL_ERROR, "boom")

        monkeypatch.setattr(cli, "_read_proxy_enabled", failing_status)
        assert await asyncio.to_thread(cli_main, ["proxy", "status"]) == 1
        assert "boom" in capsys.readouterr().err
    finally:
        get_settings.cache_clear()
