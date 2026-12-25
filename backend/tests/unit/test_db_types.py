"""SQLite column types: exact money and UTC datetimes (ADR-034)."""

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.dialects import postgresql, sqlite

from droutey.db.types import SqliteMoney, SqliteUtcDateTime, money, utc_datetime

SQLITE = sqlite.dialect()


@pytest.mark.parametrize(
    ("value", "micros"),
    [
        (Decimal("0"), 0),
        (Decimal("0.1"), 100_000),
        (Decimal("0.000001"), 1),
        (Decimal("0.0000005"), 1),  # NUMERIC(18,6) rounds ties away from zero
        (Decimal("-0.0000005"), -1),
        (Decimal("0.00000049"), 0),
        (Decimal("999999999999.999999"), 999_999_999_999_999_999),  # not representable as a float
        (7, 7_000_000),
        (None, None),
    ],
)
def test_money_is_stored_as_integer_micros(value: Decimal | int | None, micros: int | None) -> None:
    assert SqliteMoney().process_bind_param(value, SQLITE) == micros


@pytest.mark.parametrize("value", ["999999999999.999999", "0.000001", "0.300000", "0.000000"])
def test_money_round_trip_keeps_value_and_scale(value: str) -> None:
    column = SqliteMoney()
    assert (
        str(column.process_result_value(column.process_bind_param(Decimal(value), SQLITE), SQLITE)) == value
    )


def test_money_refuses_floats_and_out_of_range_values() -> None:
    column = SqliteMoney()
    with pytest.raises(TypeError):
        column.process_bind_param(0.1, SQLITE)
    with pytest.raises(TypeError):
        column.process_result_value(100000.0, SQLITE)
    for value in ("1000000000000", "999999999999.9999995", "NaN", "Infinity"):
        with pytest.raises(ValueError, match="out of range"):
            column.process_bind_param(Decimal(value), SQLITE)


def test_datetimes_are_converted_to_utc_and_come_back_aware() -> None:
    column = SqliteUtcDateTime()
    local = datetime(2026, 1, 1, 1, 30, tzinfo=timezone(timedelta(hours=2)))
    stored = column.process_bind_param(local, SQLITE)
    assert stored == datetime(2025, 12, 31, 23, 30)
    assert column.process_result_value(stored, SQLITE) == datetime(2025, 12, 31, 23, 30, tzinfo=UTC)
    with pytest.raises(ValueError, match="timezone-aware"):
        column.process_bind_param(datetime(2026, 1, 1), SQLITE)


def test_postgresql_types_are_unchanged() -> None:
    dialect = postgresql.dialect()
    assert money().compile(dialect=dialect) == "NUMERIC(18, 6)"
    assert utc_datetime().compile(dialect=dialect) == "TIMESTAMP WITH TIME ZONE"
