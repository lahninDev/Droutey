"""Process-local registry of in-flight proxy requests and post-commit abort effects.

See docs/ARCHITECTURE.md §7.4 and ADR-018.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from droutey import clock
from droutey.errors import ErrorCode


@dataclass(slots=True)
class ActiveRequest:
    """One request currently being forwarded upstream."""

    request_id: UUID
    key_id: UUID
    provider_id: UUID
    started_at: datetime
    model: str | None
    stream: bool
    aborted: bool = False
    abort_reason: ErrorCode | None = None
    abort_event: asyncio.Event = field(default_factory=asyncio.Event)

    def abort(self, reason: ErrorCode) -> None:
        self.aborted = True
        self.abort_reason = reason
        self.abort_event.set()


@dataclass(slots=True)
class ActiveRequestInfo:
    """Snapshot of an active request for GET /api/v1/active-requests."""

    request_id: UUID
    key_id: UUID
    provider_id: UUID
    started_at: datetime
    model: str | None
    stream: bool
    age_ms: int = 0


class ActiveRequestRegistry:
    """Tracks in-flight proxy requests so admin actions can abort them after commit.

    All methods are synchronous and contain no ``await`` points, so mutations and snapshots are atomic with
    respect to other asyncio tasks in the single-process server (ADR-002); no lock is needed.
    """

    def __init__(self) -> None:
        self._requests: dict[UUID, ActiveRequest] = {}
        # The latest abort per scope, numbered, for requests not registered yet. One small entry per id an
        # admin has ever stopped, so it needs no cleanup.
        self._abort_count = 0
        self._last_abort_all: tuple[int, ErrorCode] | None = None
        self._last_aborts: dict[UUID, tuple[int, ErrorCode]] = {}  # by key id or provider id

    def abort_mark(self) -> int:
        """Take this before reading authorization state, and pass it to ``aborted_since``."""
        return self._abort_count

    def aborted_since(self, mark: int, key_id: UUID, provider_id: UUID) -> ErrorCode | None:
        """Why a request that is about to register must not start, or ``None``.

        An admin stop can commit after the request read its authorization but before it registers. The
        stop cannot see the request then, so the request has to see the stop.
        """
        for last in (self._last_abort_all, self._last_aborts.get(provider_id), self._last_aborts.get(key_id)):
            if last is not None and last[0] > mark:
                return last[1]
        return None

    def register(self, entry: ActiveRequest) -> None:
        self._requests[entry.request_id] = entry

    def unregister(self, request_id: UUID) -> None:
        self._requests.pop(request_id, None)

    def abort_all(self, reason: ErrorCode) -> int:
        self._abort_count += 1
        self._last_abort_all = (self._abort_count, reason)
        return self._abort_matching(lambda _: True, reason)

    def abort_provider(self, provider_id: UUID, reason: ErrorCode) -> int:
        self._abort_count += 1
        self._last_aborts[provider_id] = (self._abort_count, reason)
        return self._abort_matching(lambda entry: entry.provider_id == provider_id, reason)

    def abort_key(self, key_id: UUID, reason: ErrorCode) -> int:
        self._abort_count += 1
        self._last_aborts[key_id] = (self._abort_count, reason)
        return self._abort_matching(lambda entry: entry.key_id == key_id, reason)

    def snapshot(self) -> list[ActiveRequestInfo]:
        now = clock.utcnow()
        return [
            ActiveRequestInfo(
                request_id=entry.request_id,
                key_id=entry.key_id,
                provider_id=entry.provider_id,
                started_at=entry.started_at,
                model=entry.model,
                stream=entry.stream,
                age_ms=max(0, int((now - entry.started_at).total_seconds() * 1000)),
            )
            for entry in self._requests.values()
        ]

    def _abort_matching(self, predicate: Callable[[ActiveRequest], bool], reason: ErrorCode) -> int:
        aborted = 0
        for entry in self._requests.values():
            if not entry.aborted and predicate(entry):
                entry.abort(reason)
                aborted += 1
        return aborted


@dataclass(slots=True)
class Effects:
    """Post-commit side effects returned by admin services and applied by routes."""

    abort_all: ErrorCode | None = None
    abort_providers: list[tuple[UUID, ErrorCode]] = field(default_factory=list)
    abort_keys: list[tuple[UUID, ErrorCode]] = field(default_factory=list)

    def apply(self, registry: ActiveRequestRegistry) -> int:
        aborted = 0
        if self.abort_all is not None:
            aborted += registry.abort_all(self.abort_all)
        for provider_id, reason in self.abort_providers:
            aborted += registry.abort_provider(provider_id, reason)
        for key_id, reason in self.abort_keys:
            aborted += registry.abort_key(key_id, reason)
        return aborted
