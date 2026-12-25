"""Integration tests for GET /api/v1/usage/timeseries (T-602, API §3.7)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import FrozenClock
from tests.factories import make_key, make_provider, make_request_log

# frozen_clock: 2026-01-15 12:00 UTC


def _at(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


async def _get(client: httpx.AsyncClient, **params: str) -> dict[str, Any]:
    response = await client.get("/api/v1/usage/timeseries", params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_24h_buckets_and_boundaries(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    for started in (
        _at(2026, 1, 14, 12, 59, 59),  # before window (previous)
        _at(2026, 1, 14, 13, 0, 0),  # first bucket
        _at(2026, 1, 15, 12, 59, 59),  # last bucket
        _at(2026, 1, 15, 13, 0, 0),  # after window
    ):
        await make_request_log(db_session, started_at=started)
    await db_session.commit()

    body = await _get(admin_client)
    assert body["range"] == "24h"
    assert body["bucket"] == "hour"
    assert body["start"] == "2026-01-14T13:00:00.000Z"
    assert body["end"] == "2026-01-15T13:00:00.000Z"
    points = body["points"]
    assert len(points) == 24
    assert points[0]["start"] == "2026-01-14T13:00:00.000Z"
    assert points[-1]["start"] == "2026-01-15T12:00:00.000Z"
    assert points[0]["requests"] == 1
    assert points[1]["requests"] == 0
    assert points[-1]["requests"] == 1
    assert sum(point["requests"] for point in points) == 2
    assert body["previous"]["requests"] == 1


async def test_7d_and_30d_bucket_counts(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    await make_request_log(db_session, started_at=_at(2026, 1, 9, 0, 0, 0))
    await make_request_log(db_session, started_at=_at(2026, 1, 8, 23, 59, 59))
    await make_request_log(db_session, started_at=_at(2026, 1, 15, 23, 59, 59))
    await db_session.commit()

    week = await _get(admin_client, range="7d")
    assert week["bucket"] == "day"
    assert week["start"] == "2026-01-09T00:00:00.000Z"
    assert week["end"] == "2026-01-16T00:00:00.000Z"
    assert len(week["points"]) == 7
    assert [point["requests"] for point in week["points"]] == [1, 0, 0, 0, 0, 0, 1]
    assert week["previous"]["requests"] == 1

    month = await _get(admin_client, range="30d")
    assert month["start"] == "2025-12-17T00:00:00.000Z"
    assert month["end"] == "2026-01-16T00:00:00.000Z"
    assert len(month["points"]) == 30
    assert sum(point["requests"] for point in month["points"]) == 3
    assert month["points"][-1]["start"] == "2026-01-15T00:00:00.000Z"


async def test_gaps_are_zero_filled_and_partial_bucket_included(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    await make_request_log(db_session, started_at=_at(2026, 1, 15, 12, 0, 0), input_tokens=7)
    await make_request_log(db_session, started_at=_at(2026, 1, 15, 12, 10, 0), input_tokens=3)
    await db_session.commit()

    body = await _get(admin_client)
    last = body["points"][-1]
    assert last["start"] == "2026-01-15T12:00:00.000Z"
    assert last["requests"] == 2
    assert last["input_tokens"] == 10
    for point in body["points"][:-1]:
        assert point == {
            "start": point["start"],
            "requests": 0,
            "success": 0,
            "rejected": 0,
            "failed": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "estimated_cost": "0.000000",
        }


async def test_outcome_split_and_money(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    when = _at(2026, 1, 15, 11, 30, 0)
    for outcome in ("success", "success", "rejected", "upstream_error", "aborted", "stream_interrupted"):
        await make_request_log(
            db_session,
            started_at=when,
            outcome=outcome,
            input_tokens=10,
            output_tokens=5,
            cache_read_tokens=2,
            cache_write_tokens=1,
            estimated_cost=Decimal("0.100000"),
        )
    await db_session.commit()

    point = (await _get(admin_client))["points"][-2]
    assert point["start"] == "2026-01-15T11:00:00.000Z"
    assert (point["requests"], point["success"], point["rejected"], point["failed"]) == (6, 2, 1, 3)
    assert point["input_tokens"] == 60
    assert point["output_tokens"] == 30
    assert point["cache_read_tokens"] == 12
    assert point["cache_write_tokens"] == 6
    assert point["estimated_cost"] == "0.600000"


async def test_null_tokens_and_cost_count_as_zero(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    when = _at(2026, 1, 15, 11, 30, 0)
    await make_request_log(db_session, started_at=when)
    await make_request_log(db_session, started_at=when, input_tokens=4, estimated_cost=Decimal("0.250000"))
    await db_session.commit()

    body = await _get(admin_client)
    point = body["points"][-2]
    assert point["requests"] == 2
    assert point["input_tokens"] == 4
    assert point["output_tokens"] == 0
    assert point["estimated_cost"] == "0.250000"
    assert body["previous"]["estimated_cost"] == "0.000000"


async def test_key_and_provider_filters(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    provider_a = await make_provider(db_session, name="prov-a")
    provider_b = await make_provider(db_session, name="prov-b")
    key_a, _ = await make_key(db_session, provider_a, name="key-a")
    key_b, _ = await make_key(db_session, provider_b, name="key-b")
    when = _at(2026, 1, 15, 11, 30, 0)
    for _ in range(2):
        await make_request_log(db_session, started_at=when, local_key_id=key_a.id, provider_id=provider_a.id)
    await make_request_log(db_session, started_at=when, local_key_id=key_b.id, provider_id=provider_b.id)
    await make_request_log(
        db_session,
        started_at=when - timedelta(days=1),
        local_key_id=key_a.id,
        provider_id=provider_a.id,
    )
    await db_session.commit()

    everything = await _get(admin_client)
    assert sum(p["requests"] for p in everything["points"]) == 3

    by_key = await _get(admin_client, key_id=str(key_a.id))
    assert sum(p["requests"] for p in by_key["points"]) == 2
    assert by_key["previous"]["requests"] == 1

    by_provider = await _get(admin_client, provider_id=str(provider_b.id))
    assert sum(p["requests"] for p in by_provider["points"]) == 1
    assert by_provider["previous"]["requests"] == 0

    both = await _get(admin_client, key_id=str(key_a.id), provider_id=str(provider_b.id))
    assert sum(p["requests"] for p in both["points"]) == 0


async def test_unknown_ids_return_zeros(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    await make_request_log(db_session, started_at=_at(2026, 1, 15, 11, 30, 0))
    await db_session.commit()

    for param in ("key_id", "provider_id"):
        body = await _get(admin_client, **{param: str(uuid.uuid4())})
        assert len(body["points"]) == 24
        assert all(point["requests"] == 0 for point in body["points"])
        assert body["previous"]["requests"] == 0


async def test_previous_complete_flag_follows_retention(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, frozen_clock: FrozenClock
) -> None:
    # A row inside the 30d range's previous window (31-60 days ago), i.e. past the default 30-day retention.
    await make_request_log(db_session, started_at=_at(2025, 12, 1, 12, 0, 0))
    await db_session.commit()
    # Default retention is 30 days.
    assert (await _get(admin_client, range="24h"))["previous_complete"] is True
    assert (await _get(admin_client, range="7d"))["previous_complete"] is True
    # 30d previous window starts 60 days ago.
    body = await _get(admin_client, range="30d")
    assert body["previous_complete"] is False
    # Incomplete previous windows are not queried: totals are zero rather than a misleading partial sum.
    assert body["previous"]["requests"] == 0


async def test_invalid_range_rejected_and_auth_required(
    app: FastAPI, admin_client: httpx.AsyncClient
) -> None:
    response = await admin_client.get("/api/v1/usage/timeseries", params={"range": "1y"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as anonymous:
        response = await anonymous.get("/api/v1/usage/timeseries")
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"
