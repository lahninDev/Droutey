"""Integration tests for proxy budget checks and limiter lifespan wiring (T-302)."""

from collections.abc import Awaitable
from datetime import UTC, date, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from fastapi import FastAPI
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from starlette.requests import Request

from droutey.db.models import LocalKey, Provider, UsageCounter, UsagePeriod
from droutey.deps import get_concurrency_limiter, get_rate_limiter
from droutey.errors import DrouteyError, ErrorCode
from droutey.providers.openai import CHAT_COMPLETIONS, MODELS
from droutey.proxy.authz import AuthContext, KeyLimits, ProviderLimits
from droutey.proxy.limits import ConcurrencyLimiter, RateLimiter, check_budgets
from tests.conftest import FrozenClock
from tests.factories import make_key, make_price, make_provider


def _context(
    key: LocalKey,
    provider: Provider,
    *,
    endpoint: Any = CHAT_COMPLETIONS,
    model: str | None = "gpt-4o",
) -> AuthContext:
    return AuthContext(
        key_id=key.id,
        key_name=key.name,
        provider_id=provider.id,
        provider_kind="openai",
        provider_base_url=provider.base_url,
        credential="test-upstream-credential-never-logged",
        endpoint=endpoint,
        model=model,
        stream=False,
        allowed_models=(),
        limits=KeyLimits(
            rpm_limit=key.rpm_limit,
            max_concurrency=key.max_concurrency,
            daily_request_limit=key.daily_request_limit,
            daily_cost_limit=key.daily_cost_limit,
            monthly_cost_limit=key.monthly_cost_limit,
            max_request_seconds=key.max_request_seconds,
        ),
        provider_limits=ProviderLimits(
            daily_cost_limit=provider.daily_cost_limit,
            monthly_cost_limit=provider.monthly_cost_limit,
        ),
    )


def _counter(
    key: LocalKey,
    period: UsagePeriod,
    period_start: date,
    *,
    requests: int = 0,
    estimated_cost: str = "0",
) -> UsageCounter:
    return UsageCounter(
        local_key_id=key.id,
        period=period,
        period_start=period_start,
        requests=requests,
        input_tokens=0,
        output_tokens=0,
        cache_read_tokens=0,
        cache_write_tokens=0,
        estimated_cost=Decimal(estimated_cost),
    )


def _previous_month_start(day: date) -> date:
    if day.month == 1:
        return date(day.year - 1, 12, 1)
    return date(day.year, day.month - 1, 1)


async def _expect_error(
    awaitable: Awaitable[None],
    code: ErrorCode,
) -> DrouteyError:
    with pytest.raises(DrouteyError) as exc_info:
        await awaitable
    assert exc_info.value.code is code
    return exc_info.value


class _ExplodingSession:
    def __init__(self) -> None:
        self.called = False

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        self.called = True
        raise AssertionError("database must not be queried")

    async def scalars(self, *args: Any, **kwargs: Any) -> Any:
        self.called = True
        raise AssertionError("database must not be queried")


class _FailingSession:
    def __init__(self) -> None:
        self.called = False

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        self.called = True
        raise SQLAlchemyError("SELECT secret detail")

    async def scalars(self, *args: Any, **kwargs: Any) -> Any:
        self.called = True
        raise SQLAlchemyError("SELECT secret detail")


async def test_key_daily_request_limit(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider, daily_request_limit=2)
    today = frozen_clock.now.astimezone(UTC).date()
    db_session.add(_counter(key, UsagePeriod.DAY, today - timedelta(days=1), requests=100))
    current = _counter(key, UsagePeriod.DAY, today, requests=1)
    db_session.add(current)
    await db_session.commit()

    ctx = _context(key, provider)
    await check_budgets(db_session, ctx, frozen_clock.now)

    current.requests = 2
    await db_session.commit()
    error = await _expect_error(check_budgets(db_session, ctx, frozen_clock.now), ErrorCode.BUDGET_EXCEEDED)
    assert "Daily request" in error.message


async def test_key_daily_cost_limit(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider, daily_cost_limit=Decimal("1.000000"))
    await make_price(db_session, provider, model_pattern="gpt-4o")
    today = frozen_clock.now.astimezone(UTC).date()
    db_session.add(_counter(key, UsagePeriod.DAY, today - timedelta(days=1), estimated_cost="50.000000"))
    current = _counter(key, UsagePeriod.DAY, today, estimated_cost="0.500000")
    db_session.add(current)
    await db_session.commit()

    ctx = _context(key, provider)
    await check_budgets(db_session, ctx, frozen_clock.now)

    current.estimated_cost = Decimal("1.000000")
    await db_session.commit()
    await _expect_error(check_budgets(db_session, ctx, frozen_clock.now), ErrorCode.BUDGET_EXCEEDED)


async def test_key_monthly_cost_limit(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider, monthly_cost_limit=Decimal("5.000000"))
    await make_price(db_session, provider, model_pattern="gpt-4o")
    today = frozen_clock.now.astimezone(UTC).date()
    month_start = date(today.year, today.month, 1)
    db_session.add(
        _counter(
            key,
            UsagePeriod.MONTH,
            _previous_month_start(today),
            estimated_cost="100.000000",
        )
    )
    current = _counter(key, UsagePeriod.MONTH, month_start, estimated_cost="4.500000")
    db_session.add(current)
    await db_session.commit()

    ctx = _context(key, provider)
    await check_budgets(db_session, ctx, frozen_clock.now)

    current.estimated_cost = Decimal("5.000000")
    await db_session.commit()
    await _expect_error(check_budgets(db_session, ctx, frozen_clock.now), ErrorCode.BUDGET_EXCEEDED)


async def test_provider_daily_cost_limit_sums_all_keys(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session, daily_cost_limit=Decimal("10.000000"))
    key_one, _ = await make_key(db_session, provider)
    key_two, _ = await make_key(db_session, provider)
    other_provider = await make_provider(db_session)
    other_key, _ = await make_key(db_session, other_provider)
    await make_price(db_session, provider, model_pattern="gpt-4o")
    today = frozen_clock.now.astimezone(UTC).date()

    db_session.add(_counter(key_one, UsagePeriod.DAY, today, estimated_cost="4.000000"))
    second_today = _counter(key_two, UsagePeriod.DAY, today, estimated_cost="5.000000")
    db_session.add(second_today)
    db_session.add(_counter(key_two, UsagePeriod.DAY, today - timedelta(days=1), estimated_cost="99"))
    db_session.add(_counter(other_key, UsagePeriod.DAY, today, estimated_cost="100.000000"))
    await db_session.commit()

    ctx = _context(key_one, provider)
    await check_budgets(db_session, ctx, frozen_clock.now)

    second_today.estimated_cost = Decimal("6.000000")
    await db_session.commit()
    await _expect_error(check_budgets(db_session, ctx, frozen_clock.now), ErrorCode.BUDGET_EXCEEDED)


async def test_provider_monthly_cost_limit_sums_all_keys(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session, monthly_cost_limit=Decimal("5.000000"))
    key_one, _ = await make_key(db_session, provider)
    key_two, _ = await make_key(db_session, provider)
    await make_price(db_session, provider, model_pattern="gpt-4o")
    today = frozen_clock.now.astimezone(UTC).date()
    month_start = date(today.year, today.month, 1)
    db_session.add(
        _counter(
            key_two,
            UsagePeriod.MONTH,
            _previous_month_start(today),
            estimated_cost="100.000000",
        )
    )
    current = _counter(key_two, UsagePeriod.MONTH, month_start, estimated_cost="4.000000")
    db_session.add(current)
    await db_session.commit()

    ctx = _context(key_one, provider)
    await check_budgets(db_session, ctx, frozen_clock.now)

    current.estimated_cost = Decimal("5.000000")
    await db_session.commit()
    await _expect_error(check_budgets(db_session, ctx, frozen_clock.now), ErrorCode.BUDGET_EXCEEDED)


async def test_zero_cost_limit_rejects_without_spend(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider, daily_cost_limit=Decimal("0"))
    await make_price(db_session, provider, model_pattern="gpt-4o")
    await db_session.commit()

    await _expect_error(
        check_budgets(db_session, _context(key, provider), frozen_clock.now),
        ErrorCode.BUDGET_EXCEEDED,
    )


async def test_non_billable_endpoint_skips_budgets(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(
        db_session,
        provider,
        daily_request_limit=1,
        daily_cost_limit=Decimal("1.000000"),
    )
    ctx = _context(key, provider, endpoint=MODELS, model=None)
    session = _ExplodingSession()

    await check_budgets(cast(AsyncSession, session), ctx, frozen_clock.now)
    assert session.called is False


async def test_unknown_price_with_key_or_provider_cost_limit(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider, daily_cost_limit=Decimal("1.000000"))
    await db_session.commit()

    await _expect_error(
        check_budgets(db_session, _context(key, provider), frozen_clock.now),
        ErrorCode.PRICE_UNKNOWN,
    )

    provider_limited = await make_provider(db_session, daily_cost_limit=Decimal("1.000000"))
    provider_key, _ = await make_key(db_session, provider_limited)
    await db_session.commit()
    await _expect_error(
        check_budgets(db_session, _context(provider_key, provider_limited), frozen_clock.now),
        ErrorCode.PRICE_UNKNOWN,
    )


async def test_request_limit_without_price_is_allowed(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider, daily_request_limit=5)
    await db_session.commit()

    await check_budgets(db_session, _context(key, provider), frozen_clock.now)


async def test_no_limits_skips_database(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider)
    session = _ExplodingSession()

    await check_budgets(cast(AsyncSession, session), _context(key, provider), frozen_clock.now)
    assert session.called is False


async def test_request_budget_uses_one_counters_query(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider, daily_request_limit=5)
    await db_session.commit()
    statements: list[str] = []

    def _capture(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(db_engine.sync_engine, "before_cursor_execute", _capture)
    try:
        await check_budgets(db_session, _context(key, provider), frozen_clock.now)
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", _capture)

    selects = [statement for statement in statements if statement.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1
    assert "usage_counters" in selects[0].lower()


async def test_cost_budget_uses_one_counters_query(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider, daily_cost_limit=Decimal("1.000000"))
    await make_price(db_session, provider, model_pattern="gpt-4o")
    await db_session.commit()
    statements: list[str] = []

    def _capture(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(db_engine.sync_engine, "before_cursor_execute", _capture)
    try:
        await check_budgets(db_session, _context(key, provider), frozen_clock.now)
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", _capture)

    counter_queries = [statement for statement in statements if "usage_counters" in statement.lower()]
    assert len(counter_queries) == 1


async def test_cost_budget_accepts_pre_resolved_price(
    db_session: AsyncSession,
    db_engine: AsyncEngine,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider, daily_cost_limit=Decimal("1.000000"))
    price = await make_price(db_session, provider, model_pattern="gpt-4o")
    await db_session.commit()
    statements: list[str] = []

    def _capture(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(db_engine.sync_engine, "before_cursor_execute", _capture)
    try:
        await check_budgets(db_session, _context(key, provider), price)
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", _capture)

    assert len(statements) == 1
    assert "usage_counters" in statements[0].lower()


async def test_budget_check_fails_closed_on_database_error(
    db_session: AsyncSession,
    frozen_clock: FrozenClock,
) -> None:
    provider = await make_provider(db_session)
    key, _ = await make_key(db_session, provider, daily_request_limit=1)
    await db_session.commit()

    failing = _FailingSession()
    error = await _expect_error(
        check_budgets(cast(AsyncSession, failing), _context(key, provider), frozen_clock.now),
        ErrorCode.SERVICE_UNAVAILABLE,
    )
    assert failing.called is True
    assert "secret detail" not in error.message
    assert "SELECT" not in error.message

    cost_key, _ = await make_key(db_session, provider, daily_cost_limit=Decimal("1.000000"))
    await db_session.commit()
    failing_price = _FailingSession()
    error = await _expect_error(
        check_budgets(
            cast(AsyncSession, failing_price),
            _context(cost_key, provider),
            frozen_clock.now,
        ),
        ErrorCode.SERVICE_UNAVAILABLE,
    )
    assert failing_price.called is True
    assert "secret detail" not in error.message
    assert "SELECT" not in error.message


async def test_lifespan_creates_limiter_singletons(
    app: FastAPI,
    db_engine: AsyncEngine,
) -> None:
    async with app.router.lifespan_context(app):
        assert isinstance(app.state.rate_limiter, RateLimiter)
        assert isinstance(app.state.concurrency_limiter, ConcurrencyLimiter)
        request = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/healthz",
                "raw_path": b"/healthz",
                "query_string": b"",
                "headers": [],
                "scheme": "http",
                "server": ("testserver", 80),
                "client": ("127.0.0.1", 12345),
                "root_path": "",
                "app": app,
            }
        )
        assert get_rate_limiter(request) is app.state.rate_limiter
        assert get_concurrency_limiter(request) is app.state.concurrency_limiter
