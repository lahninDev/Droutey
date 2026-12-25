"""Input that no database can store, or that races a delete, gets a clear error and never a 500."""

import base64
import json
import uuid
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from droutey.api.pagination import encode_cursor
from droutey.config import Settings
from droutey.db import session_factory
from droutey.db.models import ModelPrice, Provider, RequestLog, UsageCounter
from droutey.errors import DrouteyError, ErrorCode
from droutey.security.crypto import CredentialCipher
from droutey.services import prices as prices_service
from droutey.services import providers as providers_service
from tests.conftest import TEST_ENCRYPTION_KEY, make_settings
from tests.factories import make_key, make_price, make_provider
from tests.fakes.upstream import FakeUpstream

NUL = chr(0)
SURROGATE = chr(0xD800)  # valid in JSON as an escape, but not encodable as UTF-8


@pytest.mark.parametrize("text", [NUL, f"a{NUL}b", SURROGATE])
async def test_unstorable_text_is_a_validation_error(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, text: str
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    price = await make_price(db_session, provider)
    await db_session.commit()
    provider_url = f"/api/v1/providers/{provider.id}"
    price_body = {"model_pattern": text, "input_per_mtok": "1", "output_per_mtok": "1"}
    requests: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", "/api/v1/auth/login", {"password": text}),
        ("POST", "/api/v1/keys", {"name": "k", "provider_id": str(provider.id), "allowed_models": [text]}),
        ("PATCH", f"/api/v1/keys/{key.id}", {"allowed_models": [text]}),
        ("PATCH", f"/api/v1/keys/{key.id}", {text: 1}),
        ("PUT", f"{provider_url}/credential", {"credential": text}),
        ("POST", f"{provider_url}/prices", price_body),
        ("PATCH", f"/api/v1/prices/{price.id}", {"model_pattern": text}),
    ]
    for method, url, body in requests:
        response = await admin_client.request(
            method, url, content=json.dumps(body), headers={"content-type": "application/json"}
        )
        assert response.status_code == 422, (method, url, response.text)
        assert response.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize("value", ["0001-01-01T00:00:00+23:59", "9999-12-31T23:59:59-23:59"])
async def test_dates_outside_the_utc_range_are_validation_errors(
    admin_client: httpx.AsyncClient, db_session: AsyncSession, value: str
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    await db_session.commit()
    patched = await admin_client.patch(f"/api/v1/keys/{key.id}", json={"expires_at": value})
    assert patched.status_code == 422
    created = await admin_client.post(
        "/api/v1/keys", json={"name": "k", "provider_id": str(provider.id), "expires_at": value}
    )
    assert created.status_code == 422

    cursor = base64.urlsafe_b64encode(f"{value}|{uuid.uuid4()}".encode()).decode()
    assert (await admin_client.get("/api/v1/requests", params={"cursor": cursor})).status_code == 422
    assert encode_cursor(key.created_at, key.id)  # valid cursors still work


@pytest.mark.parametrize("model", [f"gpt{NUL}x", NUL * 200, f"gpt{SURROGATE}x"])
async def test_request_with_unstorable_model_is_logged_and_counted(
    app: FastAPI, admin_client: httpx.AsyncClient, db_session: AsyncSession, model: str
) -> None:
    upstream = FakeUpstream(json_body={"usage": {"prompt_tokens": 1_000_000, "completion_tokens": 0}})
    app.state.http_client = httpx.AsyncClient(transport=upstream.transport())
    provider = await make_provider(
        db_session, credential_ciphertext=CredentialCipher(TEST_ENCRYPTION_KEY).encrypt("sk-upstream-test")
    )
    await make_price(db_session, provider, model_pattern="*")
    _, secret = await make_key(db_session, provider, daily_cost_limit=Decimal("0.5"))
    await db_session.commit()

    async def send() -> httpx.Response:
        response = await admin_client.post(
            "/v1/chat/completions",
            content=json.dumps({"model": model, "messages": []}),
            headers={"Authorization": f"Bearer {secret}", "content-type": "application/json"},
        )
        await app.state.usage_recorder._queue.join()
        return response

    assert (await send()).status_code == 200
    log = (await db_session.scalars(select(RequestLog))).one()
    assert log.model is not None and log.model
    assert NUL not in log.model
    counters = (await db_session.scalars(select(UsageCounter))).all()
    assert {(c.requests, c.estimated_cost) for c in counters} == {(1, Decimal("1"))}
    refused = await send()
    assert refused.headers["x-droutey-error"] == "budget_exceeded"
    assert upstream.call_count == 1


@pytest.mark.parametrize("action", ["update_provider", "replace_credential", "update_price"])
async def test_update_that_races_a_delete_is_not_found(
    db_engine: AsyncEngine, db_session: AsyncSession, action: str
) -> None:
    provider = await make_provider(db_session)
    price = await make_price(db_session, provider)
    await db_session.commit()
    provider_id, price_id = provider.id, price.id
    settings: Settings = make_settings()

    async with session_factory(db_engine)() as late:
        loaded = (await late.get(Provider, provider_id), await late.get(ModelPrice, price_id))
        assert None not in loaded
        await db_session.delete(price)
        await db_session.flush()
        await db_session.delete(provider)
        await db_session.commit()

        calls: dict[str, Callable[[], Awaitable[object]]] = {
            "update_provider": lambda: providers_service.update_provider(
                late, provider_id, provided={"daily_cost_limit"}, daily_cost_limit=Decimal("3")
            ),
            "replace_credential": lambda: providers_service.replace_credential(
                late, provider_id, credential="sk-new", settings=settings
            ),
            "update_price": lambda: prices_service.update_price(late, price_id, input_per_mtok=Decimal("9")),
        }
        with pytest.raises(DrouteyError) as error:
            await calls[action]()
        assert error.value.code is ErrorCode.NOT_FOUND
