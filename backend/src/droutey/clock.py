"""The only source of time in Droutey.

Always call ``clock.utcnow()`` / ``clock.monotonic()`` (or the functions imported from this module) instead of
``datetime.now()`` / ``time.monotonic()``. Tests freeze time by patching the ``_utcnow_impl`` and
``_monotonic_impl`` module attributes (see the ``frozen_clock`` fixture), which works no matter how the
functions below were imported.
"""

import time
from collections.abc import Callable
from datetime import UTC, datetime


def _system_utcnow() -> datetime:
    return datetime.now(UTC)


_utcnow_impl: Callable[[], datetime] = _system_utcnow
_monotonic_impl: Callable[[], float] = time.monotonic


def utcnow() -> datetime:
    """Current time as a timezone-aware UTC datetime."""
    return _utcnow_impl()


def monotonic() -> float:
    """Monotonic seconds, for durations, deadlines and rate limiting."""
    return _monotonic_impl()
