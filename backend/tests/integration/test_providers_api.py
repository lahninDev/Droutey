"""Integration tests for admin provider management (T-203, API §3.4)."""

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.db.models import AuditActor, AuditEvent, KeyStatus, Provider, RequestLog
from droutey.errors import ErrorCode
from droutey.proxy.registry import ActiveRequest
from droutey.security.crypto import CredentialCipher
from tests.conftest import TEST_ENCRYPTION_KEY, FrozenClock
from tests.factories import make_key, make_request_log
from tests.fakes.upstream import FakeUpstream

OPENAI_CREDENTIAL = "sk-upstream-secret-value-x9Qz"
ANTHROPIC_CREDENTIAL = "sk-ant-upstream-secret-value-7Kp2"


async def _create_provider(client: httpx.AsyncClient, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": "openai-main",
        "kind": "openai",
        "base_url": "https://api.openai.com/v1",
        "credential": OPENAI_CREDENTIAL,
    }
    payload.update(overrides)
    response = await client.post("/api/v1/providers", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _load_provider(session: AsyncSession, provider_id: UUID) -> Provider | None:
    session.expire_all()
    return await session.get(Provider, provider_id)


async def _audit_events(session: AsyncSession, action: str | None = None) -> list[AuditEvent]:
    session.expire_all()
    statement = select(AuditEvent).order_by(AuditEvent.at)
    if action is not None:
        statement = statement.where(AuditEvent.action == action)
    result = await session.scalars(statement)
    return list(result.all())


@asynccontextmanager
async def _injected_http_client(app: FastAPI, http_client: httpx.AsyncClient) -> AsyncIterator[None]:
    previous = app.state.http_client
    app.state.http_client = http_client
    try:
        yield
    finally:
        app.state.http_client = previous


async def test_create_provider_encrypts_credential_and_audits(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    credential = "sk-upstream-secret-value-x9Qz"

    response = await admin_client.post(
        "/api/v1/providers",
        json={
            "name": "openai-main",
            "kind": "openai",
            "base_url": "https://api.openai.com/v1/",
            "credential": credential,
            "daily_cost_limit": "5",
            "monthly_cost_limit": None,
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {
        "id",
        "name",
        "kind",
        "base_url",
        "credential_hint",
        "enabled",
        "daily_cost_limit",
        "monthly_cost_limit",
        "key_count",
        "created_at",
        "updated_at",
    }
    assert body["name"] == "openai-main"
    assert body["kind"] == "openai"
    assert body["base_url"] == "https://api.openai.com/v1"
    assert body["credential_hint"] == "…x9Qz"
    assert body["enabled"] is True
    assert body["daily_cost_limit"] == "5.000000"
    assert body["monthly_cost_limit"] is None
    assert body["key_count"] == 0
    assert body["created_at"] == "2026-01-15T12:00:00.000Z"
    assert body["updated_at"] == "2026-01-15T12:00:00.000Z"
    assert credential not in response.text
    assert credential not in caplog.text

    provider = await _load_provider(db_session, UUID(str(body["id"])))
    assert provider is not None
    provider_id = provider.id
    ciphertext = provider.credential_ciphertext
    assert ciphertext != credential
    assert credential not in ciphertext
    cipher = CredentialCipher(TEST_ENCRYPTION_KEY)
    assert cipher.decrypt(ciphertext) == credential
    assert provider.daily_cost_limit == Decimal("5.000000")
    assert provider.created_at == frozen_clock.now

    events = await _audit_events(db_session, "provider.created")
    assert len(events) == 1
    event = events[0]
    assert event.actor is AuditActor.ADMIN
    assert event.target_type == "provider"
    assert event.target_id == provider_id
    assert event.details["name"] == "openai-main"
    assert event.details["kind"] == "openai"
    assert event.details["base_url"] == "https://api.openai.com/v1"
    assert credential not in json.dumps(event.details)
    assert ciphertext not in json.dumps(event.details)


async def test_duplicate_provider_name_returns_409(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    await _create_provider(admin_client, name="duplicate", credential=OPENAI_CREDENTIAL)
    second_secret = "sk-second-secret-value-5555"

    response = await admin_client.post(
        "/api/v1/providers",
        json={
            "name": "duplicate",
            "kind": "openai",
            "base_url": "https://api.openai.com/v1",
            "credential": second_secret,
        },
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"
    assert second_secret not in response.text
    events = await _audit_events(db_session, "provider.created")
    assert len(events) == 1


async def test_list_providers_by_name_with_key_counts_and_get(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    zeta = await _create_provider(admin_client, name="zeta", credential=OPENAI_CREDENTIAL)
    await _create_provider(
        admin_client,
        name="alpha",
        kind="anthropic",
        base_url="https://api.anthropic.com",
        credential=ANTHROPIC_CREDENTIAL,
    )
    zeta_provider = await _load_provider(db_session, UUID(str(zeta["id"])))
    assert zeta_provider is not None
    await make_key(db_session, zeta_provider)
    await make_key(db_session, zeta_provider, status=KeyStatus.DISABLED)
    await make_key(
        db_session,
        zeta_provider,
        status=KeyStatus.REVOKED,
        revoked_at=clock.utcnow(),
    )
    await db_session.commit()

    response = await admin_client.get("/api/v1/providers")

    assert response.status_code == 200
    items = response.json()
    assert [item["name"] for item in items] == ["alpha", "zeta"]
    assert [item["key_count"] for item in items] == [0, 3]
    assert items[1]["id"] == zeta["id"]
    assert OPENAI_CREDENTIAL not in response.text
    assert ANTHROPIC_CREDENTIAL not in response.text
    assert ANTHROPIC_CREDENTIAL not in caplog.text
    assert OPENAI_CREDENTIAL not in caplog.text

    single = await admin_client.get(f"/api/v1/providers/{zeta['id']}")
    assert single.status_code == 200
    assert single.json() == zeta | {"key_count": 3}

    missing = await admin_client.get(f"/api/v1/providers/{uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


async def test_update_patch_semantics_null_clears_limits_and_audits(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    created = await _create_provider(
        admin_client,
        name="before",
        daily_cost_limit="2.5",
        monthly_cost_limit="20",
        credential=OPENAI_CREDENTIAL,
    )
    provider_id = created["id"]

    response = await admin_client.patch(
        f"/api/v1/providers/{provider_id}",
        json={
            "name": "after",
            "base_url": "https://api.openai.com/v1/",
            "daily_cost_limit": None,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "after"
    assert body["base_url"] == "https://api.openai.com/v1"
    assert body["daily_cost_limit"] is None
    assert body["monthly_cost_limit"] == "20.000000"
    assert body["enabled"] is True
    assert body["key_count"] == 0
    assert body["aborted_requests"] == 0
    assert OPENAI_CREDENTIAL not in response.text

    events = await _audit_events(db_session, "provider.updated")
    assert len(events) == 1
    assert events[0].details["fields"] == ["daily_cost_limit", "name"]
    assert OPENAI_CREDENTIAL not in json.dumps(events[0].details)

    unchanged = await admin_client.patch(f"/api/v1/providers/{provider_id}", json={"enabled": True})
    assert unchanged.status_code == 200
    assert unchanged.json()["aborted_requests"] == 0
    assert len(await _audit_events(db_session, "provider.updated")) == 1

    base_url_change = await admin_client.patch(
        f"/api/v1/providers/{provider_id}",
        json={"base_url": "https://example.test/v1/", "monthly_cost_limit": None},
    )
    assert base_url_change.status_code == 200
    assert base_url_change.json()["base_url"] == "https://example.test/v1"
    assert base_url_change.json()["monthly_cost_limit"] is None
    events = await _audit_events(db_session, "provider.updated")
    assert len(events) == 2
    # Both events have the same frozen timestamp, so their order is unspecified.
    assert sorted(event.details["fields"] for event in events) == [
        ["base_url", "monthly_cost_limit"],
        ["daily_cost_limit", "name"],
    ]
    assert OPENAI_CREDENTIAL not in caplog.text


async def test_update_rejects_null_non_nullable_fields_immutable_kind_and_bad_values(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    created = await _create_provider(admin_client, name="valid", credential=OPENAI_CREDENTIAL)
    provider_id = created["id"]

    for payload in (
        {"name": None},
        {"base_url": None},
        {"enabled": None},
        {"kind": "anthropic"},
        {"unexpected": True},
        {"name": "Bad_Name"},
        {"base_url": "ftp://api.openai.com/v1"},
        {"base_url": "https://user:password@api.openai.com/v1"},
        {"daily_cost_limit": "-1"},
        {"daily_cost_limit": "0.1234567"},
    ):
        response = await admin_client.patch(f"/api/v1/providers/{provider_id}", json=payload)
        assert response.status_code == 422, (payload, response.text)
        assert response.json()["error"]["code"] == "validation_error"
        assert "user:password" not in response.text
        assert OPENAI_CREDENTIAL not in response.text

    provider = await _load_provider(db_session, UUID(str(provider_id)))
    assert provider is not None
    assert provider.name == "valid"
    assert provider.base_url == "https://api.openai.com/v1"
    assert await _audit_events(db_session, "provider.updated") == []


async def test_update_existing_name_conflict_returns_409(
    admin_client: httpx.AsyncClient,
) -> None:
    first = await _create_provider(admin_client, name="first", credential=OPENAI_CREDENTIAL)
    await _create_provider(admin_client, name="second", credential=ANTHROPIC_CREDENTIAL)

    response = await admin_client.patch(f"/api/v1/providers/{first['id']}", json={"name": "second"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"


async def test_disabling_provider_aborts_in_flight_requests(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
    db_session: AsyncSession,
) -> None:
    created = await _create_provider(admin_client, name="disable-me")
    provider_id = UUID(str(created["id"]))
    entry = ActiveRequest(
        request_id=uuid4(),
        key_id=uuid4(),
        provider_id=provider_id,
        started_at=clock.utcnow(),
        model="gpt-test",
        stream=True,
    )
    registry = app.state.registry
    registry.register(entry)

    response = await admin_client.patch(f"/api/v1/providers/{provider_id}", json={"enabled": False})

    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is False
    assert body["aborted_requests"] == 1
    assert entry.aborted is True
    assert entry.abort_reason is ErrorCode.PROVIDER_DISABLED
    assert entry.abort_event.is_set()
    provider = await _load_provider(db_session, provider_id)
    assert provider is not None
    assert provider.enabled is False

    again = await admin_client.patch(f"/api/v1/providers/{provider_id}", json={"enabled": False})
    assert again.status_code == 200
    assert again.json()["aborted_requests"] == 0

    enabled = await admin_client.patch(f"/api/v1/providers/{provider_id}", json={"enabled": True})
    assert enabled.status_code == 200
    assert enabled.json()["aborted_requests"] == 0
    assert entry.aborted is True
    registry.unregister(entry.request_id)


async def test_replace_credential_changes_hint_and_decrypts_to_new_value(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    old_credential = "sk-old-credential-secret-AAAA"
    new_credential = "sk-new-credential-secret-BBBB"
    created = await _create_provider(admin_client, credential=old_credential)
    assert created["credential_hint"] == "…AAAA"
    caplog.set_level(logging.DEBUG)

    response = await admin_client.put(
        f"/api/v1/providers/{created['id']}/credential",
        json={"credential": new_credential},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["credential_hint"] == "…BBBB"
    assert "credential" not in body
    assert "credential_ciphertext" not in body
    assert old_credential not in response.text
    assert new_credential not in response.text

    provider = await _load_provider(db_session, UUID(str(created["id"])))
    assert provider is not None
    provider_id = provider.id
    cipher = CredentialCipher(TEST_ENCRYPTION_KEY)
    assert cipher.decrypt(provider.credential_ciphertext) == new_credential
    assert provider.credential_hint == "…BBBB"

    events = await _audit_events(db_session, "provider.credential_replaced")
    assert len(events) == 1
    assert events[0].target_id == provider_id
    assert old_credential not in json.dumps(events[0].details)
    assert new_credential not in json.dumps(events[0].details)
    assert old_credential not in caplog.text
    assert new_credential not in caplog.text

    for bad_credential in ("", "x" * 4097):
        bad = await admin_client.put(
            f"/api/v1/providers/{created['id']}/credential",
            json={"credential": bad_credential},
        )
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "validation_error"

    missing = await admin_client.put(
        f"/api/v1/providers/{uuid4()}/credential", json={"credential": new_credential}
    )
    assert missing.status_code == 404


async def test_create_validation_rejects_bad_fields_without_echoing_secrets(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    secret = "sk-validation-secret-should-not-echo-1234"
    bad_payloads: list[dict[str, object]] = [
        {"name": "Upper"},
        {"name": "has_underscore"},
        {"name": ""},
        {"credential": ""},
        {"credential": "x" * 4097},
        {"daily_cost_limit": "-0.01"},
        {"monthly_cost_limit": "1.1234567"},
        {"kind": "gemini"},
        {"base_url": "ftp://api.openai.com/v1"},
        {"base_url": "api.openai.com/v1"},
        {"base_url": "https://"},
        {"base_url": "https://api.openai.com/v1?x=1"},
        {"base_url": "https://api.openai.com/v1#frag"},
        {"base_url": "https://user:pass@api.openai.com/v1"},
        {"base_url": "https://api.openai.com:notaport/v1"},
        {"base_url": "https://api.openai.com/v1 with space"},
        {"base_url": "https://api.openai.com/" + "a" * 500},
        {"base_url": ""},
        {"extra_field": "nope"},
    ]
    for overrides in bad_payloads:
        payload: dict[str, object] = {
            "name": "valid-name",
            "kind": "openai",
            "base_url": "https://api.openai.com/v1",
            "credential": secret,
        }
        payload.update(overrides)
        response = await admin_client.post("/api/v1/providers", json=payload)
        assert response.status_code == 422, (overrides, response.text)
        assert response.json()["error"]["code"] == "validation_error"
        assert secret not in response.text
        assert "user:pass" not in response.text

    session_result = await db_session.scalars(select(Provider))
    assert list(session_result.all()) == []


async def test_delete_provider_requires_no_keys_and_audits(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    used = await _create_provider(admin_client, name="used", credential=OPENAI_CREDENTIAL)
    used_provider = await _load_provider(db_session, UUID(str(used["id"])))
    assert used_provider is not None
    await make_key(
        db_session,
        used_provider,
        status=KeyStatus.REVOKED,
        revoked_at=clock.utcnow(),
    )
    await db_session.commit()

    conflict = await admin_client.delete(f"/api/v1/providers/{used['id']}")
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "conflict"
    assert await _load_provider(db_session, used_provider.id) is not None
    assert await _audit_events(db_session, "provider.deleted") == []

    unused = await _create_provider(admin_client, name="unused", credential=ANTHROPIC_CREDENTIAL)
    response = await admin_client.delete(f"/api/v1/providers/{unused['id']}")

    assert response.status_code == 204
    assert response.content == b""
    assert await _load_provider(db_session, UUID(str(unused["id"]))) is None
    events = await _audit_events(db_session, "provider.deleted")
    assert len(events) == 1
    assert events[0].target_id == UUID(str(unused["id"]))
    assert events[0].details == {"name": "unused"}
    assert ANTHROPIC_CREDENTIAL not in json.dumps(events[0].details)
    assert ANTHROPIC_CREDENTIAL not in caplog.text

    missing = await admin_client.delete(f"/api/v1/providers/{uuid4()}")
    assert missing.status_code == 404


async def test_provider_routes_require_admin_session(client: httpx.AsyncClient) -> None:
    listing = await client.get("/api/v1/providers")
    assert listing.status_code == 401
    assert listing.json()["error"]["code"] == "unauthorized"

    created = await client.post(
        "/api/v1/providers",
        json={
            "name": "nope",
            "kind": "openai",
            "base_url": "https://api.openai.com/v1",
            "credential": OPENAI_CREDENTIAL,
        },
    )
    assert created.status_code == 401
    assert created.json()["error"]["code"] == "unauthorized"
    assert OPENAI_CREDENTIAL not in created.text


async def test_provider_connectivity_success_records_request(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
    frozen_clock: FrozenClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    created = await _create_provider(admin_client, name="conn-openai", credential=OPENAI_CREDENTIAL)
    fake = FakeUpstream(
        json_body={"object": "list", "data": [{"id": "gpt-a"}, {"id": "gpt-b"}, {"id": "gpt-c"}]}
    )
    async with (
        httpx.AsyncClient(transport=fake.transport()) as upstream_client,
        _injected_http_client(app, upstream_client),
    ):
        response = await admin_client.post(f"/api/v1/providers/{created['id']}/test")

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "ok": True,
        "upstream_status": 200,
        "latency_ms": 0,
        "message": "Upstream connection successful.",
        "model_count": 3,
    }
    assert fake.call_count == 1
    request = fake.last_request
    assert request is not None
    assert request.method == "GET"
    assert str(request.url) == "https://api.openai.com/v1/models"
    assert request.headers["authorization"] == f"Bearer {OPENAI_CREDENTIAL}"
    assert request.headers["user-agent"].startswith("droutey/")
    assert request.headers["accept-encoding"] == "identity"
    assert request.extensions["timeout"] == {
        "connect": 10.0,
        "read": 10.0,
        "write": 10.0,
        "pool": 10.0,
    }
    assert OPENAI_CREDENTIAL not in response.text
    assert OPENAI_CREDENTIAL not in caplog.text


async def test_provider_connectivity_anthropic_works_when_disabled(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
) -> None:
    created = await _create_provider(
        admin_client,
        name="conn-anthropic",
        kind="anthropic",
        base_url="https://api.anthropic.com/",
        credential=ANTHROPIC_CREDENTIAL,
        enabled=False,
    )
    assert created["enabled"] is False
    fake = FakeUpstream(json_body={"data": [{"id": "claude-a"}, {"id": "claude-b"}], "has_more": False})
    async with (
        httpx.AsyncClient(transport=fake.transport()) as upstream_client,
        _injected_http_client(app, upstream_client),
    ):
        response = await admin_client.post(f"/api/v1/providers/{created['id']}/test")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["upstream_status"] == 200
    assert body["model_count"] == 2
    request = fake.last_request
    assert request is not None
    assert str(request.url) == "https://api.anthropic.com/v1/models"
    assert request.headers["x-api-key"] == ANTHROPIC_CREDENTIAL
    assert "authorization" not in request.headers
    assert request.headers["anthropic-version"] == "2023-06-01"


async def test_provider_connectivity_upstream_401_returns_not_ok_without_body(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    created = await _create_provider(admin_client, name="conn-401", credential=OPENAI_CREDENTIAL)
    fake = FakeUpstream(
        status_code=401,
        json_body={"error": {"message": "upstream says secret-body-detail"}},
    )
    async with (
        httpx.AsyncClient(transport=fake.transport()) as upstream_client,
        _injected_http_client(app, upstream_client),
    ):
        response = await admin_client.post(f"/api/v1/providers/{created['id']}/test")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["upstream_status"] == 401
    assert body["model_count"] is None
    assert body["message"] == "Upstream returned HTTP 401."
    assert isinstance(body["latency_ms"], int)
    assert body["latency_ms"] >= 0
    assert "secret-body-detail" not in response.text
    assert OPENAI_CREDENTIAL not in response.text
    assert OPENAI_CREDENTIAL not in caplog.text


async def test_provider_connectivity_connect_error(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    created = await _create_provider(admin_client, name="conn-error", credential=OPENAI_CREDENTIAL)
    fake = FakeUpstream(error=httpx.ConnectError("connection refused"))
    async with (
        httpx.AsyncClient(transport=fake.transport()) as upstream_client,
        _injected_http_client(app, upstream_client),
    ):
        response = await admin_client.post(f"/api/v1/providers/{created['id']}/test")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["upstream_status"] is None
    assert body["model_count"] is None
    assert body["message"] == "Upstream request failed (ConnectError)."
    assert OPENAI_CREDENTIAL not in response.text
    assert OPENAI_CREDENTIAL not in caplog.text


async def test_provider_connectivity_timeout(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
) -> None:
    created = await _create_provider(admin_client, name="conn-timeout", credential=OPENAI_CREDENTIAL)
    fake = FakeUpstream(error=httpx.ReadTimeout("timed out"))
    async with (
        httpx.AsyncClient(transport=fake.transport()) as upstream_client,
        _injected_http_client(app, upstream_client),
    ):
        response = await admin_client.post(f"/api/v1/providers/{created['id']}/test")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["upstream_status"] is None
    assert body["model_count"] is None
    assert body["message"] == "Upstream request timed out."
    assert OPENAI_CREDENTIAL not in response.text


async def test_provider_connectivity_unknown_provider_and_decrypt_failure(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    missing = await admin_client.post(f"/api/v1/providers/{uuid4()}/test")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"

    created = await _create_provider(admin_client, name="conn-corrupt", credential=OPENAI_CREDENTIAL)
    provider = await _load_provider(db_session, UUID(str(created["id"])))
    assert provider is not None
    corrupted = "not-a-valid-fernet-token"
    provider.credential_ciphertext = corrupted
    await db_session.commit()
    caplog.set_level(logging.DEBUG)
    fake = FakeUpstream()
    async with (
        httpx.AsyncClient(transport=fake.transport()) as upstream_client,
        _injected_http_client(app, upstream_client),
    ):
        response = await admin_client.post(f"/api/v1/providers/{created['id']}/test")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert fake.call_count == 0
    assert f"credential decryption failed for provider {created['id']}" in caplog.text
    assert corrupted not in response.text
    assert OPENAI_CREDENTIAL not in response.text
    assert OPENAI_CREDENTIAL not in caplog.text


async def test_delete_provider_keeps_its_request_logs(
    admin_client: httpx.AsyncClient, db_session: AsyncSession
) -> None:
    created = await _create_provider(admin_client, name="used", credential=OPENAI_CREDENTIAL)
    log = await make_request_log(db_session, provider_id=UUID(str(created["id"])))
    await db_session.commit()

    response = await admin_client.delete(f"/api/v1/providers/{created['id']}")

    assert response.status_code == 204, response.text
    provider_id = await db_session.scalar(select(RequestLog.provider_id).where(RequestLog.id == log.id))
    assert provider_id is None
    assert (await admin_client.get("/api/v1/requests")).json()["items"][0]["provider_name"] is None
