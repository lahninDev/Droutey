"""Tests for the in-memory login throttle (SECURITY §4)."""

from droutey.services.auth import LoginThrottle
from tests.conftest import FrozenClock


def test_allows_five_failures_then_blocks_with_retry_after(frozen_clock: FrozenClock) -> None:
    throttle = LoginThrottle()
    for _ in range(5):
        assert throttle.retry_after("203.0.113.7") is None
        throttle.record_failure("203.0.113.7")

    assert throttle.retry_after("203.0.113.7") == 300

    frozen_clock.advance(299)
    assert throttle.retry_after("203.0.113.7") == 1

    frozen_clock.advance(1)
    assert throttle.retry_after("203.0.113.7") is None


def test_retry_after_counts_from_oldest_failure_that_must_expire(
    frozen_clock: FrozenClock,
) -> None:
    throttle = LoginThrottle()
    for _ in range(4):
        throttle.record_failure("203.0.113.7")
    frozen_clock.advance(100)
    throttle.record_failure("203.0.113.7")

    assert throttle.retry_after("203.0.113.7") == 200
    frozen_clock.advance(100)
    assert throttle.retry_after("203.0.113.7") == 100
    frozen_clock.advance(99)
    assert throttle.retry_after("203.0.113.7") == 1
    frozen_clock.advance(1)
    assert throttle.retry_after("203.0.113.7") is None


def test_per_ip_limit_is_isolated(frozen_clock: FrozenClock) -> None:
    throttle = LoginThrottle()
    for _ in range(5):
        throttle.record_failure("198.51.100.1")

    assert throttle.retry_after("198.51.100.1") == 300
    assert throttle.retry_after("198.51.100.2") is None

    throttle.record_success("198.51.100.1")
    assert throttle.retry_after("198.51.100.1") is None

    frozen_clock.advance(300)
    assert throttle.retry_after("198.51.100.1") is None


def test_global_limit_blocks_new_ips_and_recovers_after_window(frozen_clock: FrozenClock) -> None:
    throttle = LoginThrottle()
    for index in range(30):
        ip = f"198.51.100.{index}"
        assert throttle.retry_after(ip) is None
        throttle.record_failure(ip)

    assert throttle.retry_after("203.0.113.99") == 300
    frozen_clock.advance(120)
    assert throttle.retry_after("203.0.113.99") == 180
    frozen_clock.advance(180)
    assert throttle.retry_after("203.0.113.99") is None


def test_success_does_not_clear_global_failures(frozen_clock: FrozenClock) -> None:
    throttle = LoginThrottle()
    for index in range(30):
        throttle.record_failure(f"198.51.100.{index}")
    assert throttle.retry_after("198.51.100.0") == 300
    throttle.record_success("198.51.100.0")
    assert throttle.retry_after("198.51.100.0") == 300
    frozen_clock.advance(300)
    assert throttle.retry_after("198.51.100.0") is None


def test_reset_clears_all_state(frozen_clock: FrozenClock) -> None:
    throttle = LoginThrottle()
    for _ in range(5):
        throttle.record_failure("203.0.113.5")
    assert throttle.retry_after("203.0.113.5") is not None
    throttle.reset()
    assert throttle.retry_after("203.0.113.5") is None
