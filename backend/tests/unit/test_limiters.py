"""Unit tests for proxy rate and concurrency limiters (T-302)."""

import asyncio
from uuid import UUID, uuid4

from droutey import clock
from droutey.proxy.limits import ConcurrencyLimiter, RateLimiter
from tests.conftest import FrozenClock


def test_rate_limiter_sliding_window_with_patched_monotonic_clock(
    frozen_clock: FrozenClock,
) -> None:
    limiter = RateLimiter()
    key = uuid4()

    assert limiter.check_and_record(key, 2, clock.monotonic()) is None
    frozen_clock.advance(30)
    assert limiter.check_and_record(key, 2, clock.monotonic()) is None
    frozen_clock.advance(10)

    retry_after = limiter.check_and_record(key, 2, clock.monotonic())
    assert retry_after == 20

    frozen_clock.advance(20)
    assert limiter.check_and_record(key, 2, clock.monotonic()) is None
    frozen_clock.advance(5)
    assert limiter.check_and_record(key, 2, clock.monotonic()) == 25


def test_rate_limiter_retry_after_rounds_up() -> None:
    limiter = RateLimiter()
    key = uuid4()

    assert limiter.check_and_record(key, 1, 1000.0) is None
    assert limiter.check_and_record(key, 1, 1000.25) == 60
    assert limiter.check_and_record(key, 1, 1030.1) == 30
    assert limiter.check_and_record(key, 1, 1059.0) == 1
    assert limiter.check_and_record(key, 1, 1060.0) is None


def test_rate_limiter_rejected_requests_are_not_recorded() -> None:
    limiter = RateLimiter()
    key = uuid4()

    assert limiter.check_and_record(key, 1, 1000.0) is None
    assert limiter.check_and_record(key, 1, 1030.0) == 30
    assert limiter.check_and_record(key, 1, 1060.0) is None
    assert limiter.check_and_record(key, 1, 1060.5) == 60


def test_rate_limiter_uses_independent_windows_per_key() -> None:
    limiter = RateLimiter()
    first = uuid4()
    second = uuid4()

    assert limiter.check_and_record(first, 1, 1000.0) is None
    assert limiter.check_and_record(first, 1, 1001.0) == 59
    assert limiter.check_and_record(second, 1, 1001.0) is None


def test_rate_limiter_none_limit_is_unlimited_and_not_recorded() -> None:
    limiter = RateLimiter()
    key = uuid4()

    for offset in range(5):
        assert limiter.check_and_record(key, None, 1000.0 + offset) is None
    assert limiter.check_and_record(key, 1, 1005.0) is None
    assert limiter.check_and_record(key, 1, 1005.5) == 60


def test_concurrency_limiter_enforces_limit_and_releases() -> None:
    limiter = ConcurrencyLimiter()
    key = uuid4()

    assert limiter.try_acquire(key, 2) is True
    assert limiter.try_acquire(key, 2) is True
    assert limiter.try_acquire(key, 2) is False

    limiter.release(key)
    assert limiter.try_acquire(key, 2) is True
    assert limiter.try_acquire(key, 2) is False


def test_concurrency_limiter_keys_are_independent_and_none_is_unlimited() -> None:
    limiter = ConcurrencyLimiter()
    first = uuid4()
    second = uuid4()

    assert limiter.try_acquire(first, 1) is True
    assert limiter.try_acquire(first, 1) is False
    assert limiter.try_acquire(second, 1) is True
    assert limiter.try_acquire(second, None) is True
    assert limiter.try_acquire(second, None) is True


async def test_concurrency_never_exceeds_limit_under_100_gather() -> None:
    limiter = ConcurrencyLimiter()
    key = uuid4()

    async def attempt() -> bool:
        return limiter.try_acquire(key, 5)

    results = await asyncio.gather(*(attempt() for _ in range(100)))
    assert sum(results) == 5


def test_concurrency_release_never_goes_negative() -> None:
    limiter = ConcurrencyLimiter()
    key = uuid4()

    limiter.release(key)
    limiter.release(key)
    assert limiter.try_acquire(key, 1) is True
    assert limiter.try_acquire(key, 1) is False


class _RequestToken:
    """Stand-in for a request-scoped token that releases its slot at most once."""

    def __init__(self, limiter: ConcurrencyLimiter, key_id: UUID) -> None:
        self._limiter = limiter
        self._key_id = key_id
        self._released = False

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._limiter.release(self._key_id)


def test_concurrency_release_is_idempotent_via_request_scoped_token() -> None:
    limiter = ConcurrencyLimiter()
    key = uuid4()

    assert limiter.try_acquire(key, 2) is True
    assert limiter.try_acquire(key, 2) is True
    token = _RequestToken(limiter, key)
    token.release()
    token.release()

    assert limiter.try_acquire(key, 2) is True
    assert limiter.try_acquire(key, 2) is False
