"""Declarative base and shared column conventions."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, localcontext
from typing import Any

from sqlalchemy import DateTime, MetaData, Numeric, String, TypeDecorator
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Explicit naming convention so Alembic autogenerate produces stable,
# reversible migration names for indexes and constraints.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    """Timezone-aware UTC now. All timestamps in this system are UTC."""
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator[datetime]):
    """Timestamp column that is always timezone-aware UTC in Python.

    PostgreSQL round-trips ``timestamptz`` correctly, but SQLite (used by the
    local test suite) silently drops the offset and returns a naive datetime.
    Comparing a naive to an aware datetime raises at runtime, and this system
    compares timestamps constantly (data-freshness checks, chronological
    train/test splits), so the conversion is enforced in one place instead of
    at every call site.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if not isinstance(value, datetime):
            raise TypeError(f"expected datetime, got {type(value).__name__}")
        if value.tzinfo is None:
            raise ValueError("naive datetime rejected: all timestamps must be UTC-aware")
        return value.astimezone(UTC)

    def process_result_value(self, value: Any, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


# Money and quantities: 20 integer digits and 18 fractional ones. Wide enough
# for an asset priced at 1e-18 and one priced at 1e19.
DECIMAL_PRECISION = 38
DECIMAL_SCALE = 18
_INTEGER_DIGITS = DECIMAL_PRECISION - DECIMAL_SCALE
# 20 digits + '.' + 18 digits
_TEXT_WIDTH = _INTEGER_DIGITS + 1 + DECIMAL_SCALE
_QUANTUM = Decimal(1).scaleb(-DECIMAL_SCALE)


class ExactDecimal(TypeDecorator[Decimal]):
    """A decimal that keeps every digit on both engines this project runs on.

    PostgreSQL has ``NUMERIC(38, 18)`` and stores the value exactly. SQLite
    has no arbitrary-precision numeric type at all: SQLAlchemy round-trips
    ``Numeric`` through a C double there, so ``12345.6789`` comes back as
    ``12345.678900000000794535``. For a price series that is not a rounding
    nuisance, it is a corrupted input to every later calculation - and,
    worse, it would only corrupt the *test* database, hiding real decimal
    bugs behind a discrepancy nobody sees until production.

    So on SQLite the value is stored as a zero-padded fixed-point string.
    The padding is what makes it safe: with a constant width, lexicographic
    order equals numeric order for non-negative values, so the ``CHECK
    (high >= low)`` constraints still mean what they say. Every value this
    project stores in such a column - a price, a volume - is non-negative.
    """

    impl = Numeric(DECIMAL_PRECISION, DECIMAL_SCALE, asdecimal=True)
    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> Any:
        if dialect.name == "sqlite":
            return dialect.type_descriptor(String(_TEXT_WIDTH))
        return dialect.type_descriptor(
            Numeric(DECIMAL_PRECISION, DECIMAL_SCALE, asdecimal=True)
        )

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        decimal_value = value if isinstance(value, Decimal) else Decimal(str(value))
        if dialect.name != "sqlite":
            return decimal_value

        if decimal_value < 0:
            # The padded encoding only orders non-negative values correctly,
            # and nothing here is ever negative. Fail loudly rather than
            # store something that sorts wrongly.
            raise ValueError(
                "ExactDecimal stores non-negative values only; got "
                f"{decimal_value}"
            )
        # The default context has 28 digits of precision, which is narrower
        # than this type; widen it so large values quantize instead of
        # raising.
        with localcontext() as context:
            context.prec = DECIMAL_PRECISION + DECIMAL_SCALE
            quantized = decimal_value.quantize(_QUANTUM)
        text = format(quantized, f"0{_TEXT_WIDTH}.{DECIMAL_SCALE}f")
        if len(text) != _TEXT_WIDTH:
            raise ValueError(f"value {decimal_value} does not fit NUMERIC(38, 18)")
        return text

    def process_result_value(self, value: Any, dialect: Dialect) -> Decimal | None:
        if value is None:
            return None
        if isinstance(value, Decimal):
            return value
        return Decimal(str(value))


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    """created_at/updated_at maintained by the application in UTC."""

    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
