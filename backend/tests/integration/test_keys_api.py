"""Integration tests for local key management (T-204, API §3.5, ARCHITECTURE §5)."""

import json
import logging
import re
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.db.models import AuditActor, AuditEvent, LocalKey
from droutey.db.queries import keys as key_queries
from droutey.db.queries import providers as provider_queries
from droutey.errors import ErrorCode
from droutey.proxy.registry import ActiveRequest
from droutey.security.keys import hash_secret
from droutey.services import keys as keys_service
from tests.conftest import FrozenClock
from tests.factories import make_provider

KEY_SECRET_RE = re.compile(r"^drt_[A-Za-z0-9_-]{43}$")


async def _create_provider(session: AsyncSession, **overrides: Any) -> Any:
    provider = await make_provider(session, **overrides)
    await session.commit()
    return provider


def _key_payload(provider_id: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": f"key-{uuid.uuid4().hex[:8]}",
        "provider_id": str(provider_id),
    }
    payload.update(overrides)
    return payload


async def _create_key(client: httpx.AsyncClient, provider_id: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    response = await client.post("/api/v1/keys", json=_key_payload(provider_id, **overrides))
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


async def _audit_events(session: AsyncSession) -> list[AuditEvent]:
    result = await session.scalars(select(AuditEvent).order_by(AuditEvent.at, AuditEvent.action))
    return list(result.all())


async def _key_row(session: AsyncSession, key_id: str) -> LocalKey:
    key = await session.get(LocalKey, uuid.UUID(key_id))
    assert key is not None
    return key


async def test_create_returns_secret_once_with_full_key_out_shape(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider = await _create_provider(db_session, name="anthropic-main")
    caplog.set_level(logging.DEBUG)

    response = await admin_client.post(
        "/api/v1/keys",
        json=_key_payload(
            provider.id,
            name="hermes-agent",
            allowed_models=["claude-sonnet-*", "claude-opus-*"],
            rpm_limit=30,
            max_concurrency=2,
            daily_request_limit=1000,
            daily_cost_limit="1.5",
            monthly_cost_limit="0",
            max_request_seconds=120,
            expires_at="2026-01-15T13:30:00Z",
        ),
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"key", "secret"}
    secret = body["secret"]
    assert KEY_SECRET_RE.fullmatch(secret)
    key = body["key"]
    assert key["id"] == str(uuid.UUID(key["id"]))
    assert key["name"] == "hermes-agent"
    assert key["provider_id"] == str(provider.id)
    assert key["provider_name"] == "anthropic-main"
    assert key["key_prefix"] == secret[:12]
    assert key["status"] == "active"
    assert key["allowed_models"] == ["claude-sonnet-*", "claude-opus-*"]
    assert key["rpm_limit"] == 30
    assert key["max_concurrency"] == 2
    assert key["daily_request_limit"] == 1000
    assert key["daily_cost_limit"] == "1.500000"
    assert key["monthly_cost_limit"] == "0.000000"
    assert key["max_request_seconds"] == 120
    assert key["expires_at"] == "2026-01-15T13:30:00.000Z"
    assert key["created_at"] == "2026-01-15T12:00:00.000Z"
    assert key["updated_at"] == "2026-01-15T12:00:00.000Z"
    assert key["last_used_at"] is None
    assert key["revoked_at"] is None
    assert "key_hash" not in key
    assert "key_hash" not in response.text

    row = await _key_row(db_session, key["id"])
    assert row.key_hash not in response.text
    assert row.key_hash != secret
    assert row.key_hash == hash_secret(secret)
    assert secret not in caplog.text
    assert row.key_hash not in caplog.text

    events = await _audit_events(db_session)
    assert [event.action for event in events] == ["key.created"]
    assert events[0].actor is AuditActor.ADMIN
    assert events[0].target_type == "key"
    assert events[0].target_id == uuid.UUID(key["id"])
    assert events[0].details == {"name": "hermes-agent", "provider_id": str(provider.id)}
    assert secret not in json.dumps(events[0].details)
    assert row.key_hash not in json.dumps(events[0].details)


async def test_secret_and_hash_are_absent_from_every_other_response(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider = await _create_provider(db_session)
    caplog.set_level(logging.DEBUG)
    created = await _create_key(admin_client, provider.id, name="agent-one")
    key_id = created["key"]["id"]
    secret = created["secret"]
    row = await _key_row(db_session, key_id)
    assert secret not in caplog.text

    responses = [
        await admin_client.get(f"/api/v1/keys/{key_id}"),
        await admin_client.get("/api/v1/keys"),
        await admin_client.get("/api/v1/keys", params={"include_revoked": "true"}),
        await admin_client.patch(f"/api/v1/keys/{key_id}", json={"rpm_limit": 5}),
        await admin_client.post(f"/api/v1/keys/{key_id}/revoke"),
        await admin_client.get(f"/api/v1/keys/{key_id}"),
    ]
    for response in responses:
        assert response.status_code == 200, response.text
        assert secret not in response.text
        assert row.key_hash not in response.text
        assert "key_hash" not in response.text

    assert secret not in caplog.text
    assert row.key_hash not in caplog.text


async def test_list_filters_by_provider_status_and_revocation_and_orders_by_name(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    provider_a = await _create_provider(db_session, name="provider-a")
    provider_b = await _create_provider(db_session, name="provider-b")
    await _create_key(admin_client, provider_a.id, name="zeta")
    alpha = await _create_key(admin_client, provider_a.id, name="alpha")
    beta = await _create_key(admin_client, provider_b.id, name="beta")
    await admin_client.patch(f"/api/v1/keys/{alpha['key']['id']}", json={"status": "disabled"})
    await admin_client.post(f"/api/v1/keys/{beta['key']['id']}/revoke")

    default = await admin_client.get("/api/v1/keys")
    assert [item["name"] for item in default.json()] == ["alpha", "zeta"]

    by_provider = await admin_client.get("/api/v1/keys", params={"provider_id": str(provider_b.id)})
    assert by_provider.json() == []

    by_provider_revoked = await admin_client.get(
        "/api/v1/keys",
        params={"provider_id": str(provider_b.id), "include_revoked": "true"},
    )
    assert [item["name"] for item in by_provider_revoked.json()] == ["beta"]

    disabled = await admin_client.get("/api/v1/keys", params={"status": "disabled"})
    assert [item["name"] for item in disabled.json()] == ["alpha"]

    all_keys = await admin_client.get("/api/v1/keys", params={"include_revoked": "true"})
    assert [item["name"] for item in all_keys.json()] == ["alpha", "beta", "zeta"]
    statuses = {item["name"]: item["status"] for item in all_keys.json()}
    assert statuses == {"alpha": "disabled", "beta": "revoked", "zeta": "active"}


async def test_get_patch_revoke_missing_keys_return_404(
    admin_client: httpx.AsyncClient,
) -> None:
    missing = uuid.uuid4()
    get_response = await admin_client.get(f"/api/v1/keys/{missing}")
    assert get_response.status_code == 404
    assert get_response.json()["error"]["code"] == "not_found"

    patch_response = await admin_client.patch(f"/api/v1/keys/{missing}", json={"rpm_limit": 5})
    assert patch_response.status_code == 404
    assert patch_response.json()["error"]["code"] == "not_found"

    revoke_response = await admin_client.post(f"/api/v1/keys/{missing}/revoke")
    assert revoke_response.status_code == 404
    assert revoke_response.json()["error"]["code"] == "not_found"

    bad_id = await admin_client.get("/api/v1/keys/not-a-uuid")
    assert bad_id.status_code == 422
    assert bad_id.json()["error"]["code"] == "validation_error"


async def test_create_with_unknown_provider_returns_404(
    admin_client: httpx.AsyncClient,
) -> None:
    response = await admin_client.post("/api/v1/keys", json=_key_payload(uuid.uuid4()))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize(
    ("overrides", "expected_code"),
    [
        ({"name": "Bad-Name"}, "validation_error"),
        ({"name": "-leading"}, "validation_error"),
        ({"name": "a" * 65}, "validation_error"),
        ({"name": ""}, "validation_error"),
        ({"provider_id": "not-a-uuid"}, "validation_error"),
        ({"allowed_models": [f"m{i}" for i in range(51)]}, "validation_error"),
        ({"allowed_models": [""]}, "validation_error"),
        ({"allowed_models": ["x" * 129]}, "validation_error"),
        ({"rpm_limit": 0}, "validation_error"),
        ({"rpm_limit": -1}, "validation_error"),
        ({"max_concurrency": 0}, "validation_error"),
        ({"daily_request_limit": 0}, "validation_error"),
        ({"daily_cost_limit": "-0.01"}, "validation_error"),
        ({"monthly_cost_limit": "-1"}, "validation_error"),
        ({"daily_cost_limit": "1.1234567"}, "validation_error"),
        ({"max_request_seconds": 0}, "validation_error"),
        # Limit columns are INTEGER (int32); a value above int32 max must be a clean 422, not a 500.
        ({"rpm_limit": 2147483648}, "validation_error"),
        ({"max_concurrency": 2147483648}, "validation_error"),
        ({"daily_request_limit": 2147483648}, "validation_error"),
        ({"max_request_seconds": 2147483648}, "validation_error"),
        ({"expires_at": "2026-01-15T11:59:59Z"}, "validation_error"),
        ({"expires_at": "2026-01-15T12:00:00Z"}, "validation_error"),
        ({"expires_at": "2026-01-16T12:00:00"}, "validation_error"),
        ({"status": "active"}, "validation_error"),
        ({"extra_field": "nope"}, "validation_error"),
    ],
)
async def test_create_validation_errors(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    overrides: dict[str, Any],
    expected_code: str,
) -> None:
    provider = await _create_provider(db_session)
    payload: dict[str, Any] = {
        "name": f"key-{uuid.uuid4().hex[:8]}",
        "provider_id": str(provider.id),
    }
    payload.update(overrides)

    response = await admin_client.post("/api/v1/keys", json=payload)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == expected_code
    assert await db_session.scalar(select(LocalKey)) is None


async def test_create_requires_name_and_provider_id(admin_client: httpx.AsyncClient) -> None:
    missing_name = await admin_client.post("/api/v1/keys", json={"provider_id": str(uuid.uuid4())})
    assert missing_name.status_code == 422
    assert missing_name.json()["error"]["code"] == "validation_error"

    missing_provider = await admin_client.post("/api/v1/keys", json={"name": "agent"})
    assert missing_provider.status_code == 422
    assert missing_provider.json()["error"]["code"] == "validation_error"


async def test_duplicate_active_name_returns_409_but_revoked_name_is_reusable(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    provider = await _create_provider(db_session)
    first = await _create_key(admin_client, provider.id, name="agent-a")

    duplicate = await admin_client.post("/api/v1/keys", json=_key_payload(provider.id, name="agent-a"))
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"

    second = await _create_key(admin_client, provider.id, name="agent-b")
    rename_conflict = await admin_client.patch(
        f"/api/v1/keys/{second['key']['id']}", json={"name": "agent-a"}
    )
    assert rename_conflict.status_code == 409
    assert rename_conflict.json()["error"]["code"] == "conflict"

    revoked = await admin_client.post(f"/api/v1/keys/{first['key']['id']}/revoke")
    assert revoked.status_code == 200

    replacement = await _create_key(admin_client, provider.id, name="agent-a")
    assert replacement["key"]["id"] != first["key"]["id"]
    assert replacement["secret"] != first["secret"]

    rename_to_own = await admin_client.patch(
        f"/api/v1/keys/{replacement['key']['id']}", json={"name": "agent-a"}
    )
    assert rename_to_own.status_code == 200
    assert rename_to_own.json()["name"] == "agent-a"

    listed = await admin_client.get("/api/v1/keys", params={"include_revoked": "true"})
    names = [(item["name"], item["status"]) for item in listed.json()]
    assert sorted(names) == sorted([("agent-a", "revoked"), ("agent-a", "active"), ("agent-b", "active")])

    third = await _create_key(admin_client, provider.id, name="agent-c")
    await admin_client.post(f"/api/v1/keys/{third['key']['id']}/revoke")
    rename_to_revoked_name = await admin_client.patch(
        f"/api/v1/keys/{second['key']['id']}", json={"name": "agent-c"}
    )
    assert rename_to_revoked_name.status_code == 200
    assert rename_to_revoked_name.json()["name"] == "agent-c"


async def test_patch_validation_errors_and_provider_id_immutable(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    provider = await _create_provider(db_session, name="provider-one")
    other_provider = await _create_provider(db_session, name="provider-two")
    created = await _create_key(admin_client, provider.id, name="agent-one")
    key_id = created["key"]["id"]

    invalid_bodies: list[dict[str, Any]] = [
        {"provider_id": str(other_provider.id)},
        {"provider_id": str(provider.id)},
        {"name": "Bad-Name"},
        {"name": None},
        {"allowed_models": None},
        {"allowed_models": [""]},
        {"allowed_models": [f"m{i}" for i in range(51)]},
        {"status": "revoked"},
        {"status": None},
        {"rpm_limit": 0},
        {"max_concurrency": -1},
        {"daily_request_limit": 0},
        {"daily_cost_limit": "-1"},
        {"daily_cost_limit": "1.1234567"},
        {"max_request_seconds": 0},
        {"expires_at": "2026-01-16T12:00:00"},
        {"unknown_field": True},
    ]
    for body in invalid_bodies:
        response = await admin_client.patch(f"/api/v1/keys/{key_id}", json=body)
        assert response.status_code == 422, (body, response.text)
        assert response.json()["error"]["code"] == "validation_error"

    unchanged = await admin_client.get(f"/api/v1/keys/{key_id}")
    assert unchanged.status_code == 200
    assert unchanged.json()["name"] == "agent-one"
    assert unchanged.json()["provider_id"] == str(provider.id)


async def test_patch_null_clears_limits_and_omitted_fields_stay_unchanged(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await _create_provider(db_session)
    created = await _create_key(
        admin_client,
        provider.id,
        name="agent-limits",
        allowed_models=["claude-*"],
        rpm_limit=30,
        max_concurrency=2,
        daily_request_limit=100,
        daily_cost_limit="1.5",
        monthly_cost_limit="25",
        max_request_seconds=60,
        expires_at="2026-01-16T12:00:00Z",
    )
    key_id = created["key"]["id"]
    created_at = created["key"]["created_at"]

    empty = await admin_client.patch(f"/api/v1/keys/{key_id}", json={})
    assert empty.status_code == 200
    empty_body = empty.json()
    assert empty_body["aborted_requests"] == 0
    assert empty_body["name"] == "agent-limits"
    assert empty_body["allowed_models"] == ["claude-*"]
    assert empty_body["rpm_limit"] == 30
    assert empty_body["updated_at"] == created_at

    frozen_clock.advance(60)
    renamed = await admin_client.patch(f"/api/v1/keys/{key_id}", json={"name": "agent-renamed"})
    assert renamed.status_code == 200
    renamed_body = renamed.json()
    assert renamed_body["name"] == "agent-renamed"
    assert renamed_body["allowed_models"] == ["claude-*"]
    assert renamed_body["rpm_limit"] == 30
    assert renamed_body["max_concurrency"] == 2
    assert renamed_body["daily_request_limit"] == 100
    assert renamed_body["daily_cost_limit"] == "1.500000"
    assert renamed_body["monthly_cost_limit"] == "25.000000"
    assert renamed_body["max_request_seconds"] == 60
    assert renamed_body["expires_at"] == "2026-01-16T12:00:00.000Z"
    assert renamed_body["updated_at"] == "2026-01-15T12:01:00.000Z"
    assert renamed_body["aborted_requests"] == 0

    cleared = await admin_client.patch(
        f"/api/v1/keys/{key_id}",
        json={
            "rpm_limit": None,
            "max_concurrency": None,
            "daily_request_limit": None,
            "daily_cost_limit": None,
            "monthly_cost_limit": None,
            "max_request_seconds": None,
            "expires_at": None,
        },
    )
    assert cleared.status_code == 200
    cleared_body = cleared.json()
    for field in (
        "rpm_limit",
        "max_concurrency",
        "daily_request_limit",
        "daily_cost_limit",
        "monthly_cost_limit",
        "max_request_seconds",
        "expires_at",
    ):
        assert cleared_body[field] is None
    assert cleared_body["allowed_models"] == ["claude-*"]
    assert cleared_body["aborted_requests"] == 0

    cleared_models = await admin_client.patch(f"/api/v1/keys/{key_id}", json={"allowed_models": []})
    assert cleared_models.status_code == 200
    assert cleared_models.json()["allowed_models"] == []

    past_expiry = await admin_client.patch(
        f"/api/v1/keys/{key_id}", json={"expires_at": "2020-01-01T00:00:00Z"}
    )
    assert past_expiry.status_code == 200
    assert past_expiry.json()["expires_at"] == "2020-01-01T00:00:00.000Z"


async def test_full_state_machine_revoke_idempotent_and_audit_events(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await _create_provider(db_session)
    created = await _create_key(admin_client, provider.id, name="agent-state")
    key_id = created["key"]["id"]
    secret = created["secret"]
    row = await _key_row(db_session, key_id)

    disabled = await admin_client.patch(f"/api/v1/keys/{key_id}", json={"status": "disabled"})
    assert disabled.status_code == 200
    assert disabled.json()["status"] == "disabled"
    assert disabled.json()["revoked_at"] is None

    enabled = await admin_client.patch(f"/api/v1/keys/{key_id}", json={"status": "active"})
    assert enabled.status_code == 200
    assert enabled.json()["status"] == "active"

    noop_same_status = await admin_client.patch(f"/api/v1/keys/{key_id}", json={"status": "active"})
    assert noop_same_status.status_code == 200
    assert noop_same_status.json()["updated_at"] == enabled.json()["updated_at"]

    frozen_clock.advance(10)
    revoked = await admin_client.post(f"/api/v1/keys/{key_id}/revoke")
    assert revoked.status_code == 200
    revoked_body = revoked.json()
    assert revoked_body["status"] == "revoked"
    assert revoked_body["revoked_at"] == "2026-01-15T12:00:10.000Z"
    assert revoked_body["aborted_requests"] == 0

    for body in ({}, {"status": "active"}, {"status": "disabled"}, {"rpm_limit": 5}, {"name": "new"}):
        rejected = await admin_client.patch(f"/api/v1/keys/{key_id}", json=body)
        assert rejected.status_code == 409, (body, rejected.text)
        assert rejected.json()["error"]["code"] == "conflict"

    frozen_clock.advance(10)
    again = await admin_client.post(f"/api/v1/keys/{key_id}/revoke")
    assert again.status_code == 200
    assert again.json()["status"] == "revoked"
    assert again.json()["revoked_at"] == "2026-01-15T12:00:10.000Z"
    assert again.json()["updated_at"] == "2026-01-15T12:00:10.000Z"
    assert again.json()["aborted_requests"] == 0

    events = await _audit_events(db_session)
    assert [event.action for event in events] == [
        "key.created",
        "key.disabled",
        "key.enabled",
        "key.revoked",
    ]
    assert all(event.actor is AuditActor.ADMIN for event in events)
    assert all(event.target_type == "key" for event in events)
    assert all(event.target_id == uuid.UUID(key_id) for event in events)
    for event in events:
        serialized = json.dumps(event.details)
        assert secret not in serialized
        assert row.key_hash not in serialized


async def test_update_audit_event_records_changed_field_names_only(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    provider = await _create_provider(db_session)
    created = await _create_key(admin_client, provider.id, name="agent-audit")

    response = await admin_client.patch(
        f"/api/v1/keys/{created['key']['id']}",
        json={"allowed_models": ["gpt-*"], "rpm_limit": 10},
    )
    assert response.status_code == 200
    assert set(response.json()) >= {"id", "name", "aborted_requests"}

    events = await _audit_events(db_session)
    assert [event.action for event in events] == ["key.created", "key.updated"]
    assert events[1].details == {"fields": ["allowed_models", "rpm_limit"]}
    assert created["secret"] not in json.dumps(events[1].details)


async def test_aborted_requests_reported_on_disable_and_revoke(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
    db_session: AsyncSession,
) -> None:
    provider = await _create_provider(db_session)
    created = await _create_key(admin_client, provider.id, name="agent-inflight")
    other = await _create_key(admin_client, provider.id, name="other-agent")
    key_id = uuid.UUID(created["key"]["id"])
    other_id = uuid.UUID(other["key"]["id"])
    registry = app.state.registry

    def register(request_id: uuid.UUID, target_key_id: uuid.UUID) -> ActiveRequest:
        entry = ActiveRequest(
            request_id=request_id,
            key_id=target_key_id,
            provider_id=provider.id,
            started_at=clock.utcnow(),
            model="gpt-test",
            stream=True,
        )
        registry.register(entry)
        return entry

    in_flight = register(uuid.uuid4(), key_id)
    other_in_flight = register(uuid.uuid4(), other_id)

    limits_change = await admin_client.patch(
        f"/api/v1/keys/{key_id}", json={"rpm_limit": 10, "allowed_models": ["gpt-*"]}
    )
    assert limits_change.status_code == 200
    assert limits_change.json()["aborted_requests"] == 0
    assert not in_flight.aborted
    assert not other_in_flight.aborted

    disabled = await admin_client.patch(f"/api/v1/keys/{key_id}", json={"status": "disabled"})
    assert disabled.status_code == 200
    assert disabled.json()["aborted_requests"] == 1
    assert in_flight.aborted
    assert in_flight.abort_reason is ErrorCode.KEY_DISABLED
    assert not other_in_flight.aborted

    registry.unregister(in_flight.request_id)
    enabled = await admin_client.patch(f"/api/v1/keys/{key_id}", json={"status": "active"})
    assert enabled.status_code == 200
    assert enabled.json()["aborted_requests"] == 0

    second_in_flight = register(uuid.uuid4(), key_id)
    revoked = await admin_client.post(f"/api/v1/keys/{key_id}/revoke")
    assert revoked.status_code == 200
    assert revoked.json()["aborted_requests"] == 1
    assert second_in_flight.aborted
    assert second_in_flight.abort_reason is ErrorCode.KEY_REVOKED
    assert not other_in_flight.aborted

    repeat_revoke = await admin_client.post(f"/api/v1/keys/{key_id}/revoke")
    assert repeat_revoke.status_code == 200
    assert repeat_revoke.json()["aborted_requests"] == 0


async def test_disable_effect_aborts_only_matching_request(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
    db_session: AsyncSession,
) -> None:
    provider = await _create_provider(db_session)
    created = await _create_key(admin_client, provider.id, name="agent-commit-order")
    key_id = uuid.UUID(created["key"]["id"])
    checks: list[str] = []

    class RecordingRequest(ActiveRequest):
        def abort(self, reason: ErrorCode) -> None:
            checks.append("aborted")
            super().abort(reason)

    entry = RecordingRequest(
        request_id=uuid.uuid4(),
        key_id=key_id,
        provider_id=provider.id,
        started_at=clock.utcnow(),
        model="gpt-test",
        stream=False,
    )
    app.state.registry.register(entry)

    response = await admin_client.patch(f"/api/v1/keys/{key_id}", json={"status": "disabled"})
    assert response.status_code == 200
    assert checks == ["aborted"]

    fresh = await _key_row(db_session, str(key_id))
    assert fresh.status is not None
    assert fresh.status.value == "disabled"


async def test_requests_require_admin_session_and_origin(
    app: FastAPI,
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    provider = await _create_provider(db_session)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as anonymous:
        anonymous_response = await anonymous.get("/api/v1/keys")
    assert anonymous_response.status_code == 401
    assert anonymous_response.json()["error"]["code"] == "unauthorized"

    bad_origin = await admin_client.post(
        "/api/v1/keys",
        json=_key_payload(provider.id, name="agent-origin"),
        headers={"Origin": "http://evil.example"},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["error"]["code"] == "forbidden_origin"

    text_plain = await admin_client.post(
        "/api/v1/keys",
        content=json.dumps(_key_payload(provider.id, name="agent-origin")).encode(),
        headers={"Content-Type": "text/plain"},
    )
    assert text_plain.status_code == 415
    assert text_plain.json()["error"]["code"] == "unsupported_media_type"
    assert await db_session.scalar(select(LocalKey)) is None


async def test_key_expiry_is_returned_in_utc_and_create_requires_future(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await _create_provider(db_session)
    expires = (frozen_clock.now + timedelta(hours=2)).isoformat()
    created = await _create_key(admin_client, provider.id, name="agent-expiry", expires_at=expires)
    assert created["key"]["expires_at"] == "2026-01-15T14:00:00.000Z"


async def test_key_for_a_provider_deleted_meanwhile_returns_404(
    admin_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_lookup = keys_service.get_provider_name
    answers = ["deleted-meanwhile"]

    async def found_at_first(session: AsyncSession, provider_id: uuid.UUID) -> str | None:
        return answers.pop() if answers else await real_lookup(session, provider_id)

    monkeypatch.setattr(keys_service, "get_provider_name", found_at_first)
    response = await admin_client.post("/api/v1/keys", json=_key_payload(uuid.uuid4()))
    assert response.status_code == 404
    assert response.json()["error"]["message"] == "Provider not found."


async def test_racing_duplicate_key_name_returns_409(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = await _create_provider(db_session)
    await _create_key(admin_client, provider.id, name="agent-a")

    async def name_looks_free(*args: object, **kwargs: object) -> bool:
        return False

    monkeypatch.setattr(key_queries, "key_name_in_use", name_looks_free)
    response = await admin_client.post("/api/v1/keys", json=_key_payload(provider.id, name="agent-a"))
    assert response.status_code == 409
    assert response.json()["error"]["message"] == "A key with this name already exists."


async def test_deleting_a_provider_that_got_a_key_meanwhile_returns_409(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = await _create_provider(db_session)
    await _create_key(admin_client, provider.id)

    async def no_keys_yet(*args: object) -> int:
        return 0

    monkeypatch.setattr(provider_queries, "count_provider_keys", no_keys_yet)
    response = await admin_client.delete(f"/api/v1/providers/{provider.id}")
    assert response.status_code == 409
    assert response.json()["error"]["message"] == "Provider has local keys and cannot be deleted."
