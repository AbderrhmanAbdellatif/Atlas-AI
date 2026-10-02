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
        """Validate against the declared domain, then encode per dialect.

        Validation happens **before** the dialect branch, so both engines
        accept and reject exactly the same inputs. Previously each dialect
        made its own decisions and they disagreed: `1.0000000000000000005`
        silently truncated on SQLite and rounded on PostgreSQL, and `NaN`
        raised on one while being stored on the other (P2-07). A numeric
        domain that depends on which engine you happen to be running is not
        a domain at all.

        The policy, stated once and enforced everywhere:

        * non-finite values (NaN, sNaN, +/-Infinity) are **rejected** - they
          are not prices, and no rounding makes them one;
        * more than 18 fractional digits is **rejected**, not rounded -
          silently discarding a caller's precision is how a wrong number
          becomes an authoritative one;
        * magnitudes needing more than 20 integer digits are **rejected**;
        * negative values are **rejected**: every column using this type
          holds a price or a volume, and the SQLite encoding below only
          orders non-negative values correctly;
        * a *signed* zero is accepted and canonicalised to ``+0`` by
          :meth:`validate`, because ``Decimal("-0") == 0`` is true and a
          number equal to zero is not a negative value.
        """
        if value is None:
            return None
        decimal_value = value if isinstance(value, Decimal) else Decimal(str(value))
        decimal_value = self.validate(decimal_value)

        if dialect.name != "sqlite":
            return decimal_value

        # SQLite has no arbitrary-precision numeric type, so the value is
        # stored as a zero-padded fixed-point string. At constant width,
        # lexicographic order equals numeric order for non-negative values,
        # which is what keeps CHECK (high >= low) meaningful here.
        with localcontext() as context:
            context.prec = DECIMAL_PRECISION + DECIMAL_SCALE
            quantized = decimal_value.quantize(_QUANTUM)
        return format(quantized, f"0{_TEXT_WIDTH}.{DECIMAL_SCALE}f")

    @staticmethod
    def validate(value: Decimal) -> Decimal:
        """The shared domain check. Raises ValueError with the reason.

        Returns the **canonical** form of an accepted value: identical for
        non-zero values, and sign-stripped for a zero. ``Decimal("-0")`` is
        equal to zero, so it is not caught by the negative check below, but
        ``format()`` still writes its minus sign - and in the zero-padded
        text encoding a ``-`` sorts before every digit, so the stored value
        compared *below* zero on SQLite and tripped ``CHECK (volume >= 0)``
        while PostgreSQL accepted the same candle (P2F-01). Canonicalising
        here, rather than in the SQLite branch, keeps the two engines
        agreeing on one value and covers callers that validate directly.
        """
        if not value.is_finite():
            raise ValueError(
                f"non-finite value {value} is not a price; "
                "NaN and Infinity are rejected"
            )
        if value < 0:
            raise ValueError(
                f"negative value {value} rejected: this type holds prices and "
                "volumes, and its SQLite encoding orders only non-negative values"
            )

        sign, digits, exponent = value.as_tuple()
        scale = -int(exponent) if isinstance(exponent, int) and exponent < 0 else 0
        if scale > DECIMAL_SCALE:
            # Rejected rather than rounded: the caller asked to store a
            # number this column cannot hold, and quietly changing it would
            # make the stored value disagree with the source.
            raise ValueError(
                f"value {value} has {scale} fractional digits; "
                f"NUMERIC({DECIMAL_PRECISION}, {DECIMAL_SCALE}) holds {DECIMAL_SCALE}"
            )
        integer_digits = max(len(digits) + int(exponent) if isinstance(exponent, int) else 0, 0)
        if integer_digits > _INTEGER_DIGITS:
            raise ValueError(
                f"value {value} needs {integer_digits} integer digits; "
                f"NUMERIC({DECIMAL_PRECISION}, {DECIMAL_SCALE}) holds {_INTEGER_DIGITS}"
            )
        if value.is_zero():
            # ``copy_abs`` drops the sign and keeps the exponent, so
            # Decimal("-0.0") becomes Decimal("0.0") - same number, same
            # scale, no minus sign to leak into the text encoding. The
            # domain checks above already ran, so an over-scaled zero such
            # as Decimal("-0E-30") is still rejected rather than smoothed.
            return value.copy_abs()
        return value

    def process_result_value(self, value: Any, dialect: Dialect) -> Decimal | None:
        if value is None:
            return None
        if isinstance(value, Decimal):
            return value
        return Decimal(str(value))


# A signed amount needs 21 integer digits once it is offset (below), plus the
# point and 18 fractional digits.
_SIGNED_OFFSET = Decimal(10) ** _INTEGER_DIGITS
_SIGNED_TEXT_WIDTH = (_INTEGER_DIGITS + 1) + 1 + DECIMAL_SCALE


class SignedExactDecimal(ExactDecimal):
    """An exact decimal that may be negative - a profit and loss, not a price.

    :class:`ExactDecimal` rejects negatives on purpose: it holds prices and
    volumes, and its zero-padded SQLite text only orders non-negative values
    (a ``-`` sorts before every digit, which is what P2F-01 was about). A
    realised PnL genuinely is signed, and storing it as a magnitude with the
    direction in another column would invite exactly the kind of "which sign
    convention is this?" bug that silently flips a backtest's conclusion.

    So the sign is kept and the ordering is fixed instead: on SQLite the
    value is stored **offset by 10^20**, zero-padded to a constant width. The
    stored string is therefore always non-negative, lexicographic order still
    equals numeric order across the whole signed range, and ``ORDER BY
    pnl_quote`` means what it says on both engines. PostgreSQL stores the
    real signed ``NUMERIC(38, 18)`` and needs none of this.
    """

    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> Any:
        if dialect.name == "sqlite":
            return dialect.type_descriptor(String(_SIGNED_TEXT_WIDTH))
        return dialect.type_descriptor(
            Numeric(DECIMAL_PRECISION, DECIMAL_SCALE, asdecimal=True)
        )

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        if value is None:
            return None
        decimal_value = value if isinstance(value, Decimal) else Decimal(str(value))
        decimal_value = self.validate_signed(decimal_value)
        if dialect.name != "sqlite":
            return decimal_value
        with localcontext() as context:
            context.prec = DECIMAL_PRECISION + DECIMAL_SCALE
            quantized = decimal_value.quantize(_QUANTUM)
            shifted = quantized + _SIGNED_OFFSET
        return format(shifted, f"0{_SIGNED_TEXT_WIDTH}.{DECIMAL_SCALE}f")

    @staticmethod
    def validate_signed(value: Decimal) -> Decimal:
        """The same domain as ExactDecimal, minus the sign restriction."""
        if not value.is_finite():
            raise ValueError(
                f"non-finite value {value} is not an amount; NaN and Infinity are rejected"
            )
        _sign, digits, exponent = value.as_tuple()
        scale = -int(exponent) if isinstance(exponent, int) and exponent < 0 else 0
        if scale > DECIMAL_SCALE:
            raise ValueError(
                f"value {value} has {scale} fractional digits; "
                f"NUMERIC({DECIMAL_PRECISION}, {DECIMAL_SCALE}) holds {DECIMAL_SCALE}"
            )
        integer_digits = max(len(digits) + int(exponent) if isinstance(exponent, int) else 0, 0)
        if integer_digits > _INTEGER_DIGITS:
            raise ValueError(
                f"value {value} needs {integer_digits} integer digits; "
                f"NUMERIC({DECIMAL_PRECISION}, {DECIMAL_SCALE}) holds {_INTEGER_DIGITS}"
            )
        # Signed zero, canonicalised for the same reason as in ExactDecimal:
        # one number must have one stored form.
        return value.copy_abs() if value.is_zero() else value

    def process_result_value(self, value: Any, dialect: Dialect) -> Decimal | None:
        if value is None:
            return None
        if isinstance(value, Decimal):
            return value
        with localcontext() as context:
            context.prec = DECIMAL_PRECISION + DECIMAL_SCALE
            return Decimal(str(value)) - _SIGNED_OFFSET


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    """created_at/updated_at maintained by the application in UTC."""

    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
