"""SignedExactDecimal: exactness and ordering for a value that may be negative.

Added in Phase 3 for realised PnL. The risk it carries is the one P2F-01 was
about - a text encoding whose lexicographic order stops matching numeric
order - so the ordering is asserted directly, on both engines (PostgreSQL in
``tests/integration/test_backtest_postgres.py``).
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import Column, Integer, MetaData, Table, select

from app.database.base import ExactDecimal, SignedExactDecimal

VALUES = [
    "-99999999999999999999.999999999999999999",
    "-1000.5",
    "-0.000000000000000001",
    "0",
    "0.000000000000000001",
    "1000.5",
    "99999999999999999999.999999999999999999",
]


@pytest.fixture
def signed_table(db_engine: None, test_settings: object) -> tuple[Table, object]:
    import app.database.session as session_module

    engine = session_module.get_engine(test_settings)  # type: ignore[arg-type]
    metadata = MetaData()
    table = Table(
        "signed_amounts",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("amount", SignedExactDecimal()),
    )
    metadata.create_all(engine)
    yield table, engine
    metadata.drop_all(engine)


@pytest.mark.parametrize("value", VALUES)
def test_a_signed_amount_round_trips_exactly(
    signed_table: tuple[Table, object], value: str
) -> None:
    table, engine = signed_table
    with engine.begin() as connection:  # type: ignore[union-attr]
        connection.execute(table.insert(), [{"id": 1, "amount": Decimal(value)}])
        stored = connection.execute(select(table.c.amount)).scalar_one()
    assert stored == Decimal(value)


def test_negative_amounts_are_accepted_where_prices_are_not() -> None:
    """The two types differ on exactly one thing, deliberately."""
    assert SignedExactDecimal.validate_signed(Decimal("-5")) == Decimal("-5")
    with pytest.raises(ValueError, match="negative value"):
        ExactDecimal.validate(Decimal("-5"))


def test_a_signed_zero_is_canonicalised_like_a_price() -> None:
    canonical = SignedExactDecimal.validate_signed(Decimal("-0"))
    assert canonical == 0
    assert canonical.as_tuple().sign == 0


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_amounts_are_rejected(value: str) -> None:
    with pytest.raises(ValueError, match="non-finite"):
        SignedExactDecimal.validate_signed(Decimal(value))


def test_excess_scale_is_rejected_not_rounded() -> None:
    with pytest.raises(ValueError, match="fractional digits"):
        SignedExactDecimal.validate_signed(Decimal("-1.0000000000000000005"))


def test_excess_magnitude_is_rejected() -> None:
    with pytest.raises(ValueError, match="integer digits"):
        SignedExactDecimal.validate_signed(Decimal("-1e30"))


def test_sql_ordering_matches_numeric_ordering(
    signed_table: tuple[Table, object],
) -> None:
    """The offset encoding exists for this; without it, -1 would sort last."""
    table, engine = signed_table
    rows = [{"id": index, "amount": Decimal(value)} for index, value in enumerate(VALUES)]
    with engine.begin() as connection:  # type: ignore[union-attr]
        connection.execute(table.insert(), rows)
        ordered = list(
            connection.execute(select(table.c.amount).order_by(table.c.amount)).scalars()
        )
    assert ordered == sorted(Decimal(value) for value in VALUES)


def test_sql_comparisons_against_zero_are_correct(
    signed_table: tuple[Table, object],
) -> None:
    table, engine = signed_table
    rows = [{"id": index, "amount": Decimal(value)} for index, value in enumerate(VALUES)]
    with engine.begin() as connection:  # type: ignore[union-attr]
        connection.execute(table.insert(), rows)
        losses = list(
            connection.execute(
                select(table.c.amount).where(table.c.amount < Decimal(0))
            ).scalars()
        )
        wins = list(
            connection.execute(
                select(table.c.amount).where(table.c.amount > Decimal(0))
            ).scalars()
        )
    assert len(losses) == 3
    assert len(wins) == 3
    assert all(value < 0 for value in losses)
    assert all(value > 0 for value in wins)


def test_a_stored_pnl_keeps_every_digit(signed_table: tuple[Table, object]) -> None:
    table, engine = signed_table
    precise = Decimal("-1234.567890123456789")
    with engine.begin() as connection:  # type: ignore[union-attr]
        connection.execute(table.insert(), [{"id": 1, "amount": precise}])
        stored = connection.execute(select(table.c.amount)).scalar_one()
    assert stored == precise
    assert str(stored) == "-1234.567890123456789000"
