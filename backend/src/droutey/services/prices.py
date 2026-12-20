"""Model prices, resolution and cost estimation (docs/ARCHITECTURE.md §5, docs/API.md §3.6).

Services never commit; routes own transactions.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from fnmatch import fnmatchcase
from typing import Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from droutey import clock
from droutey.errors import DrouteyError, ErrorCode
from droutey.models import ModelPrice, Provider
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
    exists = await session.scalar(select(Provider.id).where(Provider.id == provider_id))
    if exists is None:
        raise DrouteyError(ErrorCode.NOT_FOUND, "Provider not found.")


async def _require_price(session: AsyncSession, price_id: UUID) -> ModelPrice:
    price = await session.get(ModelPrice, price_id)
    if price is None:
        raise DrouteyError(ErrorCode.NOT_FOUND, "Price not found.")
    return price


async def _ensure_pattern_unique(
    session: AsyncSession,
    provider_id: UUID,
    model_pattern: str,
    *,
    exclude_price_id: UUID | None = None,
) -> None:
    statement = select(ModelPrice.id).where(
        ModelPrice.provider_id == provider_id,
        ModelPrice.model_pattern == model_pattern,
    )
    if exclude_price_id is not None:
        statement = statement.where(ModelPrice.id != exclude_price_id)
    if await session.scalar(statement.limit(1)) is not None:
        raise DrouteyError(
            ErrorCode.CONFLICT,
            "A price for this model pattern already exists for this provider.",
        )


async def list_prices(session: AsyncSession, provider_id: UUID) -> list[ModelPrice]:
    await _require_provider(session, provider_id)
    result = await session.scalars(
        select(ModelPrice).where(ModelPrice.provider_id == provider_id).order_by(ModelPrice.model_pattern)
    )
    return list(result.all())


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
    await session.flush()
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
        await session.flush()
    return price


async def delete_price(session: AsyncSession, price_id: UUID) -> None:
    price = await _require_price(session, price_id)
    await session.delete(price)
    await session.flush()


async def resolve_price(session: AsyncSession, provider_id: UUID, model: str) -> ModelPrice | None:
    """Resolve a model against one provider's prices in a single query."""
    result = await session.scalars(
        select(ModelPrice).where(ModelPrice.provider_id == provider_id).order_by(ModelPrice.model_pattern)
    )
    return select_price(result.all(), model)


async def resolve_provider_price(session: AsyncSession, provider_id: UUID, model: str) -> ModelPrice | None:
    """Admin helper: require the provider to exist, then resolve its price."""
    await _require_provider(session, provider_id)
    return await resolve_price(session, provider_id, model)
