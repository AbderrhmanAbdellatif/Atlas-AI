"""Phase 3 on real PostgreSQL.

What SQLite cannot establish: that the migration builds the experiment
tables on the server, that the immutability **trigger** refuses an UPDATE or
a DELETE issued outside the ORM, that a signed PnL survives a real
``NUMERIC(38, 18)`` and still orders correctly, that the uniqueness rules are
the server's, that a failed write rolls back cleanly, and that a backtest run
against PostgreSQL produces the same numbers as the same run against SQLite.

    .venv/Scripts/python.exe scripts/local_postgres.py start
    ATLAS_TEST_DATABASE_URL=... pytest -m integration
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.backtest import repository
from app.backtest.config import BacktestConfig
from app.backtest.dataset import load_dataset
from app.backtest.engine import run_backtest
from app.backtest.service import run_experiment, run_walk_forward
from app.database.models import (
    Experiment,
    ExperimentStatus,
    SimulatedOrder,
    SimulatedTrade,
)
from app.evaluation.metrics import compute_metrics
from app.strategies.baselines import BuyAndHold, MovingAverageCrossover, NoTrade
from tests.phase3_helpers import (
    EXCHANGE,
    NOW,
    PRICES,
    START,
    SYMBOL,
    TIMEFRAME,
    dataset,
    seed_candles,
)

pytestmark = pytest.mark.integration

CONFIG = BacktestConfig(
    initial_capital=Decimal(1000),
    fee_bps=Decimal(10),
    slippage_bps=Decimal(5),
    min_order_quote=Decimal(1),
)
STRATEGY = MovingAverageCrossover(fast=2, slow=4)


def run(session: Session, **kwargs: object):
    options: dict[str, object] = {"config": CONFIG, "now": NOW}
    # A no-trade strategy for the data-quality cases: the verdict under test
    # is the dataset's, and a strategy with a warm-up would mask it.
    strategy = NoTrade() if kwargs.pop("strategy_override", False) else STRATEGY
    options.update(kwargs)
    return run_experiment(
        session,
        strategy,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        **options,  # type: ignore[arg-type]
    )


# --- schema, as the server built it --------------------------------------


def test_the_migration_creates_the_experiment_tables(pg_schema: Engine) -> None:
    tables = set(inspect(pg_schema).get_table_names())
    assert {"experiments", "simulated_orders", "simulated_trades"} <= tables


def test_amount_columns_are_numeric_not_float(pg_schema: Engine) -> None:
    inspector = inspect(pg_schema)
    for table, columns in (
        ("experiments", ("initial_capital", "fee_bps", "slippage_bps")),
        ("simulated_orders", ("fill_price", "quantity", "notional", "fee")),
        ("simulated_trades", ("entry_price", "pnl_quote", "return_fraction")),
    ):
        found = {c["name"]: str(c["type"]).upper() for c in inspector.get_columns(table)}
        for column in columns:
            assert "NUMERIC" in found[column], f"{table}.{column} is {found[column]}"
            assert "38" in found[column] and "18" in found[column]


def test_the_config_and_metrics_are_jsonb(pg_schema: Engine) -> None:
    columns = {
        c["name"]: str(c["type"]).upper()
        for c in inspect(pg_schema).get_columns("experiments")
    }
    assert columns["config"] == "JSONB"
    assert columns["metrics"] == "JSONB"


def test_the_immutability_triggers_exist_on_the_server(pg_schema: Engine) -> None:
    with pg_schema.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT event_object_table, event_manipulation "
                "FROM information_schema.triggers WHERE trigger_name LIKE '%_immutable'"
            )
        ).all()
    found = {(table, action) for table, action in rows}
    for table in ("experiments", "simulated_orders", "simulated_trades"):
        assert (table, "UPDATE") in found
        assert (table, "DELETE") in found


def test_the_order_constraint_forbids_a_same_bar_fill(pg_session: Session) -> None:
    """The look-ahead rule, enforced by the server rather than by Python."""
    seed_candles(pg_session)
    outcome = run(pg_session)
    pg_session.commit()
    stored = repository.load_experiment(pg_session, outcome.experiment_id)
    assert stored is not None

    with pytest.raises((IntegrityError, DBAPIError)):
        pg_session.execute(
            text(
                "INSERT INTO simulated_orders (experiment_id, sequence, side, status, "
                "signal_bar_open_time, execution_bar_open_time, quantity, notional, fee) "
                "VALUES (:experiment, 9999, 'buy', 'filled', "
                "'2026-01-01T05:00:00+00', '2026-01-01T05:00:00+00', 1, 1, 0)"
            ),
            {"experiment": stored.id},
        )
    pg_session.rollback()


# --- persistence ----------------------------------------------------------


def test_an_experiment_persists_with_its_orders_and_trades(pg_session: Session) -> None:
    seed_candles(pg_session)
    outcome = run(pg_session)
    pg_session.commit()
    pg_session.expire_all()

    stored = repository.load_experiment(pg_session, outcome.experiment_id)
    assert stored is not None
    assert stored.status == ExperimentStatus.COMPLETED
    assert stored.simulated is True
    assert stored.dataset_rows == len(PRICES)
    orders = repository.orders_of(pg_session, stored)
    trades = repository.trades_of(pg_session, stored)
    assert len(orders) == stored.orders_count > 0
    assert len(trades) == stored.trades_count > 0


def test_a_signed_pnl_survives_the_server_and_still_orders(pg_session: Session) -> None:
    seed_candles(pg_session)
    outcome = run(pg_session)
    pg_session.commit()
    stored = repository.load_experiment(pg_session, outcome.experiment_id)
    assert stored is not None

    trades = repository.trades_of(pg_session, stored)
    assert any(trade.pnl_quote < 0 for trade in trades), "expected at least one loss"

    ordered = list(
        pg_session.execute(
            select(SimulatedTrade.pnl_quote)
            .where(SimulatedTrade.experiment_id == stored.id)
            .order_by(SimulatedTrade.pnl_quote)
        ).scalars()
    )
    assert ordered == sorted(ordered)
    assert ordered[0] < 0


def test_the_metrics_round_trip_through_jsonb(pg_session: Session) -> None:
    seed_candles(pg_session)
    outcome = run(pg_session)
    pg_session.commit()
    pg_session.expire_all()

    stored = repository.load_experiment(pg_session, outcome.experiment_id)
    assert stored is not None and stored.metrics is not None
    assert outcome.metrics is not None
    assert Decimal(str(stored.metrics["total_return"])) == outcome.metrics.total_return
    assert "Not a prediction" in str(stored.metrics["disclaimer"])


def test_an_invalid_experiment_is_recorded_with_its_reason(pg_session: Session) -> None:
    seed_candles(pg_session, skip=(6,))
    outcome = run(pg_session)
    pg_session.commit()

    stored = repository.load_experiment(pg_session, outcome.experiment_id)
    assert stored is not None
    assert stored.status == ExperimentStatus.INVALID
    assert stored.invalid_reason == "missing_intervals"
    assert stored.metrics is None


# --- immutability, at the server -----------------------------------------


def test_a_raw_sql_update_is_refused_by_the_trigger(pg_session: Session) -> None:
    """Not the ORM guard: SQL issued directly, as an operator would."""
    seed_candles(pg_session)
    outcome = run(pg_session)
    pg_session.commit()

    with pytest.raises(DBAPIError, match="append-only"):
        pg_session.execute(
            text("UPDATE experiments SET status = 'failed' WHERE experiment_id = :id"),
            {"id": outcome.experiment_id},
        )
    pg_session.rollback()

    surviving = repository.load_experiment(pg_session, outcome.experiment_id)
    assert surviving is not None
    assert surviving.status == ExperimentStatus.COMPLETED


def test_a_raw_sql_delete_is_refused_by_the_trigger(pg_session: Session) -> None:
    seed_candles(pg_session)
    outcome = run(pg_session)
    pg_session.commit()

    with pytest.raises(DBAPIError, match="append-only"):
        pg_session.execute(
            text("DELETE FROM experiments WHERE experiment_id = :id"),
            {"id": outcome.experiment_id},
        )
    pg_session.rollback()
    assert repository.load_experiment(pg_session, outcome.experiment_id) is not None


@pytest.mark.parametrize("table", ["simulated_orders", "simulated_trades"])
def test_child_rows_are_immutable_at_the_server_too(
    pg_session: Session, table: str
) -> None:
    seed_candles(pg_session)
    outcome = run(pg_session)
    pg_session.commit()
    stored = repository.load_experiment(pg_session, outcome.experiment_id)
    assert stored is not None

    with pytest.raises(DBAPIError, match="append-only"):
        pg_session.execute(
            text(f"DELETE FROM {table} WHERE experiment_id = :id"), {"id": stored.id}
        )
    pg_session.rollback()


def test_a_refused_mutation_rolls_back_without_losing_the_experiment(
    pg_session: Session,
) -> None:
    seed_candles(pg_session)
    first = run(pg_session)
    pg_session.commit()

    with pytest.raises(DBAPIError):
        pg_session.execute(
            text("UPDATE experiments SET trades_count = 0 WHERE experiment_id = :id"),
            {"id": first.experiment_id},
        )
    pg_session.rollback()

    # The session is usable again and the row is untouched.
    second = run(pg_session)
    pg_session.commit()
    assert second.status is ExperimentStatus.COMPLETED
    assert pg_session.execute(select(Experiment)).scalars().all().__len__() == 2


# --- uniqueness -----------------------------------------------------------


def test_the_experiment_id_is_unique_at_the_server(pg_session: Session) -> None:
    seed_candles(pg_session)
    outcome = run(pg_session)
    pg_session.commit()
    stored = repository.load_experiment(pg_session, outcome.experiment_id)
    assert stored is not None

    duplicate = Experiment(
        experiment_id=outcome.experiment_id,
        strategy_name="x",
        strategy_version="1",
        engine="atlas-native-v1",
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        dataset_rows=0,
        initial_capital=Decimal(1),
        fee_bps=Decimal(0),
        slippage_bps=Decimal(0),
        config={},
        config_hash="x" * 64,
        status=ExperimentStatus.COMPLETED,
    )
    pg_session.add(duplicate)
    with pytest.raises(IntegrityError):
        pg_session.flush()
    pg_session.rollback()


def test_an_order_sequence_is_unique_within_an_experiment(pg_session: Session) -> None:
    seed_candles(pg_session)
    outcome = run(pg_session)
    pg_session.commit()
    stored = repository.load_experiment(pg_session, outcome.experiment_id)
    assert stored is not None
    existing = repository.orders_of(pg_session, stored)[0]

    pg_session.add(
        SimulatedOrder(
            experiment_id=stored.id,
            sequence=existing.sequence,
            side="buy",
            status="filled",
            signal_bar_open_time=existing.signal_bar_open_time,
            execution_bar_open_time=existing.execution_bar_open_time,
            quantity=Decimal(1),
            notional=Decimal(1),
            fee=Decimal(0),
        )
    )
    with pytest.raises(IntegrityError):
        pg_session.flush()
    pg_session.rollback()


def test_re_running_is_allowed_and_creates_a_second_row(pg_session: Session) -> None:
    """Immutability must not become "you may only run this once"."""
    seed_candles(pg_session)
    first = run(pg_session)
    second = run(pg_session)
    pg_session.commit()

    runs = repository.runs_of(
        pg_session,
        config_hash_value=first.config_hash or "",
        fingerprint=first.dataset_fingerprint or "",
    )
    assert len(runs) == 2
    assert runs[0].experiment_id != runs[1].experiment_id
    assert runs[0].metrics == runs[1].metrics
    assert first.metrics == second.metrics


# --- determinism across engines ------------------------------------------


def test_postgresql_and_sqlite_produce_the_same_backtest(pg_session: Session) -> None:
    """The engine's numbers must not depend on where the candles were stored."""
    seed_candles(pg_session)
    pg_session.commit()

    from_server = load_dataset(pg_session, EXCHANGE, SYMBOL, TIMEFRAME, now=NOW)
    in_memory = dataset(PRICES)
    assert from_server.identity.fingerprint == in_memory.identity.fingerprint

    server_run = run_backtest(from_server, STRATEGY, CONFIG)
    memory_run = run_backtest(in_memory, STRATEGY, CONFIG)

    assert server_run.orders == memory_run.orders
    assert server_run.trades == memory_run.trades
    assert server_run.final_equity == memory_run.final_equity
    assert compute_metrics(server_run, timeframe=TIMEFRAME) == compute_metrics(
        memory_run, timeframe=TIMEFRAME
    )


def test_a_walk_forward_records_every_window_on_the_server(pg_session: Session) -> None:
    seed_candles(pg_session)
    pg_session.commit()
    data = load_dataset(pg_session, EXCHANGE, SYMBOL, TIMEFRAME, now=NOW)

    windows = run_walk_forward(
        pg_session, STRATEGY, data, train=6, validation=2, test=2, config=CONFIG
    )
    pg_session.commit()

    assert len(windows) == 6
    stored = repository.list_experiments(pg_session, limit=100)
    assert len(stored) == 18
    assert {row.split_role for row in stored} == {"train", "validation", "test"}
    assert all(row.dataset_parent_fingerprint == data.identity.fingerprint for row in stored)


def test_the_benchmark_runs_against_server_data_too(pg_session: Session) -> None:
    seed_candles(pg_session)
    outcome = run(pg_session)
    baseline = run_experiment(
        pg_session,
        BuyAndHold(),
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=CONFIG,
        now=NOW,
    )
    pg_session.commit()

    assert outcome.metrics is not None and baseline.metrics is not None
    assert outcome.metrics.benchmark_return == baseline.metrics.total_return


def test_an_experiment_id_is_a_uuid(pg_session: Session) -> None:
    seed_candles(pg_session)
    outcome = run(pg_session)
    pg_session.commit()
    assert uuid.UUID(outcome.experiment_id).version == 4


# --- P3-01..P3-04 on the server ------------------------------------------


def test_p3_03_the_server_refuses_a_fill_before_the_signal_closed(
    pg_session: Session,
) -> None:
    """The new constraint, not the old open-time one.

    ``execution_bar_open_time > signal_bar_open_time`` passes here - the
    execution bar does open later - and the row is still refused, which is
    the whole point of storing the signal bar's close time.
    """
    seed_candles(pg_session)
    outcome = run(pg_session)
    pg_session.commit()
    stored = repository.load_experiment(pg_session, outcome.experiment_id)
    assert stored is not None

    with pytest.raises((IntegrityError, DBAPIError)):
        pg_session.execute(
            text(
                "INSERT INTO simulated_orders (experiment_id, sequence, side, status, "
                "signal_bar_open_time, signal_bar_close_time, execution_bar_open_time, "
                "quantity, notional, fee) VALUES (:experiment, 9001, 'buy', 'filled', "
                "'2026-01-01T00:00:00+00', '2026-01-01T02:00:00+00', "
                "'2026-01-01T01:00:00+00', 1, 1, 0)"
            ),
            {"experiment": stored.id},
        )
    pg_session.rollback()


def test_p3_03_every_stored_order_carries_a_consistent_signal_close(
    pg_session: Session,
) -> None:
    seed_candles(pg_session)
    outcome = run(pg_session)
    pg_session.commit()
    stored = repository.load_experiment(pg_session, outcome.experiment_id)
    assert stored is not None

    orders = repository.orders_of(pg_session, stored)
    assert orders
    for order in orders:
        assert order.signal_bar_close_time > order.signal_bar_open_time
        if order.execution_bar_open_time is not None:
            assert order.execution_bar_open_time >= order.signal_bar_close_time


def test_p3_03_a_stretched_candle_on_the_server_invalidates_the_run(
    pg_session: Session,
) -> None:
    from sqlalchemy import update

    from app.database.models import OhlcvCandle

    seed_candles(pg_session)
    pg_session.execute(
        update(OhlcvCandle)
        .where(OhlcvCandle.open_time == START)
        .values(close_time=START + timedelta(hours=2))
    )
    pg_session.flush()

    outcome = run(pg_session)
    pg_session.commit()
    assert outcome.status is ExperimentStatus.INVALID
    assert outcome.invalid_reason == "inconsistent_candle_duration"


@pytest.mark.parametrize("position", ["first", "last"])
def test_p3_04_a_terminal_rejected_issue_invalidates_on_the_server(
    pg_session: Session, position: str
) -> None:
    """conflict_first / conflict_last, against real PostgreSQL."""
    from app.backtest.dataset import DataQualityPolicy
    from app.collectors.repository import record_issues
    from app.collectors.validation import QualityIssue
    from app.database.models import DataQualityKind, DataQualitySeverity

    index = 0 if position == "first" else 4
    seed_candles(pg_session, PRICES[:5], skip=(index,))
    record_issues(
        pg_session,
        EXCHANGE,
        SYMBOL,
        TIMEFRAME,
        [
            QualityIssue(
                kind=DataQualityKind.DUPLICATE_CANDLE,
                severity=DataQualitySeverity.REJECTED,
                open_time=START + index * timedelta(hours=1),
                detail="conflicting duplicate rejected by the collector",
                context={},
            )
        ],
    )
    pg_session.flush()

    outcome = run(
        pg_session,
        strategy_override=True,
        policy=DataQualityPolicy(max_missing_fraction=Decimal(1)),
        start=START,
        end=START + 4 * timedelta(hours=1),
    )
    pg_session.commit()

    assert outcome.status is ExperimentStatus.INVALID
    assert outcome.invalid_reason == "rejected_quality_issue"


def test_p3_02_a_short_walk_forward_window_is_invalid_on_the_server(
    pg_session: Session,
) -> None:
    seed_candles(pg_session)
    pg_session.commit()
    data = load_dataset(pg_session, EXCHANGE, SYMBOL, TIMEFRAME, now=NOW)

    windows = run_walk_forward(
        pg_session,
        MovingAverageCrossover(fast=1, slow=5),
        data,
        train=3,
        validation=3,
        test=3,
        config=CONFIG,
    )
    pg_session.commit()

    outcomes = [outcome for window in windows for outcome in window.outcomes]
    assert outcomes
    assert all(outcome.status is ExperimentStatus.INVALID for outcome in outcomes)
    stored = repository.list_experiments(pg_session, limit=100)
    assert {row.invalid_reason for row in stored} == {"insufficient_warmup"}
