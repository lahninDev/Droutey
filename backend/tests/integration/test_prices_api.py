"""Integration tests for model prices CRUD and resolution (T-205, API §3.6)."""

import uuid
from decimal import Decimal
from uuid import UUID

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from droutey.db.models import ModelPrice, Provider
from droutey.db.queries import prices as price_queries
from droutey.services import prices as prices_service
from tests.conftest import FrozenClock
from tests.factories import make_provider


async def _provider(db_session: AsyncSession, **overrides: object) -> Provider:
    provider = await make_provider(db_session, **overrides)
    await db_session.commit()
    return provider


async def _create_price(
    admin_client: httpx.AsyncClient, provider: Provider, **overrides: object
) -> dict[str, object]:
    payload: dict[str, object] = {
        "model_pattern": "claude-sonnet-4-*",
        "input_per_mtok": "3",
        "output_per_mtok": "15",
    }
    payload.update(overrides)
    response = await admin_client.post(f"/api/v1/providers/{provider.id}/prices", json=payload)
    assert response.status_code == 201
    return response.json()


async def test_create_and_list_prices(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await _provider(db_session)
    other_provider = await _provider(db_session)

    response = await admin_client.post(
        f"/api/v1/providers/{provider.id}/prices",
        json={
            "model_pattern": "z-exact-model",
            "input_per_mtok": "3",
            "output_per_mtok": "15.000000",
            "cache_read_per_mtok": "0.3",
            "cache_write_per_mtok": "3.75",
        },
    )
    assert response.status_code == 201
    created = response.json()
    assert created == {
        "id": created["id"],
        "provider_id": str(provider.id),
        "model_pattern": "z-exact-model",
        "input_per_mtok": "3.000000",
        "output_per_mtok": "15.000000",
        "cache_read_per_mtok": "0.300000",
        "cache_write_per_mtok": "3.750000",
        "created_at": "2026-01-15T12:00:00.000Z",
        "updated_at": "2026-01-15T12:00:00.000Z",
    }
    UUID(created["id"])
    for field in (
        "input_per_mtok",
        "output_per_mtok",
        "cache_read_per_mtok",
        "cache_write_per_mtok",
    ):
        assert isinstance(created[field], str)

    second = await admin_client.post(
        f"/api/v1/providers/{provider.id}/prices",
        json={"model_pattern": "a-*", "input_per_mtok": "1", "output_per_mtok": "2"},
    )
    assert second.status_code == 201
    assert second.json()["cache_read_per_mtok"] is None
    assert second.json()["cache_write_per_mtok"] is None

    other = await admin_client.post(
        f"/api/v1/providers/{other_provider.id}/prices",
        json={"model_pattern": "z-exact-model", "input_per_mtok": "1", "output_per_mtok": "2"},
    )
    assert other.status_code == 201

    listed = await admin_client.get(f"/api/v1/providers/{provider.id}/prices")
    assert listed.status_code == 200
    items = listed.json()
    assert [item["model_pattern"] for item in items] == ["a-*", "z-exact-model"]
    assert items[0] == second.json()
    assert items[1] == created


async def test_duplicate_pattern_returns_409(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    provider = await _provider(db_session)
    payload = {"model_pattern": "claude-*", "input_per_mtok": "1", "output_per_mtok": "2"}
    first = await admin_client.post(f"/api/v1/providers/{provider.id}/prices", json=payload)
    assert first.status_code == 201

    duplicate = await admin_client.post(f"/api/v1/providers/{provider.id}/prices", json=payload)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "conflict"

    listed = await admin_client.get(f"/api/v1/providers/{provider.id}/prices")
    assert len(listed.json()) == 1


async def test_resolve_price_exact_glob_and_no_match(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    provider = await _provider(db_session)
    exact = await _create_price(
        admin_client, provider, model_pattern="claude-sonnet-4-20250514", input_per_mtok="9"
    )
    glob = await _create_price(admin_client, provider, model_pattern="claude-sonnet-4-*", input_per_mtok="3")
    await _create_price(admin_client, provider, model_pattern="claude-*", input_per_mtok="1")

    exact_response = await admin_client.get(
        f"/api/v1/providers/{provider.id}/prices/resolve",
        params={"model": "claude-sonnet-4-20250514"},
    )
    assert exact_response.status_code == 200
    assert exact_response.json() == {"model": "claude-sonnet-4-20250514", "price": exact}

    glob_response = await admin_client.get(
        f"/api/v1/providers/{provider.id}/prices/resolve",
        params={"model": "claude-sonnet-4-20260101"},
    )
    assert glob_response.status_code == 200
    assert glob_response.json() == {"model": "claude-sonnet-4-20260101", "price": glob}

    missing_response = await admin_client.get(
        f"/api/v1/providers/{provider.id}/prices/resolve",
        params={"model": "gpt-4o"},
    )
    assert missing_response.status_code == 200
    assert missing_response.json() == {"model": "gpt-4o", "price": None}

    no_model = await admin_client.get(f"/api/v1/providers/{provider.id}/prices/resolve")
    assert no_model.status_code == 422
    assert no_model.json()["error"]["code"] == "validation_error"


async def test_update_price_partial_and_clear_nullable_fields(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await _provider(db_session)
    created = await _create_price(
        admin_client,
        provider,
        model_pattern="old-pattern",
        input_per_mtok="3",
        output_per_mtok="15",
        cache_read_per_mtok="0.3",
        cache_write_per_mtok="3.75",
    )
    price_id = created["id"]

    frozen_clock.advance(60)
    patched = await admin_client.patch(
        f"/api/v1/prices/{price_id}",
        json={
            "model_pattern": "new-pattern",
            "input_per_mtok": "4.5",
            "cache_read_per_mtok": None,
        },
    )
    assert patched.status_code == 200
    body = patched.json()
    assert body == {
        "id": price_id,
        "provider_id": str(provider.id),
        "model_pattern": "new-pattern",
        "input_per_mtok": "4.500000",
        "output_per_mtok": "15.000000",
        "cache_read_per_mtok": None,
        "cache_write_per_mtok": "3.750000",
        "created_at": "2026-01-15T12:00:00.000Z",
        "updated_at": "2026-01-15T12:01:00.000Z",
    }

    row = await db_session.get(ModelPrice, UUID(price_id))
    assert row is not None
    assert row.model_pattern == "new-pattern"
    assert row.input_per_mtok == Decimal("4.500000")
    assert row.cache_read_per_mtok is None
    assert row.cache_write_per_mtok == Decimal("3.750000")

    empty_patch = await admin_client.patch(f"/api/v1/prices/{price_id}", json={})
    assert empty_patch.status_code == 200
    assert empty_patch.json() == body


async def test_update_to_duplicate_pattern_returns_409(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    provider = await _provider(db_session)
    first = await _create_price(admin_client, provider, model_pattern="first")
    second = await _create_price(admin_client, provider, model_pattern="second")

    conflict = await admin_client.patch(f"/api/v1/prices/{second['id']}", json={"model_pattern": "first"})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "conflict"

    same = await admin_client.patch(f"/api/v1/prices/{second['id']}", json={"model_pattern": "second"})
    assert same.status_code == 200
    assert same.json()["id"] == second["id"]
    assert first["id"] != second["id"]


async def test_delete_price(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    provider = await _provider(db_session)
    created = await _create_price(admin_client, provider)

    deleted = await admin_client.delete(f"/api/v1/prices/{created['id']}")
    assert deleted.status_code == 204
    assert deleted.content == b""

    listed = await admin_client.get(f"/api/v1/providers/{provider.id}/prices")
    assert listed.status_code == 200
    assert listed.json() == []

    missing_delete = await admin_client.delete(f"/api/v1/prices/{created['id']}")
    assert missing_delete.status_code == 404
    assert missing_delete.json()["error"]["code"] == "not_found"

    missing_patch = await admin_client.patch(f"/api/v1/prices/{created['id']}", json={"input_per_mtok": "1"})
    assert missing_patch.status_code == 404
    assert missing_patch.json()["error"]["code"] == "not_found"


async def test_unknown_provider_returns_404(
    admin_client: httpx.AsyncClient,
) -> None:
    unknown = uuid.uuid4()
    listed = await admin_client.get(f"/api/v1/providers/{unknown}/prices")
    assert listed.status_code == 404
    assert listed.json()["error"]["code"] == "not_found"

    created = await admin_client.post(
        f"/api/v1/providers/{unknown}/prices",
        json={"model_pattern": "m", "input_per_mtok": "1", "output_per_mtok": "2"},
    )
    assert created.status_code == 404
    assert created.json()["error"]["code"] == "not_found"

    resolved = await admin_client.get(f"/api/v1/providers/{unknown}/prices/resolve", params={"model": "m"})
    assert resolved.status_code == 404
    assert resolved.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize(
    "payload",
    [
        {"model_pattern": "m", "input_per_mtok": "-1", "output_per_mtok": "2"},
        {"model_pattern": "m", "input_per_mtok": "1.0000001", "output_per_mtok": "2"},
        {"model_pattern": "m", "input_per_mtok": 1, "output_per_mtok": "2"},
        {"model_pattern": "", "input_per_mtok": "1", "output_per_mtok": "2"},
        {"model_pattern": "m", "input_per_mtok": "1", "output_per_mtok": "2", "extra": "x"},
    ],
)
async def test_create_price_validation_errors(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    payload: dict[str, object],
) -> None:
    provider = await _provider(db_session)
    response = await admin_client.post(f"/api/v1/providers/{provider.id}/prices", json=payload)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_patch_rejects_null_for_non_nullable_fields(
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    provider = await _provider(db_session)
    created = await _create_price(admin_client, provider)

    for field in ("model_pattern", "input_per_mtok", "output_per_mtok"):
        response = await admin_client.patch(f"/api/v1/prices/{created['id']}", json={field: None})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_error"

    unchanged = await admin_client.get(f"/api/v1/providers/{provider.id}/prices")
    assert unchanged.json() == [created]


async def test_prices_require_admin_session(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    provider = await _provider(db_session)
    response = await client.get(f"/api/v1/providers/{provider.id}/prices")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


async def _pattern_looks_free(*args: object, **kwargs: object) -> bool:
    """What the check sees when another request saves the same pattern right after it."""
    return False


async def test_racing_duplicate_price_returns_409(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = await _provider(db_session)
    await _create_price(admin_client, provider, model_pattern="claude-*")
    other = await _create_price(admin_client, provider, model_pattern="gpt-*")
    monkeypatch.setattr(price_queries, "price_pattern_in_use", _pattern_looks_free)

    payload = {"model_pattern": "claude-*", "input_per_mtok": "1", "output_per_mtok": "2"}
    created = await admin_client.post(f"/api/v1/providers/{provider.id}/prices", json=payload)
    updated = await admin_client.patch(f"/api/v1/prices/{other['id']}", json={"model_pattern": "claude-*"})

    for response in (created, updated):
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "conflict"


async def test_price_for_a_provider_deleted_meanwhile_returns_404(
    admin_client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_check = prices_service.provider_exists
    answers = [True]

    async def exists_at_first(session: AsyncSession, provider_id: UUID) -> bool:
        return answers.pop() if answers else await real_check(session, provider_id)

    monkeypatch.setattr(prices_service, "provider_exists", exists_at_first)
    payload = {"model_pattern": "claude-*", "input_per_mtok": "1", "output_per_mtok": "2"}
    response = await admin_client.post(f"/api/v1/providers/{uuid.uuid4()}/prices", json=payload)
    assert response.status_code == 404
    assert response.json()["error"]["message"] == "Provider not found."
