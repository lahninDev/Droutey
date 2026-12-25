"""Unit tests for model price selection and cost estimation (T-205)."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from droutey.db.models import ModelPrice
from droutey.providers.base import Usage
from droutey.services.prices import CostEstimate, estimate_cost, select_price


def _price(
    pattern: str,
    *,
    input_per_mtok: str = "1",
    output_per_mtok: str = "2",
    cache_read_per_mtok: str | None = None,
    cache_write_per_mtok: str | None = None,
) -> ModelPrice:
    now = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    return ModelPrice(
        id=uuid.uuid4(),
        provider_id=uuid.uuid4(),
        model_pattern=pattern,
        input_per_mtok=Decimal(input_per_mtok),
        output_per_mtok=Decimal(output_per_mtok),
        cache_read_per_mtok=(Decimal(cache_read_per_mtok) if cache_read_per_mtok is not None else None),
        cache_write_per_mtok=(Decimal(cache_write_per_mtok) if cache_write_per_mtok is not None else None),
        created_at=now,
        updated_at=now,
    )


def test_exact_pattern_beats_glob() -> None:
    exact = _price("gpt-4")
    longer_glob = _price("g*p*t-*")
    assert len(longer_glob.model_pattern) > len(exact.model_pattern)
    assert select_price([longer_glob, exact], "gpt-4") is exact
    assert select_price([exact, longer_glob], "gpt-4") is exact


def test_longest_glob_wins_regardless_of_order() -> None:
    short = _price("claude-*")
    medium = _price("claude-sonnet-*")
    longest = _price("claude-sonnet-4-*")
    prices = [short, medium, longest]
    assert select_price(prices, "claude-sonnet-4-20250514") is longest
    assert select_price(list(reversed(prices)), "claude-sonnet-4-20250514") is longest


def test_equal_length_globs_tie_break_by_pattern_ascending() -> None:
    first = _price("*a*")
    second = _price("*b*")
    assert select_price([second, first], "ab") is first
    assert select_price([first, second], "ab") is first


def test_question_and_character_class_globs_match() -> None:
    question = _price("gpt-?")
    assert select_price([question], "gpt-4") is question

    bracket = _price("claude-[a-z]*")
    assert select_price([bracket], "claude-sonnet") is bracket


def test_select_price_returns_none_when_no_pattern_matches() -> None:
    assert select_price([], "gpt-4") is None
    assert select_price([_price("gpt-4")], "gpt-4o") is None
    assert select_price([_price("gpt-4-*")], "claude-3") is None


def test_estimate_cost_uses_rates_and_falls_back_for_cache() -> None:
    price = _price("model", input_per_mtok="3", output_per_mtok="15")
    usage = Usage(
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_read_tokens=1_000_000,
        cache_write_tokens=1_000_000,
        complete=True,
    )
    estimate = estimate_cost(price, usage)
    assert estimate == CostEstimate(amount=Decimal("24.000000"), complete=True)


def test_estimate_cost_uses_explicit_cache_rates() -> None:
    price = _price(
        "model",
        input_per_mtok="3",
        output_per_mtok="15",
        cache_read_per_mtok="0.3",
        cache_write_per_mtok="3.75",
    )
    usage = Usage(
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_read_tokens=1_000_000,
        cache_write_tokens=1_000_000,
        complete=True,
    )
    estimate = estimate_cost(price, usage)
    assert estimate == CostEstimate(amount=Decimal("22.050000"), complete=True)


def test_estimate_cost_rounds_half_up_to_six_decimals() -> None:
    price = _price("model", input_per_mtok="0.500000", output_per_mtok="0")
    usage = Usage(
        input_tokens=1,
        output_tokens=0,
        cache_read_tokens=0,
        cache_write_tokens=0,
        complete=True,
    )
    estimate = estimate_cost(price, usage)
    assert estimate.amount == Decimal("0.000001")
    assert str(estimate.amount) == "0.000001"
    assert estimate.complete is True


def test_estimate_cost_flags_none_token_counts_incomplete_and_treats_as_zero() -> None:
    price = _price("model", input_per_mtok="3", output_per_mtok="15")

    missing_output = estimate_cost(
        price,
        Usage(
            input_tokens=1_000_000,
            output_tokens=None,
            cache_read_tokens=0,
            cache_write_tokens=0,
            complete=True,
        ),
    )
    assert missing_output.amount == Decimal("3.000000")
    assert missing_output.complete is False

    missing_cache = estimate_cost(
        price,
        Usage(
            input_tokens=1_000_000,
            output_tokens=0,
            cache_read_tokens=None,
            cache_write_tokens=None,
            complete=True,
        ),
    )
    assert missing_cache.amount == Decimal("3.000000")
    assert missing_cache.complete is False

    empty = estimate_cost(price, Usage())
    assert empty.amount == Decimal("0.000000")
    assert empty.complete is False
