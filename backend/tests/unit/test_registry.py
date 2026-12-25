import asyncio
from datetime import datetime
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI

from droutey import clock
from droutey.deps import HttpClientDep, RegistryDep, SettingsDep
from droutey.errors import ErrorCode
from droutey.main import create_app
from droutey.proxy.registry import ActiveRequest, ActiveRequestRegistry, Effects
from tests.conftest import FrozenClock, make_settings


def make_request(
    *,
    key_id: UUID | None = None,
    provider_id: UUID | None = None,
    started_at: datetime | None = None,
    model: str | None = "gpt-test",
    stream: bool = False,
) -> ActiveRequest:
    return ActiveRequest(
        request_id=uuid4(),
        key_id=key_id if key_id is not None else uuid4(),
        provider_id=provider_id if provider_id is not None else uuid4(),
        started_at=started_at if started_at is not None else clock.utcnow(),
        model=model,
        stream=stream,
    )


async def test_abort_sets_fields_and_wakes_waiters() -> None:
    entry = make_request(stream=True)
    assert entry.aborted is False
    assert entry.abort_reason is None
    assert not entry.abort_event.is_set()

    waiter = asyncio.create_task(entry.abort_event.wait())
    await asyncio.sleep(0)
    assert not waiter.done()

    entry.abort(ErrorCode.KEY_DISABLED)
    assert entry.aborted is True
    assert entry.abort_reason is ErrorCode.KEY_DISABLED
    assert entry.abort_event.is_set()
    await asyncio.wait_for(waiter, timeout=0.1)


def test_abort_all_aborts_all_active() -> None:
    registry = ActiveRequestRegistry()
    entries = [make_request(stream=i % 2 == 0) for i in range(3)]
    for entry in entries:
        registry.register(entry)

    assert registry.abort_all(ErrorCode.ROUTER_SUSPENDED) == 3
    for entry in entries:
        assert entry.aborted is True
        assert entry.abort_reason is ErrorCode.ROUTER_SUSPENDED
        assert entry.abort_event.is_set()

    assert registry.abort_all(ErrorCode.ROUTER_SUSPENDED) == 0


def test_abort_provider_only_affects_matching_entries() -> None:
    registry = ActiveRequestRegistry()
    provider_a, provider_b = uuid4(), uuid4()
    a1 = make_request(provider_id=provider_a)
    a2 = make_request(provider_id=provider_a)
    b1 = make_request(provider_id=provider_b)
    for entry in (a1, a2, b1):
        registry.register(entry)

    assert registry.abort_provider(provider_a, ErrorCode.PROVIDER_DISABLED) == 2
    for entry in (a1, a2):
        assert entry.aborted is True
        assert entry.abort_reason is ErrorCode.PROVIDER_DISABLED
        assert entry.abort_event.is_set()
    assert b1.aborted is False
    assert b1.abort_reason is None
    assert not b1.abort_event.is_set()

    assert registry.abort_provider(provider_a, ErrorCode.PROVIDER_DISABLED) == 0
    assert registry.abort_provider(uuid4(), ErrorCode.PROVIDER_DISABLED) == 0


def test_abort_key_only_affects_matching_entries() -> None:
    registry = ActiveRequestRegistry()
    key_a, key_b = uuid4(), uuid4()
    a1 = make_request(key_id=key_a)
    a2 = make_request(key_id=key_a)
    b1 = make_request(key_id=key_b)
    for entry in (a1, a2, b1):
        registry.register(entry)

    assert registry.abort_key(key_a, ErrorCode.KEY_DISABLED) == 2
    for entry in (a1, a2):
        assert entry.aborted is True
        assert entry.abort_reason is ErrorCode.KEY_DISABLED
        assert entry.abort_event.is_set()
    assert b1.aborted is False
    assert b1.abort_reason is None
    assert not b1.abort_event.is_set()

    assert registry.abort_key(key_a, ErrorCode.KEY_REVOKED) == 0
    assert registry.abort_key(uuid4(), ErrorCode.KEY_REVOKED) == 0


def test_unregister_is_idempotent() -> None:
    registry = ActiveRequestRegistry()
    keep = make_request()
    gone = make_request()
    registry.register(keep)
    registry.register(gone)

    registry.unregister(gone.request_id)
    assert [info.request_id for info in registry.snapshot()] == [keep.request_id]

    registry.unregister(gone.request_id)
    registry.unregister(uuid4())
    assert [info.request_id for info in registry.snapshot()] == [keep.request_id]


def test_snapshot_is_a_copy(frozen_clock: FrozenClock) -> None:
    registry = ActiveRequestRegistry()
    entry = make_request(started_at=frozen_clock.now, model="claude-x", stream=True)
    registry.register(entry)
    frozen_clock.advance(1.5)

    snapshot = registry.snapshot()
    assert len(snapshot) == 1
    info = snapshot[0]
    assert info.request_id == entry.request_id
    assert info.key_id == entry.key_id
    assert info.provider_id == entry.provider_id
    assert info.started_at == entry.started_at
    assert info.model == "claude-x"
    assert info.stream is True
    assert info.age_ms == 1500

    snapshot.clear()
    assert len(registry.snapshot()) == 1

    entry.model = "changed"
    assert info.model == "claude-x"
    info.model = "mutated"
    info.key_id = uuid4()
    info.age_ms = 999
    fresh = registry.snapshot()[0]
    assert fresh.model == "changed"
    assert fresh.key_id == entry.key_id
    assert fresh.age_ms == 1500


def test_empty_registry() -> None:
    registry = ActiveRequestRegistry()
    assert registry.snapshot() == []
    assert registry.abort_all(ErrorCode.ROUTER_SUSPENDED) == 0
    assert registry.abort_provider(uuid4(), ErrorCode.PROVIDER_DISABLED) == 0
    assert registry.abort_key(uuid4(), ErrorCode.KEY_DISABLED) == 0
    registry.unregister(uuid4())
    assert Effects().apply(registry) == 0


def test_effects_defaults_are_independent() -> None:
    first = Effects()
    second = Effects()
    assert first.abort_all is None
    first.abort_providers.append((uuid4(), ErrorCode.PROVIDER_DISABLED))
    first.abort_keys.append((uuid4(), ErrorCode.KEY_DISABLED))
    assert second.abort_providers == []
    assert second.abort_keys == []


def test_effects_apply_abort_all() -> None:
    registry = ActiveRequestRegistry()
    entries = [make_request(), make_request()]
    for entry in entries:
        registry.register(entry)

    assert Effects(abort_all=ErrorCode.ROUTER_SUSPENDED).apply(registry) == 2
    for entry in entries:
        assert entry.aborted is True
        assert entry.abort_reason is ErrorCode.ROUTER_SUSPENDED
        assert entry.abort_event.is_set()


def test_effects_apply_combinations_and_matching() -> None:
    registry = ActiveRequestRegistry()
    p1, p2 = uuid4(), uuid4()
    k1, k2 = uuid4(), uuid4()
    e11 = make_request(provider_id=p1, key_id=k1)
    e12 = make_request(provider_id=p1, key_id=k2)
    e21 = make_request(provider_id=p2, key_id=k1)
    e22 = make_request(provider_id=p2, key_id=k2)
    for entry in (e11, e12, e21, e22):
        registry.register(entry)

    effects = Effects(
        abort_providers=[(p1, ErrorCode.PROVIDER_DISABLED)],
        abort_keys=[(k1, ErrorCode.KEY_DISABLED)],
    )
    assert effects.apply(registry) == 3
    assert e11.aborted is True
    assert e11.abort_reason is ErrorCode.PROVIDER_DISABLED
    assert e12.aborted is True
    assert e12.abort_reason is ErrorCode.PROVIDER_DISABLED
    assert e21.aborted is True
    assert e21.abort_reason is ErrorCode.KEY_DISABLED
    assert e22.aborted is False
    assert e22.abort_reason is None
    assert not e22.abort_event.is_set()


def test_effects_apply_counts_distinct_aborted_requests() -> None:
    registry = ActiveRequestRegistry()
    provider_id = uuid4()
    entry = make_request(provider_id=provider_id)
    registry.register(entry)

    effects = Effects(
        abort_providers=[
            (provider_id, ErrorCode.PROVIDER_DISABLED),
            (provider_id, ErrorCode.PROVIDER_DISABLED),
        ],
        abort_keys=[(entry.key_id, ErrorCode.KEY_DISABLED)],
    )
    assert effects.apply(registry) == 1
    assert entry.abort_reason is ErrorCode.PROVIDER_DISABLED


def test_effects_apply_abort_all_takes_precedence() -> None:
    registry = ActiveRequestRegistry()
    key_id = uuid4()
    e1 = make_request(key_id=key_id)
    e2 = make_request(key_id=key_id)
    registry.register(e1)
    registry.register(e2)

    effects = Effects(
        abort_all=ErrorCode.ROUTER_SUSPENDED,
        abort_keys=[(key_id, ErrorCode.KEY_DISABLED)],
    )
    assert effects.apply(registry) == 2
    assert e1.abort_reason is ErrorCode.ROUTER_SUSPENDED
    assert e2.abort_reason is ErrorCode.ROUTER_SUSPENDED


async def test_lifespan_creates_registry(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeConnection:
        async def close(self) -> None:
            pass

    class FakeEngine:
        async def dispose(self) -> None:
            pass

    async def fake_acquire(engine: object) -> FakeConnection:
        return FakeConnection()

    monkeypatch.setattr("droutey.lifespan.create_engine_from_settings", lambda settings: FakeEngine())
    monkeypatch.setattr("droutey.lifespan.session_factory", lambda engine: None)
    monkeypatch.setattr("droutey.lifespan.acquire_instance_lock", fake_acquire)

    async with app.router.lifespan_context(app):
        assert isinstance(app.state.registry, ActiveRequestRegistry)


async def test_dependency_aliases_read_app_state() -> None:
    async with httpx.AsyncClient() as http_client:
        app = create_app(make_settings(), http_client=http_client)
        app.state.registry = ActiveRequestRegistry()

        @app.get("/_deps")
        async def deps_route(
            settings: SettingsDep,
            client: HttpClientDep,
            registry: RegistryDep,
        ) -> dict[str, bool]:
            return {
                "settings": settings is app.state.settings,
                "client": client is http_client,
                "registry": registry is app.state.registry,
            }

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            response = await c.get("/_deps")
        assert response.json() == {"settings": True, "client": True, "registry": True}


def test_aborted_since_reports_only_matching_later_stops() -> None:
    registry = ActiveRequestRegistry()
    key_id, provider_id = uuid4(), uuid4()
    registry.abort_key(key_id, ErrorCode.KEY_DISABLED)
    mark = registry.abort_mark()
    assert (
        registry.aborted_since(mark, key_id, provider_id) is None
    )  # the earlier stop is already in the database

    registry.abort_key(uuid4(), ErrorCode.KEY_REVOKED)
    registry.abort_provider(uuid4(), ErrorCode.PROVIDER_DISABLED)
    assert registry.aborted_since(mark, key_id, provider_id) is None

    registry.abort_key(key_id, ErrorCode.KEY_REVOKED)
    assert registry.aborted_since(mark, key_id, provider_id) is ErrorCode.KEY_REVOKED
    registry.abort_provider(provider_id, ErrorCode.PROVIDER_DISABLED)
    assert registry.aborted_since(mark, key_id, provider_id) is ErrorCode.PROVIDER_DISABLED
    registry.abort_all(ErrorCode.ROUTER_SUSPENDED)
    assert registry.aborted_since(mark, uuid4(), uuid4()) is ErrorCode.ROUTER_SUSPENDED
    assert registry.aborted_since(registry.abort_mark(), key_id, provider_id) is None
