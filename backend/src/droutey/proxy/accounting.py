"""Usage accounting off the hot path (ARCHITECTURE §5, §8.3, ADR-010).

Requests submit a ``UsageRecord`` to the process-local ``UsageRecorder``; one background worker
writes each record in its own transaction. Accounting failures are logged and swallowed: they never
fail a proxy request.
"""

import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from droutey import clock
from droutey.models import LocalKey, RequestLog, UsageCounter, UsagePeriod
from droutey.providers.base import Usage
from droutey.services.prices import estimate_cost, resolve_price

logger = logging.getLogger(__name__)

QUEUE_MAXSIZE: Final = 10_000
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

    def start(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run(), name="droutey-usage-worker")

    def submit(self, record: UsageRecord) -> None:
        try:
            self._queue.put_nowait(record)
        except asyncio.QueueFull:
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
            record = await self._queue.get()
            try:
                await _write_record(self._session_factory, record)
            except Exception:
                logger.exception(
                    "failed to write usage record",
                    extra={"request_id": str(record.id)},
                )
            finally:
                self._queue.task_done()
