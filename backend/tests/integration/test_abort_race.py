"""Admin stops reach requests that passed authorization but were not yet registered as in flight."""

from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

import droutey.proxy.routes as proxy_routes
from droutey.security.crypto import CredentialCipher
from tests.conftest import TEST_ENCRYPTION_KEY
from tests.factories import make_key, make_provider
from tests.fakes.upstream import FakeUpstream


@pytest.mark.parametrize(
    ("stop", "error"),
    [
        ("suspend", "router_suspended"),
        ("provider", "provider_disabled"),
        ("key", "key_disabled"),
        ("revoke", "key_revoked"),
    ],
)
async def test_stop_between_authorization_and_registration(
    app: FastAPI,
    admin_client: httpx.AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    stop: str,
    error: str,
) -> None:
    upstream = FakeUpstream(json_body={"id": "x", "choices": []})
    app.state.http_client = httpx.AsyncClient(transport=upstream.transport())
    provider = await make_provider(
        db_session, credential_ciphertext=CredentialCipher(TEST_ENCRYPTION_KEY).encrypt("sk-upstream-test")
    )
    key, secret = await make_key(db_session, provider)
    await db_session.commit()
    real_check = proxy_routes.check_budgets

    async def stop_during_check(*args: Any, **kwargs: Any) -> None:
        await real_check(*args, **kwargs)
        match stop:
            case "suspend":
                response = await admin_client.patch("/api/v1/settings", json={"proxy_enabled": False})
            case "provider":
                response = await admin_client.patch(
                    f"/api/v1/providers/{provider.id}", json={"enabled": False}
                )
            case "key":
                response = await admin_client.patch(f"/api/v1/keys/{key.id}", json={"status": "disabled"})
            case _:
                response = await admin_client.post(f"/api/v1/keys/{key.id}/revoke")
        assert response.status_code == 200, response.text

    monkeypatch.setattr(proxy_routes, "check_budgets", stop_during_check)
    response = await admin_client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {secret}"},
        json={"model": "m", "messages": []},
    )
    assert upstream.call_count == 0
    assert response.headers["x-droutey-error"] == error
