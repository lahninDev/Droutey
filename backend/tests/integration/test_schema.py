import logging
from datetime import date
from decimal import Decimal
from typing import Annotated

import httpx
import pytest
from fastapi import Depends, FastAPI
from sqlalchemy import func, insert, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from droutey import clock
from droutey.db import (
    InstanceLockError,
    acquire_instance_lock,
    create_engine_from_settings,
    get_session,
)
from droutey.db.models import (
    AdminCredential,
    AuditActor,
    AuditEvent,
    KeyStatus,
    Provider,
    ProviderKind,
    RouterSettings,
    UsageCounter,
    UsagePeriod,
)
from droutey.main import create_app
from tests.conftest import make_settings
from tests.factories import make_key, make_price, make_provider, make_request_log


async def test_schema_has_all_tables(db_session: AsyncSession) -> None:
    connection = await db_session.connection()
    tables = set(await connection.run_sync(lambda sync: inspect(sync).get_table_names()))
    assert {
        "router_settings",
        "admin_credentials",
        "admin_sessions",
        "providers",
        "local_keys",
        "model_prices",
        "usage_counters",
        "request_logs",
        "audit_events",
        "template_catalog",
    } <= tables


async def test_router_settings_seeded_and_cannot_get_a_second_row(db_session: AsyncSession) -> None:
    row = await db_session.get(RouterSettings, 1)
    assert row is not None
    assert row.proxy_enabled is True

    with pytest.raises(IntegrityError):
        await db_session.execute(
            insert(RouterSettings).values(id=1, proxy_enabled=False, updated_at=clock.utcnow())
        )
    await db_session.rollback()

    db_session.add(RouterSettings(id=2, proxy_enabled=False, updated_at=clock.utcnow()))
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_admin_credentials_id_must_be_one(db_session: AsyncSession) -> None:
    db_session.add(AdminCredential(id=1, password_hash="hash", updated_at=clock.utcnow()))
    await db_session.flush()
    db_session.add(AdminCredential(id=2, password_hash="hash", updated_at=clock.utcnow()))
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_provider_kind_check_rejects_unknown_kind(db_session: AsyncSession) -> None:
    provider = await make_provider(db_session)
    provider.kind = "gemini"  # type: ignore[assignment]
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_local_key_status_check_rejects_unknown_status(db_session: AsyncSession) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    key.status = "paused"  # type: ignore[assignment]
    with pytest.raises(IntegrityError):
        await db_session.flush()


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("rpm_limit", 0),
        ("rpm_limit", -1),
        ("max_concurrency", 0),
        ("daily_request_limit", 0),
        ("daily_cost_limit", Decimal("-0.000001")),
        ("monthly_cost_limit", Decimal("-1")),
        ("max_request_seconds", 0),
    ],
)
async def test_local_key_limit_checks_reject_bad_values(
    db_session: AsyncSession, field: str, bad_value: int | Decimal
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    setattr(key, field, bad_value)
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_usage_counter_period_check_rejects_unknown_period(db_session: AsyncSession) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    counter = UsageCounter(
        local_key_id=key.id,
        period="year",  # type: ignore[arg-type]
        period_start=date(2026, 1, 1),
    )
    db_session.add(counter)
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_audit_event_actor_check_rejects_unknown_actor(db_session: AsyncSession) -> None:
    event = AuditEvent(actor="root", action="test.action")  # type: ignore[arg-type]
    db_session.add(event)
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_valid_boundary_values_are_accepted(db_session: AsyncSession) -> None:
    provider = await make_provider(
        db_session,
        kind=ProviderKind.ANTHROPIC,
        daily_cost_limit=Decimal("0"),
        monthly_cost_limit=Decimal("0"),
    )
    key, _ = await make_key(
        db_session,
        provider,
        allowed_models=["claude-*"],
        rpm_limit=1,
        max_concurrency=1,
        daily_request_limit=1,
        daily_cost_limit=Decimal("0"),
        monthly_cost_limit=Decimal("0"),
        max_request_seconds=1,
        status=KeyStatus.DISABLED,
    )
    price = await make_price(
        db_session,
        provider,
        model_pattern="claude-*",
        input_per_mtok=Decimal("0"),
        output_per_mtok=Decimal("0"),
    )
    counter = UsageCounter(
        local_key_id=key.id,
        period=UsagePeriod.DAY,
        period_start=date(2026, 1, 1),
    )
    event = AuditEvent(actor=AuditActor.SYSTEM, action="test.action", details={"field": "value"})
    log = await make_request_log(db_session, local_key_id=key.id, provider_id=provider.id)
    db_session.add_all([counter, event])
    await db_session.flush()
    assert price.input_per_mtok == Decimal("0")
    assert key.allowed_models == ["claude-*"]
    assert log.outcome == "success"


async def test_live_key_names_are_unique(db_session: AsyncSession) -> None:
    provider = await make_provider(db_session)
    await make_key(db_session, provider, name="shared")
    with pytest.raises(IntegrityError):
        await make_key(db_session, provider, name="shared")


async def test_disabled_key_name_is_still_reserved(db_session: AsyncSession) -> None:
    provider = await make_provider(db_session)
    await make_key(db_session, provider, name="shared", status=KeyStatus.DISABLED)
    with pytest.raises(IntegrityError):
        await make_key(db_session, provider, name="shared")


async def test_revoked_key_name_can_be_reused(db_session: AsyncSession) -> None:
    provider = await make_provider(db_session)
    old_key, _ = await make_key(db_session, provider, name="shared")
    old_key.status = KeyStatus.REVOKED
    old_key.revoked_at = clock.utcnow()
    await db_session.flush()

    new_key, _ = await make_key(db_session, provider, name="shared")
    assert new_key.id != old_key.id
    assert new_key.status is KeyStatus.ACTIVE


async def test_instance_lock_prevents_second_holder() -> None:
    engine = create_engine_from_settings(make_settings())
    holder = await acquire_instance_lock(engine)
    try:
        with pytest.raises(InstanceLockError):
            await acquire_instance_lock(engine)
    finally:
        await holder.close()
        await engine.dispose()

    engine_after = create_engine_from_settings(make_settings())
    try:
        holder_after = await acquire_instance_lock(engine_after)
        await holder_after.close()
    finally:
        await engine_after.dispose()


async def test_get_session_rolls_back_and_never_commits(db_engine: AsyncEngine) -> None:
    app = FastAPI()
    app.state.session_factory = async_sessionmaker(db_engine, expire_on_commit=False)

    @app.post("/touch")
    async def touch(session: Annotated[AsyncSession, Depends(get_session)]) -> dict[str, bool]:
        await make_provider(session)
        return {"ok": True}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post("/touch")
    assert response.status_code == 200

    async with async_sessionmaker(db_engine, expire_on_commit=False)() as check:
        count = await check.scalar(select(func.count()).select_from(Provider))
    assert count == 0


async def test_readyz_ok_with_database(client: httpx.AsyncClient) -> None:
    response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_second_app_instance_exits_with_code_1(
    client: httpx.AsyncClient,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (await client.get("/healthz")).status_code == 200
    exit_codes: list[int] = []

    def fake_exit(code: int) -> None:
        exit_codes.append(code)
        raise SystemExit(code)

    monkeypatch.setattr("droutey.lifespan.os._exit", fake_exit)
    second = create_app(make_settings())
    with caplog.at_level(logging.ERROR, logger="droutey.lifespan"), pytest.raises(SystemExit) as exc_info:
        async with second.router.lifespan_context(second):
            pass
    assert exc_info.value.code == 1
    assert exit_codes == [1]
    assert "another Droutey instance is running" in caplog.text
