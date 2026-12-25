"""Integration tests for the usage and activity read API (T-206, API §3.7)."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from droutey import __version__, clock
from droutey.db.models import KeyStatus, LocalKey, Provider, UsageCounter, UsagePeriod
from droutey.proxy.registry import ActiveRequest
from tests.conftest import FrozenClock, make_settings
from tests.factories import make_key, make_provider, make_request_log

KNOWN_OUTCOMES = (
    "success",
    "upstream_error",
    "rejected",
    "upstream_unreachable",
    "upstream_timeout",
    "stream_interrupted",
    "client_disconnected",
    "aborted",
    "deadline_exceeded",
    "internal_error",
)


def _outcome_counts(**counts: int) -> dict[str, int]:
    result = {name: 0 for name in KNOWN_OUTCOMES}
    result.update(counts)
    return result


def _add_counter(
    session: AsyncSession,
    key: LocalKey,
    period: UsagePeriod,
    period_start: date,
    *,
    requests: int,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    estimated_cost: str = "0",
) -> None:
    session.add(
        UsageCounter(
            local_key_id=key.id,
            period=period,
            period_start=period_start,
            requests=requests,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
            estimated_cost=Decimal(estimated_cost),
        )
    )


async def _seed_summary(session: AsyncSession, frozen_clock: FrozenClock) -> dict[str, Any]:
    provider_anthropic = await make_provider(
        session,
        name="anthropic-main",
        daily_cost_limit=Decimal("5.000000"),
        monthly_cost_limit=None,
    )
    provider_openai = await make_provider(
        session,
        name="openai-main",
        daily_cost_limit=None,
        monthly_cost_limit=Decimal("30.000000"),
    )
    key_alpha, _ = await make_key(
        session,
        provider_anthropic,
        name="alpha",
        daily_cost_limit=Decimal("1.500000"),
        monthly_cost_limit=Decimal("20.000000"),
    )
    key_beta, _ = await make_key(
        session,
        provider_anthropic,
        name="beta",
        status=KeyStatus.DISABLED,
    )
    key_gamma, _ = await make_key(
        session,
        provider_openai,
        name="gamma",
        monthly_cost_limit=Decimal("10.000000"),
    )
    key_zero, _ = await make_key(session, provider_openai, name="zero")
    key_revoked, _ = await make_key(
        session,
        provider_anthropic,
        name="retired",
        status=KeyStatus.REVOKED,
        revoked_at=clock.utcnow(),
    )

    today = date(2026, 1, 15)
    month_start = date(2026, 1, 1)

    _add_counter(
        session,
        key_alpha,
        UsagePeriod.DAY,
        today,
        requests=2,
        input_tokens=100,
        output_tokens=50,
        cache_read_tokens=10,
        cache_write_tokens=5,
        estimated_cost="0.123456",
    )
    _add_counter(
        session,
        key_beta,
        UsagePeriod.DAY,
        today,
        requests=1,
        input_tokens=20,
        output_tokens=10,
        estimated_cost="0.010000",
    )
    _add_counter(
        session,
        key_gamma,
        UsagePeriod.DAY,
        today,
        requests=3,
        input_tokens=300,
        output_tokens=100,
        estimated_cost="0.200000",
    )
    _add_counter(
        session,
        key_revoked,
        UsagePeriod.DAY,
        today,
        requests=4,
        input_tokens=400,
        estimated_cost="0.400000",
    )
    _add_counter(
        session,
        key_alpha,
        UsagePeriod.DAY,
        date(2026, 1, 14),
        requests=99,
        input_tokens=999,
        estimated_cost="9.000000",
    )

    _add_counter(
        session,
        key_alpha,
        UsagePeriod.MONTH,
        month_start,
        requests=10,
        input_tokens=1000,
        output_tokens=500,
        estimated_cost="1.234567",
    )
    _add_counter(
        session,
        key_gamma,
        UsagePeriod.MONTH,
        month_start,
        requests=20,
        input_tokens=2000,
        output_tokens=1000,
        estimated_cost="2.000000",
    )
    _add_counter(
        session,
        key_alpha,
        UsagePeriod.MONTH,
        date(2025, 12, 1),
        requests=999,
        input_tokens=99999,
        estimated_cost="99.000000",
    )

    logs = [
        (datetime(2026, 1, 15, 1, 0, tzinfo=UTC), "success"),
        (datetime(2026, 1, 15, 11, 0, tzinfo=UTC), "success"),
        (datetime(2026, 1, 15, 11, 30, tzinfo=UTC), "rejected"),
        (datetime(2026, 1, 14, 23, 59, 59, tzinfo=UTC), "success"),
        (datetime(2026, 1, 14, 23, 0, tzinfo=UTC), "rejected"),
        (datetime(2025, 12, 31, 23, 59, 59, tzinfo=UTC), "success"),
    ]
    for started_at, outcome in logs:
        await make_request_log(session, started_at=started_at, outcome=outcome)
    await session.commit()

    return {
        "providers": (provider_anthropic, provider_openai),
        "keys": (key_alpha, key_beta, key_gamma, key_zero, key_revoked),
    }


async def test_usage_summary_day_with_fixed_clock(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    seeded = await _seed_summary(db_session, frozen_clock)
    provider_anthropic, provider_openai = seeded["providers"]
    key_alpha, key_beta, key_gamma, key_zero, key_revoked = seeded["keys"]

    response = await admin_client.get("/api/v1/usage/summary", params={"period": "day"})
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "period": "day",
        "period_start": "2026-01-15",
        "totals": {
            "requests": 10,
            "input_tokens": 820,
            "output_tokens": 160,
            "cache_read_tokens": 10,
            "cache_write_tokens": 5,
            "estimated_cost": "0.733456",
        },
        "by_key": [
            {
                "key_id": str(key_alpha.id),
                "key_name": "alpha",
                "provider_id": str(provider_anthropic.id),
                "status": "active",
                "requests": 2,
                "input_tokens": 100,
                "output_tokens": 50,
                "cache_read_tokens": 10,
                "cache_write_tokens": 5,
                "estimated_cost": "0.123456",
                "daily_cost_limit": "1.500000",
                "monthly_cost_limit": "20.000000",
            },
            {
                "key_id": str(key_beta.id),
                "key_name": "beta",
                "provider_id": str(provider_anthropic.id),
                "status": "disabled",
                "requests": 1,
                "input_tokens": 20,
                "output_tokens": 10,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "estimated_cost": "0.010000",
                "daily_cost_limit": None,
                "monthly_cost_limit": None,
            },
            {
                "key_id": str(key_gamma.id),
                "key_name": "gamma",
                "provider_id": str(provider_openai.id),
                "status": "active",
                "requests": 3,
                "input_tokens": 300,
                "output_tokens": 100,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "estimated_cost": "0.200000",
                "daily_cost_limit": None,
                "monthly_cost_limit": "10.000000",
            },
            {
                "key_id": str(key_zero.id),
                "key_name": "zero",
                "provider_id": str(provider_openai.id),
                "status": "active",
                "requests": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "estimated_cost": "0.000000",
                "daily_cost_limit": None,
                "monthly_cost_limit": None,
            },
        ],
        "by_provider": [
            {
                "provider_id": str(provider_anthropic.id),
                "provider_name": "anthropic-main",
                "requests": 7,
                "input_tokens": 520,
                "output_tokens": 60,
                "cache_read_tokens": 10,
                "cache_write_tokens": 5,
                "estimated_cost": "0.533456",
                "daily_cost_limit": "5.000000",
                "monthly_cost_limit": None,
            },
            {
                "provider_id": str(provider_openai.id),
                "provider_name": "openai-main",
                "requests": 3,
                "input_tokens": 300,
                "output_tokens": 100,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "estimated_cost": "0.200000",
                "daily_cost_limit": None,
                "monthly_cost_limit": "30.000000",
            },
        ],
        "outcomes": _outcome_counts(success=2, rejected=1),
    }
    listed_key_ids = {item["key_id"] for item in body["by_key"]}
    assert str(key_revoked.id) not in listed_key_ids
    assert len(body["by_key"]) == 4


async def test_usage_summary_month_with_fixed_clock(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    await _seed_summary(db_session, frozen_clock)

    response = await admin_client.get("/api/v1/usage/summary", params={"period": "month"})
    assert response.status_code == 200
    body = response.json()
    assert body["period"] == "month"
    assert body["period_start"] == "2026-01-01"
    assert body["totals"] == {
        "requests": 30,
        "input_tokens": 3000,
        "output_tokens": 1500,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "estimated_cost": "3.234567",
    }
    by_key = {item["key_name"]: item for item in body["by_key"]}
    assert set(by_key) == {"alpha", "beta", "gamma", "zero"}
    assert by_key["alpha"]["requests"] == 10
    assert by_key["alpha"]["estimated_cost"] == "1.234567"
    assert by_key["beta"]["requests"] == 0
    assert by_key["gamma"]["requests"] == 20
    assert by_key["gamma"]["estimated_cost"] == "2.000000"
    assert by_key["zero"]["requests"] == 0
    by_provider = {item["provider_name"]: item for item in body["by_provider"]}
    assert by_provider["anthropic-main"]["requests"] == 10
    assert by_provider["anthropic-main"]["estimated_cost"] == "1.234567"
    assert by_provider["openai-main"]["requests"] == 20
    assert by_provider["openai-main"]["estimated_cost"] == "2.000000"
    assert body["outcomes"] == _outcome_counts(success=3, rejected=2)


async def test_usage_summary_empty_database(
    admin_client: httpx.AsyncClient,
    frozen_clock: FrozenClock,
) -> None:
    day = await admin_client.get("/api/v1/usage/summary", params={"period": "day"})
    assert day.status_code == 200
    assert day.json() == {
        "period": "day",
        "period_start": "2026-01-15",
        "totals": {
            "requests": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "estimated_cost": "0.000000",
        },
        "by_key": [],
        "by_provider": [],
        "outcomes": _outcome_counts(),
    }
    bad_period = await admin_client.get("/api/v1/usage/summary", params={"period": "week"})
    assert bad_period.status_code == 422
    assert bad_period.json()["error"]["code"] == "validation_error"


async def _seed_requests(session: AsyncSession) -> dict[str, Any]:
    provider_one = await make_provider(
        session,
        name="provider-one",
        daily_cost_limit=Decimal("5.000000"),
    )
    provider_two = await make_provider(session, name="provider-two")
    key_one, _ = await make_key(session, provider_one, name="key-one")
    key_two, _ = await make_key(session, provider_two, name="key-two")

    base = datetime(2026, 1, 15, 10, 0, tzinfo=UTC)
    ids = [uuid.UUID(int=100 + index) for index in range(7)]
    rows: list[tuple[uuid.UUID, datetime, LocalKey | None, Provider | None, str]] = [
        (ids[0], base, key_one, provider_one, "success"),
        (ids[1], base + timedelta(seconds=10), key_two, provider_two, "rejected"),
        (ids[2], base + timedelta(seconds=20), key_one, provider_one, "success"),
        (ids[3], base + timedelta(seconds=20), key_two, provider_two, "success"),
        (ids[4], base + timedelta(seconds=30), key_one, provider_one, "rejected"),
        (ids[5], base + timedelta(seconds=40), None, None, "rejected"),
        (ids[6], base + timedelta(seconds=50), key_two, provider_two, "upstream_error"),
    ]
    for index, (log_id, started_at, key, provider, outcome) in enumerate(rows):
        await make_request_log(
            session,
            id=log_id,
            started_at=started_at,
            local_key_id=key.id if key is not None else None,
            provider_id=provider.id if provider is not None else None,
            client_ip="203.0.113.7" if index == 0 else None,
            endpoint="openai.chat_completions" if index == 0 else None,
            model="gpt-4o" if index == 0 else None,
            stream=index % 2 == 1,
            outcome=outcome,
            error_code="rate_limited" if outcome == "rejected" else None,
            http_status=200 if outcome in {"success", "upstream_error"} else 429,
            upstream_status=200 if outcome in {"success", "upstream_error"} else None,
            duration_ms=450 if index == 0 else None,
            ttfb_ms=120 if index == 0 else None,
            input_tokens=10 if index == 0 else None,
            output_tokens=20 if index == 0 else None,
            cache_read_tokens=3 if index == 0 else None,
            cache_write_tokens=4 if index == 0 else None,
            usage_complete=index == 0,
            estimated_cost=Decimal("0.042000") if index == 0 else None,
        )
    await session.commit()
    return {
        "providers": (provider_one, provider_two),
        "keys": (key_one, key_two),
        "ids": ids,
    }


async def test_requests_pagination_newest_first_with_stable_cursor(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    seeded = await _seed_requests(db_session)
    provider_one = seeded["providers"][0]
    key_one = seeded["keys"][0]
    ids = seeded["ids"]

    expected = [
        str(ids[6]),
        str(ids[5]),
        str(ids[4]),
        str(ids[3]),
        str(ids[2]),
        str(ids[1]),
        str(ids[0]),
    ]
    seen: list[str] = []
    pages: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 3}
        if cursor is not None:
            params["cursor"] = cursor
        response = await admin_client.get("/api/v1/requests", params=params)
        assert response.status_code == 200
        body = response.json()
        pages.append(body)
        seen.extend(item["id"] for item in body["items"])
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert seen == expected
    assert [len(page["items"]) for page in pages] == [3, 3, 1]
    assert pages[-1]["next_cursor"] is None

    oldest = pages[-1]["items"][0]
    assert oldest == {
        "id": str(ids[0]),
        "started_at": "2026-01-15T10:00:00.000Z",
        "key_id": str(key_one.id),
        "key_name": "key-one",
        "provider_id": str(provider_one.id),
        "provider_name": "provider-one",
        "client_ip": "203.0.113.7",
        "endpoint": "openai.chat_completions",
        "model": "gpt-4o",
        "stream": False,
        "outcome": "success",
        "error_code": None,
        "http_status": 200,
        "upstream_status": 200,
        "duration_ms": 450,
        "ttfb_ms": 120,
        "input_tokens": 10,
        "output_tokens": 20,
        "cache_read_tokens": 3,
        "cache_write_tokens": 4,
        "usage_complete": True,
        "estimated_cost": "0.042000",
    }
    unresolved = next(item for page in pages for item in page["items"] if item["id"] == str(ids[5]))
    assert unresolved["key_id"] is None
    assert unresolved["key_name"] is None
    assert unresolved["provider_id"] is None
    assert unresolved["provider_name"] is None
    assert unresolved["estimated_cost"] is None

    first_page = await admin_client.get("/api/v1/requests", params={"limit": 2})
    assert first_page.status_code == 200
    assert [item["id"] for item in first_page.json()["items"]] == [str(ids[6]), str(ids[5])]
    newer_id = uuid.UUID(int=999)
    await make_request_log(
        db_session,
        id=newer_id,
        started_at=datetime(2026, 1, 15, 12, 0, tzinfo=UTC),
    )
    await db_session.commit()
    second_page = await admin_client.get(
        "/api/v1/requests",
        params={"limit": 2, "cursor": first_page.json()["next_cursor"]},
    )
    assert second_page.status_code == 200
    assert [item["id"] for item in second_page.json()["items"]] == [str(ids[4]), str(ids[3])]


async def test_requests_filters(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    seeded = await _seed_requests(db_session)
    provider_one, provider_two = seeded["providers"]
    key_one, key_two = seeded["keys"]
    ids = seeded["ids"]

    by_key = await admin_client.get("/api/v1/requests", params={"key_id": str(key_one.id), "limit": 10})
    assert by_key.status_code == 200
    assert [item["id"] for item in by_key.json()["items"]] == [
        str(ids[4]),
        str(ids[2]),
        str(ids[0]),
    ]

    by_provider = await admin_client.get(
        "/api/v1/requests", params={"provider_id": str(provider_two.id), "limit": 10}
    )
    assert by_provider.status_code == 200
    assert [item["id"] for item in by_provider.json()["items"]] == [
        str(ids[6]),
        str(ids[3]),
        str(ids[1]),
    ]

    by_outcome = await admin_client.get("/api/v1/requests", params={"outcome": "success", "limit": 10})
    assert by_outcome.status_code == 200
    assert [item["id"] for item in by_outcome.json()["items"]] == [
        str(ids[3]),
        str(ids[2]),
        str(ids[0]),
    ]

    combined = await admin_client.get(
        "/api/v1/requests",
        params={"key_id": str(key_one.id), "outcome": "success", "limit": 10},
    )
    assert combined.status_code == 200
    assert [item["id"] for item in combined.json()["items"]] == [str(ids[2]), str(ids[0])]

    provider_and_outcome = await admin_client.get(
        "/api/v1/requests",
        params={"provider_id": str(provider_one.id), "outcome": "rejected", "limit": 10},
    )
    assert provider_and_outcome.status_code == 200
    assert [item["id"] for item in provider_and_outcome.json()["items"]] == [str(ids[4])]

    unknown = await admin_client.get("/api/v1/requests", params={"key_id": str(uuid.uuid4()), "limit": 10})
    assert unknown.status_code == 200
    assert unknown.json() == {"items": [], "next_cursor": None}

    key_two_filtered = await admin_client.get(
        "/api/v1/requests", params={"key_id": str(key_two.id), "outcome": "rejected"}
    )
    assert key_two_filtered.status_code == 200
    assert [item["id"] for item in key_two_filtered.json()["items"]] == [str(ids[1])]
    assert provider_one.id != provider_two.id


async def test_requests_validation_and_auth(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
) -> None:
    bad_cursor = await admin_client.get("/api/v1/requests", params={"cursor": "not-a-cursor"})
    assert bad_cursor.status_code == 422
    assert bad_cursor.json()["error"]["code"] == "validation_error"

    for params in (
        {"limit": 0},
        {"limit": 201},
        {"key_id": "not-a-uuid"},
        {"provider_id": "not-a-uuid"},
        {"outcome": "bogus"},
    ):
        response = await admin_client.get("/api/v1/requests", params=params)
        assert response.status_code == 422, params
        assert response.json()["error"]["code"] == "validation_error"

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as anonymous:
        for path in (
            "/api/v1/usage/summary?period=day",
            "/api/v1/requests",
            "/api/v1/active-requests",
            "/api/v1/meta",
        ):
            response = await anonymous.get(path)
            assert response.status_code == 401, path
            assert response.json()["error"]["code"] == "unauthorized"


async def test_active_requests_snapshot_with_key_names(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    empty = await admin_client.get("/api/v1/active-requests")
    assert empty.status_code == 200
    assert empty.json() == []

    provider = await make_provider(db_session, name="provider-active")
    key, _ = await make_key(db_session, provider, name="agent-stream")
    await db_session.commit()

    registry = app.state.registry
    first_id = uuid.UUID(int=301)
    second_id = uuid.UUID(int=302)
    started_at = clock.utcnow()
    registry.register(
        ActiveRequest(
            request_id=first_id,
            key_id=key.id,
            provider_id=provider.id,
            started_at=started_at,
            model="claude-sonnet-4",
            stream=True,
        )
    )
    registry.register(
        ActiveRequest(
            request_id=second_id,
            key_id=key.id,
            provider_id=provider.id,
            started_at=started_at,
            model=None,
            stream=False,
        )
    )
    frozen_clock.advance(1.5)

    response = await admin_client.get("/api/v1/active-requests")
    assert response.status_code == 200
    assert response.json() == [
        {
            "request_id": str(first_id),
            "key_id": str(key.id),
            "key_name": "agent-stream",
            "provider_id": str(provider.id),
            "model": "claude-sonnet-4",
            "stream": True,
            "started_at": "2026-01-15T12:00:00.000Z",
            "age_ms": 1500,
        },
        {
            "request_id": str(second_id),
            "key_id": str(key.id),
            "key_name": "agent-stream",
            "provider_id": str(provider.id),
            "model": None,
            "stream": False,
            "started_at": "2026-01-15T12:00:00.000Z",
            "age_ms": 1500,
        },
    ]

    registry.unregister(first_id)
    remaining = await admin_client.get("/api/v1/active-requests")
    assert remaining.status_code == 200
    assert [item["request_id"] for item in remaining.json()] == [str(second_id)]


async def test_meta_reports_version_settings_and_dropped_counter(
    admin_client: httpx.AsyncClient,
    app: FastAPI,
) -> None:
    default = await admin_client.get("/api/v1/meta")
    assert default.status_code == 200
    assert default.json() == {
        "version": __version__,
        "public_base_url": None,
        "proxy_enabled": True,
        "dropped_usage_records": 0,
        "log_retention_days": 30,
        "revoked_key_retention_days": 30,
    }

    app.state.settings = make_settings(
        public_base_url="https://proxy.example/",
        log_retention_days=7,
        revoked_key_retention_days=0,
    )
    app.state.usage_recorder = SimpleNamespace(dropped=4)
    suspended = await admin_client.patch("/api/v1/settings", json={"proxy_enabled": False})
    assert suspended.status_code == 200

    updated = await admin_client.get("/api/v1/meta")
    assert updated.status_code == 200
    assert updated.json() == {
        "version": __version__,
        "public_base_url": "https://proxy.example",
        "proxy_enabled": False,
        "dropped_usage_records": 4,
        "log_retention_days": 7,
        "revoked_key_retention_days": 0,
    }
