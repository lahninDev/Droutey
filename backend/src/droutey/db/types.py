"""Column types that behave the same on PostgreSQL and SQLite (ADR-034).

Each factory returns the PostgreSQL type unchanged with a SQLite variant attached, so PostgreSQL DDL,
binds and results do not go through any code in this module.
"""

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Final
from uuid import UUID as PyUUID

from sqlalchemy import JSON, BigInteger, ColumnElement, DateTime, Dialect, Numeric, Text, TypeDecorator, Uuid
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.compiler import SQLCompiler

MONEY_SCALE: Final = 6
MONEY_PRECISION: Final = 18
_MONEY_QUANTUM: Final = Decimal(1).scaleb(-MONEY_SCALE)
_MAX_MICROS: Final = 10**MONEY_PRECISION - 1


class SqliteMoney(TypeDecorator[Decimal]):
    """USD stored as a 64-bit integer count of micro-units (0.000001).

    SQLite has no exact decimal type. Integers keep storage, ``SUM``, ``+`` and comparisons exact.
    Rounding and range match ``NUMERIC(18,6)``. Floats are refused in both directions.
    """

    impl = BigInteger
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> int | None:
        if value is None:
            return None
        if not isinstance(value, (Decimal, int)):
            raise TypeError("money values must be Decimal, never float")
        amount = Decimal(value)
        if not amount.is_finite() or abs(amount) > _MAX_MICROS:
            raise ValueError("money value out of range")
        micros = int(amount.quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_UP).scaleb(MONEY_SCALE))
        if abs(micros) > _MAX_MICROS:
            raise ValueError("money value out of range")
        return micros

    def process_result_value(self, value: Any, dialect: Dialect) -> Decimal | None:
        if value is None:
            return None
        if not isinstance(value, int):
            raise TypeError("stored money value is not an integer")
        return Decimal(value).scaleb(-MONEY_SCALE)


class SqliteUtcDateTime(TypeDecorator[datetime]):
    """Aware datetimes stored as fixed-width UTC text, which sorts chronologically."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("datetimes must be timezone-aware")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


def money() -> Numeric[Decimal]:
    return Numeric(MONEY_PRECISION, MONEY_SCALE).with_variant(SqliteMoney(), "sqlite")


def utc_datetime() -> DateTime:
    return DateTime(timezone=True).with_variant(SqliteUtcDateTime(), "sqlite")


def uuid_type() -> UUID[PyUUID]:
    # CHAR(32) on SQLite: a column declared UUID there has numeric affinity and corrupts all-digit ids.
    return UUID(as_uuid=True).with_variant(Uuid(), "sqlite")


def text_list() -> ARRAY[str]:
    return ARRAY(Text).with_variant(JSON(), "sqlite")


def json_document() -> JSONB:
    return JSONB().with_variant(JSON(), "sqlite")


class EmptyDefault(ColumnElement[Any]):
    """Server default for an empty collection: ``postgresql`` as given, ``sqlite`` as JSON text."""

    inherit_cache = False

    def __init__(self, *, postgresql: str, sqlite: str) -> None:
        self.postgresql = postgresql
        self.sqlite = sqlite


@compiles(EmptyDefault)
def _compile_empty_default(element: EmptyDefault, compiler: SQLCompiler, **_: Any) -> str:
    return element.sqlite if compiler.dialect.name == "sqlite" else element.postgresql
