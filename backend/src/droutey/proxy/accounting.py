"""Usage accounting off the hot path (ARCHITECTURE §5, §8.3, ADR-010, ADR-032).

Requests submit a ``UsageRecord`` to the process-local ``UsageRecorder``; one background worker
writes queued records in batches (one transaction per batch, falling back to one transaction per
record if a batch fails). Accounting failures are logged and swallowed: they never fail a proxy
request.

``PendingUsage`` is the in-memory overlay that budgets add to the persisted counters: every billable
request admitted by the budget check stays in it until its record is written (or dropped), so
budget enforcement does not depend on how far the writer lags behind.
"""

import asyncio
import logging
from collections import deque
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Final
from uuid import UUID

from sqlalchemy import insert, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from droutey import clock
from droutey.models import LocalKey, ModelPrice, RequestLog, UsageCounter, UsagePeriod
from droutey.providers.base import Usage
from droutey.services.prices import estimate_cost, resolve_price

logger = logging.getLogger(__name__)

QUEUE_MAXSIZE: Final = 10_000
BATCH_MAX: Final = 500
# Longer than any budget check can wait for the database (pool timeout 10 s + statement time).
RELEASED_RETENTION_SECONDS: Final = 120.0
RELEASED_MAX: Final = 200_000
_ZERO: Final = Decimal("0")


class Outcome(StrEnum):
    """Possible values of ``request_logs.outcome`` (ARCHITECTURE §5)."""

    SUCCESS = "success"
    UPSTREAM_ERROR = "upstream_error"
    REJECTED = "rejected"
    UPSTREAM_UNREACHABLE = "upstream_unreachable"
    UPSTREAM_TIMEOUT = "upstream_timeout"
    STREAM_INTERRUPTED = "stream_interrupted"
    CLIENT_DISCONNECTED = "client_disconnected"
    ABORTED = "aborted"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    INTERNAL_ERROR = "internal_error"


@dataclass(frozen=True, slots=True)
class UsageRecord:
    """One request's accounting record: all ``request_logs`` columns except the computed cost,
    plus the flags that decide whether counters and ``last_used_at`` are updated.
    """

    id: UUID
    started_at: datetime
    outcome: Outcome
    local_key_id: UUID | None = None
    provider_id: UUID | None = None
    client_ip: str | None = None
    endpoint: str | None = None
    model: str | None = None
    stream: bool = False
    error_code: str | None = None
    http_status: int | None = None
    upstream_status: int | None = None
    duration_ms: int | None = None
    ttfb_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    usage_complete: bool = False
    forwarded: bool = False
    billable: bool = False


@dataclass(slots=True)
class PendingEntry:
    """One admitted billable request whose usage is not persisted yet."""

    key_id: UUID
    provider_id: UUID
    started_at: datetime
    record: UsageRecord | None = None

    @property
    def day(self) -> date:
        return self.started_at.astimezone(UTC).date()


class PendingUsage:
    """In-memory overlay of admitted-but-unpersisted usage (ADR-032; ADR-002 allows limiter state).

        Lifecycle per billable request: ``reserve`` right after the budget check passes (no await in
        between, so concurrent requests see each other), ``attach`` when the request finishes and its
        record is queued, ``release`` once the record is written or dropped. Snapshots let a budget check
        count entries released while it was reading the database: ``snapshot`` + ``released_since`` the
    check's starting ``release_seq`` covers every entry not yet visible in the counters it read (may
    briefly overcount, never undercounts).
    """

    def __init__(self) -> None:
        self._entries: dict[UUID, PendingEntry] = {}
        # Recently released entries, so a budget check can count entries released while it awaited
        # the database (they may not be visible in the counters it read yet).
        self._released: deque[tuple[int, float, UUID, PendingEntry]] = deque()
        self._release_seq = 0
        self._by_key: dict[UUID, set[UUID]] = {}
        self._by_provider: dict[UUID, set[UUID]] = {}

    def __len__(self) -> int:
        return len(self._entries)

    def reserve(self, request_id: UUID, key_id: UUID, provider_id: UUID, started_at: datetime) -> None:
        if request_id in self._entries:
            return
        self._entries[request_id] = PendingEntry(
            key_id=key_id, provider_id=provider_id, started_at=started_at
        )
        self._by_key.setdefault(key_id, set()).add(request_id)
        self._by_provider.setdefault(provider_id, set()).add(request_id)

    def attach(self, record: UsageRecord) -> None:
        """Keep the finished record's usage until it is persisted; drop entries that never count."""
        entry = self._entries.get(record.id)
        if entry is None:
            return
        if record.forwarded and record.billable:
            entry.record = record
        else:
            self.release(record.id)

    @property
    def release_seq(self) -> int:
        return self._release_seq

    def release(self, request_id: UUID) -> None:
        entry = self._entries.pop(request_id, None)
        if entry is None:
            return
        self._release_seq += 1
        now = clock.monotonic()
        self._released.append((self._release_seq, now, request_id, entry))
        while self._released and (
            now - self._released[0][1] > RELEASED_RETENTION_SECONDS or len(self._released) > RELEASED_MAX
        ):
            self._released.popleft()
        for index, owner in ((self._by_key, entry.key_id), (self._by_provider, entry.provider_id)):
            ids = index.get(owner)
            if ids is not None:
                ids.discard(request_id)
                if not ids:
                    del index[owner]

    def released_since(
        self, seq: int, *, key_id: UUID | None = None, provider_id: UUID | None = None
    ) -> dict[UUID, PendingEntry]:
        """Entries released after ``seq`` (a value of ``release_seq``) for a key and/or provider."""
        found: dict[UUID, PendingEntry] = {}
        for released_seq, _, request_id, entry in reversed(self._released):
            if released_seq <= seq:
                break
            if (key_id is not None and entry.key_id == key_id) or (
                provider_id is not None and entry.provider_id == provider_id
            ):
                found[request_id] = entry
        return found

    def snapshot(
        self, *, key_id: UUID | None = None, provider_id: UUID | None = None
    ) -> dict[UUID, PendingEntry]:
        """Entries for a key and/or a provider (references, so later releases do not remove them)."""
        ids: set[UUID] = set()
        if key_id is not None:
            ids |= self._by_key.get(key_id, set())
        if provider_id is not None:
            ids |= self._by_provider.get(provider_id, set())
        return {request_id: self._entries[request_id] for request_id in ids}


def _token_count(value: int | None) -> int:
    return value if value is not None else 0


def _has_usage(record: UsageRecord) -> bool:
    return any(
        value is not None
        for value in (
            record.input_tokens,
            record.output_tokens,
            record.cache_read_tokens,
            record.cache_write_tokens,
        )
    )


async def _compute_cost(session: AsyncSession, record: UsageRecord) -> Decimal | None:
    if record.provider_id is None or record.model is None or not _has_usage(record):
        return None
    price = await resolve_price(session, record.provider_id, record.model)
    if price is None:
        return None
    usage = Usage(
        input_tokens=record.input_tokens,
        output_tokens=record.output_tokens,
        cache_read_tokens=record.cache_read_tokens,
        cache_write_tokens=record.cache_write_tokens,
        complete=record.usage_complete,
    )
    return estimate_cost(price, usage).amount


async def _upsert_counters(
    session: AsyncSession,
    key_id: UUID,
    record: UsageRecord,
    cost: Decimal | None,
) -> None:
    started = record.started_at.astimezone(UTC)
    day = started.date()
    month = date(day.year, day.month, 1)
    input_tokens = _token_count(record.input_tokens)
    output_tokens = _token_count(record.output_tokens)
    cache_read_tokens = _token_count(record.cache_read_tokens)
    cache_write_tokens = _token_count(record.cache_write_tokens)
    estimated_cost = cost if cost is not None else _ZERO

    for period, period_start in ((UsagePeriod.DAY, day), (UsagePeriod.MONTH, month)):
        statement = (
            pg_insert(UsageCounter)
            .values(
                local_key_id=key_id,
                period=period,
                period_start=period_start,
                requests=1,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cache_read_tokens=cache_read_tokens,
                cache_write_tokens=cache_write_tokens,
                estimated_cost=estimated_cost,
            )
            .on_conflict_do_update(
                index_elements=["local_key_id", "period", "period_start"],
                set_={
                    "requests": UsageCounter.requests + 1,
                    "input_tokens": UsageCounter.input_tokens + input_tokens,
                    "output_tokens": UsageCounter.output_tokens + output_tokens,
                    "cache_read_tokens": UsageCounter.cache_read_tokens + cache_read_tokens,
                    "cache_write_tokens": UsageCounter.cache_write_tokens + cache_write_tokens,
                    "estimated_cost": UsageCounter.estimated_cost + estimated_cost,
                },
            )
        )
        await session.execute(statement)


async def _write_record(session_factory: async_sessionmaker[AsyncSession], record: UsageRecord) -> None:
    async with session_factory() as session, session.begin():
        estimated_cost = await _compute_cost(session, record)
        session.add(
            RequestLog(
                id=record.id,
                started_at=record.started_at,
                local_key_id=record.local_key_id,
                provider_id=record.provider_id,
                client_ip=record.client_ip,
                endpoint=record.endpoint,
                model=record.model,
                stream=record.stream,
                outcome=record.outcome.value,
                error_code=record.error_code,
                http_status=record.http_status,
                upstream_status=record.upstream_status,
                duration_ms=record.duration_ms,
                ttfb_ms=record.ttfb_ms,
                input_tokens=record.input_tokens,
                output_tokens=record.output_tokens,
                cache_read_tokens=record.cache_read_tokens,
                cache_write_tokens=record.cache_write_tokens,
                usage_complete=record.usage_complete,
                estimated_cost=estimated_cost,
            )
        )
        await session.flush()
        if record.forwarded and record.billable and record.local_key_id is not None:
            await _upsert_counters(session, record.local_key_id, record, estimated_cost)
        if record.forwarded and record.local_key_id is not None:
            await session.execute(
                update(LocalKey)
                .where(LocalKey.id == record.local_key_id)
                .values(last_used_at=clock.utcnow(), updated_at=LocalKey.updated_at)
            )


def _period_starts(started_at: datetime) -> tuple[date, date]:
    day = started_at.astimezone(UTC).date()
    return day, date(day.year, day.month, 1)


def _cost_for(record: UsageRecord, price: ModelPrice | None) -> Decimal | None:
    if price is None or not _has_usage(record):
        return None
    usage = Usage(
        input_tokens=record.input_tokens,
        output_tokens=record.output_tokens,
        cache_read_tokens=record.cache_read_tokens,
        cache_write_tokens=record.cache_write_tokens,
        complete=record.usage_complete,
    )
    return estimate_cost(price, usage).amount


async def _write_batch(
    session_factory: async_sessionmaker[AsyncSession], records: Sequence[UsageRecord]
) -> None:
    """Persist several records in one transaction: one multi-row insert, aggregated counter upserts,
    and one ``last_used_at`` update for all keys that forwarded traffic."""
    async with session_factory() as session, session.begin():
        prices: dict[tuple[UUID, str], ModelPrice | None] = {}
        rows: list[dict[str, Any]] = []
        counters: dict[tuple[UUID, UsagePeriod, date], dict[str, Any]] = {}
        used_keys: set[UUID] = set()
        for record in records:
            cost: Decimal | None = None
            if record.provider_id is not None and record.model is not None and _has_usage(record):
                price_key = (record.provider_id, record.model)
                if price_key not in prices:
                    prices[price_key] = await resolve_price(session, record.provider_id, record.model)
                cost = _cost_for(record, prices[price_key])
            rows.append(
                {
                    "id": record.id,
                    "started_at": record.started_at,
                    "local_key_id": record.local_key_id,
                    "provider_id": record.provider_id,
                    "client_ip": record.client_ip,
                    "endpoint": record.endpoint,
                    "model": record.model,
                    "stream": record.stream,
                    "outcome": record.outcome.value,
                    "error_code": record.error_code,
                    "http_status": record.http_status,
                    "upstream_status": record.upstream_status,
                    "duration_ms": record.duration_ms,
                    "ttfb_ms": record.ttfb_ms,
                    "input_tokens": record.input_tokens,
                    "output_tokens": record.output_tokens,
                    "cache_read_tokens": record.cache_read_tokens,
                    "cache_write_tokens": record.cache_write_tokens,
                    "usage_complete": record.usage_complete,
                    "estimated_cost": cost,
                }
            )
            if not record.forwarded or record.local_key_id is None:
                continue
            used_keys.add(record.local_key_id)
            if not record.billable:
                continue
            day, month = _period_starts(record.started_at)
            for period, period_start in ((UsagePeriod.DAY, day), (UsagePeriod.MONTH, month)):
                totals = counters.setdefault(
                    (record.local_key_id, period, period_start),
                    {
                        "local_key_id": record.local_key_id,
                        "period": period,
                        "period_start": period_start,
                        "requests": 0,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "cache_read_tokens": 0,
                        "cache_write_tokens": 0,
                        "estimated_cost": _ZERO,
                    },
                )
                totals["requests"] += 1
                totals["input_tokens"] += _token_count(record.input_tokens)
                totals["output_tokens"] += _token_count(record.output_tokens)
                totals["cache_read_tokens"] += _token_count(record.cache_read_tokens)
                totals["cache_write_tokens"] += _token_count(record.cache_write_tokens)
                totals["estimated_cost"] += cost if cost is not None else _ZERO
        await session.execute(insert(RequestLog), rows)
        if counters:
            statement = pg_insert(UsageCounter).values(list(counters.values()))
            excluded = statement.excluded
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=["local_key_id", "period", "period_start"],
                    set_={
                        "requests": UsageCounter.requests + excluded.requests,
                        "input_tokens": UsageCounter.input_tokens + excluded.input_tokens,
                        "output_tokens": UsageCounter.output_tokens + excluded.output_tokens,
                        "cache_read_tokens": UsageCounter.cache_read_tokens + excluded.cache_read_tokens,
                        "cache_write_tokens": UsageCounter.cache_write_tokens + excluded.cache_write_tokens,
                        "estimated_cost": UsageCounter.estimated_cost + excluded.estimated_cost,
                    },
                )
            )
        if used_keys:
            await session.execute(
                update(LocalKey)
                .where(LocalKey.id.in_(used_keys))
                .values(last_used_at=clock.utcnow(), updated_at=LocalKey.updated_at)
                .execution_options(synchronize_session=False)
            )


class UsageRecorder:
    """Bounded in-process queue plus one worker task that persists usage records.

    ``submit`` is synchronous, never raises and never awaits (ADR-010). Call ``start`` once from the
    lifespan; call ``drain`` on shutdown after the server stops accepting requests.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        maxsize: int = QUEUE_MAXSIZE,
    ) -> None:
        self._session_factory = session_factory
        self._queue: asyncio.Queue[UsageRecord] = asyncio.Queue(maxsize=maxsize)
        self._worker: asyncio.Task[None] | None = None
        self.dropped = 0
        self.pending = PendingUsage()

    def start(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run(), name="droutey-usage-worker")

    @property
    def queue_depth(self) -> int:
        return self._queue.qsize()

    def submit(self, record: UsageRecord) -> None:
        self.pending.attach(record)
        try:
            self._queue.put_nowait(record)
        except asyncio.QueueFull:
            self.pending.release(record.id)
            self.dropped += 1
            logger.warning(
                "usage record queue full; dropping record",
                extra={"request_id": str(record.id)},
            )

    async def drain(self, timeout: float) -> None:  # noqa: ASYNC109 - contract signature (ARCHITECTURE §8.3)
        worker = self._worker
        if worker is None:
            return
        try:
            async with asyncio.timeout(timeout):
                await self._queue.join()
        except TimeoutError:
            logger.warning(
                "usage recorder drain timed out",
                extra={"pending_records": self._queue.qsize()},
            )
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
        self._worker = None

    async def _run(self) -> None:
        while True:
            batch = [await self._queue.get()]
            while len(batch) < BATCH_MAX:
                try:
                    batch.append(self._queue.get_nowait())
                except asyncio.QueueEmpty:
                    break
            try:
                await self._persist(batch)
            finally:
                for record in batch:
                    self.pending.release(record.id)
                    self._queue.task_done()

    async def _persist(self, batch: list[UsageRecord]) -> None:
        # The batch path (Core statements) is used for any size, including single records.
        if batch:
            try:
                await _write_batch(self._session_factory, batch)
                return
            except Exception:
                logger.warning(
                    "usage batch write failed; writing records one by one",
                    extra={"batch_size": len(batch)},
                )
        for record in batch:
            try:
                await _write_record(self._session_factory, record)
            except Exception:
                logger.exception(
                    "failed to write usage record",
                    extra={"request_id": str(record.id)},
                )
