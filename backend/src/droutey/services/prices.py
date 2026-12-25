"""Model prices, resolution and cost estimation (docs/ARCHITECTURE.md §5, docs/API.md §3.6).

Services never commit; routes own transactions.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from fnmatch import fnmatchcase
from typing import Final
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from droutey import clock
from droutey.db.models import ModelPrice
from droutey.db.queries import prices as price_queries
from droutey.db.queries.providers import provider_exists
from droutey.errors import DrouteyError, ErrorCode
from droutey.errors.prices import PRICE_NOT_FOUND, PRICE_PATTERN_TAKEN
from droutey.errors.providers import PROVIDER_NOT_FOUND
from droutey.providers.base import Usage

_MONEY_QUANTUM: Final[Decimal] = Decimal("0.000001")
_MILLION: Final[Decimal] = Decimal("1_000_000")
_WILDCARD_CHARS: Final[tuple[str, ...]] = ("*", "?", "[")


class _Unset:
    """Marker type for omitted PATCH fields."""

    __slots__ = ()


UNSET: Final[_Unset] = _Unset()


@dataclass(frozen=True, slots=True)
class CostEstimate:
    amount: Decimal
    complete: bool


def select_price(prices: Iterable[ModelPrice], model: str) -> ModelPrice | None:
    """Pick a model's price: exact pattern wins, else the longest matching wildcard pattern.

    Wildcard patterns are those containing ``*``, ``?`` or ``[``; matches use ``fnmatchcase``.
    Ties on pattern length are broken by pattern string ascending.
    """
    exact: ModelPrice | None = None
    wildcard: ModelPrice | None = None
    wildcard_key: tuple[int, str] | None = None
    for price in prices:
        pattern = price.model_pattern
        if pattern == model:
            if exact is None:
                exact = price
            continue
        if not any(char in pattern for char in _WILDCARD_CHARS):
            continue
        if not fnmatchcase(model, pattern):
            continue
        key = (-len(pattern), pattern)
        if wildcard_key is None or key < wildcard_key:
            wildcard_key = key
            wildcard = price
    return exact if exact is not None else wildcard


def _token_count(value: int | None) -> tuple[int, bool]:
    if value is None:
        return 0, False
    return value, True


def estimate_cost(price: ModelPrice, usage: Usage) -> CostEstimate:
    """Estimate USD cost for ``usage``; None token counts count as 0 and set ``complete=False``."""
    input_tokens, input_reported = _token_count(usage.input_tokens)
    output_tokens, output_reported = _token_count(usage.output_tokens)
    cache_read_tokens, cache_read_reported = _token_count(usage.cache_read_tokens)
    cache_write_tokens, cache_write_reported = _token_count(usage.cache_write_tokens)

    input_rate = price.input_per_mtok
    output_rate = price.output_per_mtok
    cache_read_rate = price.cache_read_per_mtok if price.cache_read_per_mtok is not None else input_rate
    cache_write_rate = price.cache_write_per_mtok if price.cache_write_per_mtok is not None else input_rate

    raw_cost = (
        Decimal(input_tokens) * input_rate
        + Decimal(output_tokens) * output_rate
        + Decimal(cache_read_tokens) * cache_read_rate
        + Decimal(cache_write_tokens) * cache_write_rate
    ) / _MILLION
    amount = raw_cost.quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_UP)
    complete = input_reported and output_reported and cache_read_reported and cache_write_reported
    return CostEstimate(amount=amount, complete=complete)


def _money(value: Decimal) -> Decimal:
    return value.quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_UP)


async def _require_provider(session: AsyncSession, provider_id: UUID) -> None:
    if not await provider_exists(session, provider_id):
        raise PROVIDER_NOT_FOUND()


async def _require_price(session: AsyncSession, price_id: UUID) -> ModelPrice:
    price = await price_queries.get_price(session, price_id)
    if price is None:
        raise PRICE_NOT_FOUND()
    return price


async def _ensure_pattern_unique(
    session: AsyncSession,
    provider_id: UUID,
    model_pattern: str,
    *,
    exclude_price_id: UUID | None = None,
) -> None:
    if await price_queries.price_pattern_in_use(
        session, provider_id, model_pattern, exclude_id=exclude_price_id
    ):
        raise PRICE_PATTERN_TAKEN()


async def list_prices(session: AsyncSession, provider_id: UUID) -> list[ModelPrice]:
    await _require_provider(session, provider_id)
    return await price_queries.list_prices(session, provider_id)


async def create_price(
    session: AsyncSession,
    provider_id: UUID,
    *,
    model_pattern: str,
    input_per_mtok: Decimal,
    output_per_mtok: Decimal,
    cache_read_per_mtok: Decimal | None = None,
    cache_write_per_mtok: Decimal | None = None,
) -> ModelPrice:
    await _require_provider(session, provider_id)
    await _ensure_pattern_unique(session, provider_id, model_pattern)
    now = clock.utcnow()
    price = ModelPrice(
        provider_id=provider_id,
        model_pattern=model_pattern,
        input_per_mtok=_money(input_per_mtok),
        output_per_mtok=_money(output_per_mtok),
        cache_read_per_mtok=_money(cache_read_per_mtok) if cache_read_per_mtok is not None else None,
        cache_write_per_mtok=(_money(cache_write_per_mtok) if cache_write_per_mtok is not None else None),
        created_at=now,
        updated_at=now,
    )
    session.add(price)
    try:
        await session.flush()
    except IntegrityError:
        # Another request saved the pattern or deleted the provider after the checks above.
        await session.rollback()
        await _require_provider(session, provider_id)
        raise PRICE_PATTERN_TAKEN() from None
    return price


async def update_price(
    session: AsyncSession,
    price_id: UUID,
    *,
    model_pattern: str | _Unset | None = UNSET,
    input_per_mtok: Decimal | _Unset | None = UNSET,
    output_per_mtok: Decimal | _Unset | None = UNSET,
    cache_read_per_mtok: Decimal | _Unset | None = UNSET,
    cache_write_per_mtok: Decimal | _Unset | None = UNSET,
) -> ModelPrice:
    price = await _require_price(session, price_id)
    changed = False

    if not isinstance(model_pattern, _Unset):
        if model_pattern is None:
            raise DrouteyError(ErrorCode.VALIDATION_ERROR, "model_pattern cannot be null.")
        await _ensure_pattern_unique(session, price.provider_id, model_pattern, exclude_price_id=price.id)
        price.model_pattern = model_pattern
        changed = True

    if not isinstance(input_per_mtok, _Unset):
        if input_per_mtok is None:
            raise DrouteyError(ErrorCode.VALIDATION_ERROR, "input_per_mtok cannot be null.")
        price.input_per_mtok = _money(input_per_mtok)
        changed = True

    if not isinstance(output_per_mtok, _Unset):
        if output_per_mtok is None:
            raise DrouteyError(ErrorCode.VALIDATION_ERROR, "output_per_mtok cannot be null.")
        price.output_per_mtok = _money(output_per_mtok)
        changed = True

    if not isinstance(cache_read_per_mtok, _Unset):
        price.cache_read_per_mtok = _money(cache_read_per_mtok) if cache_read_per_mtok is not None else None
        changed = True

    if not isinstance(cache_write_per_mtok, _Unset):
        price.cache_write_per_mtok = (
            _money(cache_write_per_mtok) if cache_write_per_mtok is not None else None
        )
        changed = True

    if changed:
        price.updated_at = clock.utcnow()
        try:
            await session.flush()
        except IntegrityError:
            raise PRICE_PATTERN_TAKEN() from None
        except StaleDataError:
            raise PRICE_NOT_FOUND() from None  # deleted by another request after it was loaded
    return price


async def delete_price(session: AsyncSession, price_id: UUID) -> None:
    price = await _require_price(session, price_id)
    await session.delete(price)
    await session.flush()


async def resolve_price(session: AsyncSession, provider_id: UUID, model: str) -> ModelPrice | None:
    """Resolve a model against one provider's prices in a single query."""
    return select_price(await price_queries.list_prices(session, provider_id), model)


async def resolve_provider_price(session: AsyncSession, provider_id: UUID, model: str) -> ModelPrice | None:
    """Admin helper: require the provider to exist, then resolve its price."""
    await _require_provider(session, provider_id)
    return await resolve_price(session, provider_id, model)
