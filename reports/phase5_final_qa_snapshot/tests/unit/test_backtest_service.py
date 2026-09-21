"""The service layer: load, run, benchmark, measure, persist - and immutability.

Runs against the SQLite test database. The PostgreSQL half (the trigger, the
server's own NUMERIC, rollback) is in
``tests/integration/test_backtest_postgres.py``; SQLite cannot establish
those.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.backtest import repository
from app.backtest.config import BacktestConfig, config_hash
from app.backtest.dataset import DataQualityPolicy
from app.backtest.engine import ATLAS_NATIVE_ENGINE
from app.backtest.service import (
    benchmark_return,
    config_from_settings,
    policy_from_settings,
    run_experiment,
    run_walk_forward,
)
from app.config import Settings
from app.database.models import (
    Experiment,
    ExperimentStatus,
    ImmutableExperimentError,
    SimulatedOrder,
    SimulatedTrade,
)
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

CONFIG = BacktestConfig(
    initial_capital=Decimal(1000),
    fee_bps=Decimal(10),
    slippage_bps=Decimal(5),
    min_order_quote=Decimal(1),
)


def run(session: Session, strategy: object = None, **kwargs: object):
    options: dict[str, object] = {"config": CONFIG, "now": NOW}
    options.update(kwargs)
    return run_experiment(
        session,
        strategy or MovingAverageCrossover(fast=2, slow=4),  # type: ignore[arg-type]
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        **options,  # type: ignore[arg-type]
    )


# --- the happy path -------------------------------------------------------


def test_a_completed_experiment_is_persisted_with_its_orders_and_trades(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    outcome = run(db_session)
    db_session.commit()

    assert outcome.status is ExperimentStatus.COMPLETED
    assert outcome.metrics is not None

    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None
    assert stored.engine == ATLAS_NATIVE_ENGINE
    assert stored.strategy_name == "sma_crossover"
    assert stored.strategy_parameters == {"fast": 2, "slow": 4}
    assert stored.simulated is True
    assert stored.status == ExperimentStatus.COMPLETED
    assert stored.dataset_rows == len(PRICES)
    assert stored.dataset_fingerprint == dataset().identity.fingerprint
    assert stored.period_start == START
    assert stored.metrics is not None
    assert stored.orders_count == len(repository.orders_of(db_session, stored))
    assert stored.trades_count == len(repository.trades_of(db_session, stored))


def test_stored_orders_prove_the_fill_came_after_the_signal(db_session: Session) -> None:
    seed_candles(db_session)
    outcome = run(db_session)
    db_session.commit()

    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None
    orders = repository.orders_of(db_session, stored)
    assert orders
    for order in orders:
        if order.execution_bar_open_time is not None:
            assert order.execution_bar_open_time > order.signal_bar_open_time


def test_the_benchmark_is_recorded_for_a_strategy_but_not_for_itself(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    strategy_outcome = run(db_session)
    baseline_outcome = run(db_session, BuyAndHold())
    db_session.commit()

    assert strategy_outcome.metrics is not None
    assert strategy_outcome.metrics.benchmark_return is not None
    # Buy-and-hold *is* the benchmark; comparing it with itself would be noise.
    assert baseline_outcome.metrics is not None
    assert baseline_outcome.metrics.benchmark_return is None


def test_the_benchmark_pays_the_same_fees_as_the_strategy() -> None:
    data = dataset()
    free = benchmark_return(data, BacktestConfig(fee_bps=Decimal(0), slippage_bps=Decimal(0)))
    charged = benchmark_return(data, BacktestConfig(fee_bps=Decimal(100), slippage_bps=Decimal(0)))
    assert free is not None and charged is not None
    assert charged < free


def test_a_no_trade_run_is_completed_with_a_flat_result(db_session: Session) -> None:
    seed_candles(db_session)
    outcome = run(db_session, NoTrade())
    db_session.commit()

    assert outcome.status is ExperimentStatus.COMPLETED
    assert outcome.metrics is not None
    assert outcome.metrics.total_return == 0
    assert outcome.metrics.trades == 0
    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None and stored.orders_count == 0


# --- the invalid path -----------------------------------------------------


def test_a_gap_makes_the_experiment_invalid_and_still_recorded(
    db_session: Session,
) -> None:
    seed_candles(db_session, skip=(7,))
    outcome = run(db_session)
    db_session.commit()

    assert outcome.status is ExperimentStatus.INVALID
    assert outcome.invalid_reason == "missing_intervals"
    assert outcome.metrics is None

    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None
    assert stored.status == ExperimentStatus.INVALID
    assert stored.invalid_reason == "missing_intervals"
    assert stored.metrics is None
    assert stored.dataset_rows == 0
    assert "never filled" in (stored.invalid_detail or "")
    # And nothing was simulated on the broken series.
    assert repository.orders_of(db_session, stored) == []


def test_an_empty_store_is_invalid_not_a_zero_return(db_session: Session) -> None:
    outcome = run(db_session)
    db_session.commit()
    assert outcome.status is ExperimentStatus.INVALID
    assert outcome.invalid_reason == "insufficient_data"


def test_a_stale_series_is_invalid(db_session: Session) -> None:
    seed_candles(db_session)
    outcome = run(db_session, now=START + timedelta(days=400))
    db_session.commit()
    assert outcome.status is ExperimentStatus.INVALID
    assert outcome.invalid_reason == "stale_series"


def test_a_tolerated_gap_records_the_warning_on_the_experiment(
    db_session: Session,
) -> None:
    seed_candles(db_session, skip=(7,))
    outcome = run(
        db_session, policy=DataQualityPolicy(max_missing_fraction=Decimal("0.1"))
    )
    db_session.commit()

    assert outcome.status is ExperimentStatus.COMPLETED
    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None
    warnings = (stored.data_quality_warnings or {}).get("warnings", [])
    assert any("missing_interval" in warning for warning in warnings)


def test_a_failing_engine_is_recorded_as_failed(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash must still leave a terminal record, as in Phase 2."""
    seed_candles(db_session)

    def explode(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("simulated engine failure")

    monkeypatch.setattr("app.backtest.service.run_backtest", explode)
    outcome = run(db_session)
    db_session.commit()

    assert outcome.status is ExperimentStatus.FAILED
    assert outcome.invalid_reason == "internal_error"
    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None and stored.status == ExperimentStatus.FAILED
    # The message of the original exception is not echoed - only its type.
    assert "simulated engine failure" not in (stored.invalid_detail or "")


# --- reproducibility and immutability ------------------------------------


def test_re_running_creates_a_second_row_with_the_same_hashes(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    first = run(db_session)
    second = run(db_session)
    db_session.commit()

    assert first.experiment_id != second.experiment_id
    assert first.config_hash == second.config_hash
    assert first.dataset_fingerprint == second.dataset_fingerprint
    assert first.metrics == second.metrics

    runs = repository.runs_of(
        db_session,
        config_hash_value=first.config_hash or "",
        fingerprint=first.dataset_fingerprint or "",
    )
    assert len(runs) == 2
    assert runs[0].metrics == runs[1].metrics


def test_the_config_hash_changes_with_a_parameter() -> None:
    identity = {"name": "s", "version": "1", "parameters": {"fast": 2}}
    other = {"name": "s", "version": "1", "parameters": {"fast": 3}}
    assert config_hash(CONFIG, identity) != config_hash(CONFIG, other)


def test_the_config_hash_changes_with_a_fee() -> None:
    identity = {"name": "s", "version": "1", "parameters": {}}
    dearer = BacktestConfig(
        initial_capital=Decimal(1000), fee_bps=Decimal(20), slippage_bps=Decimal(5)
    )
    assert config_hash(CONFIG, identity) != config_hash(dearer, identity)


def test_the_config_hash_ignores_key_order() -> None:
    first = {"name": "s", "version": "1", "parameters": {"a": 1, "b": 2}}
    second = {"version": "1", "name": "s", "parameters": {"b": 2, "a": 1}}
    assert config_hash(CONFIG, first) == config_hash(CONFIG, second)


def test_a_stored_config_replays_to_the_same_config(db_session: Session) -> None:
    seed_candles(db_session)
    outcome = run(db_session)
    db_session.commit()

    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None
    assert BacktestConfig.from_canonical(dict(stored.config)) == CONFIG


def test_an_experiment_cannot_be_updated(db_session: Session) -> None:
    seed_candles(db_session)
    outcome = run(db_session)
    db_session.commit()

    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None
    stored.status = ExperimentStatus.INVALID
    with pytest.raises(ImmutableExperimentError):
        db_session.flush()
    db_session.rollback()


def test_an_experiment_cannot_be_deleted(db_session: Session) -> None:
    seed_candles(db_session)
    outcome = run(db_session)
    db_session.commit()

    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None
    db_session.delete(stored)
    with pytest.raises(ImmutableExperimentError):
        db_session.flush()
    db_session.rollback()


@pytest.mark.parametrize("model", [SimulatedOrder, SimulatedTrade])
def test_child_rows_cannot_be_deleted_either(
    db_session: Session, model: type
) -> None:
    seed_candles(db_session)
    outcome = run(db_session)
    db_session.commit()

    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None
    rows = (
        repository.orders_of(db_session, stored)
        if model is SimulatedOrder
        else repository.trades_of(db_session, stored)
    )
    assert rows
    db_session.delete(rows[0])
    with pytest.raises(ImmutableExperimentError):
        db_session.flush()
    db_session.rollback()


# --- listing and walk-forward --------------------------------------------


def test_experiments_can_be_listed_newest_first(db_session: Session) -> None:
    seed_candles(db_session)
    run(db_session)
    run(db_session, BuyAndHold())
    db_session.commit()

    listed = repository.list_experiments(db_session)
    assert len(listed) == 2
    assert {e.strategy_name for e in listed} == {"sma_crossover", "buy_and_hold"}
    assert repository.list_experiments(db_session, strategy_name="buy_and_hold")[
        0
    ].strategy_name == "buy_and_hold"


def test_walk_forward_records_one_experiment_per_window_and_role(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    data = dataset()
    windows = run_walk_forward(
        db_session,
        MovingAverageCrossover(fast=2, slow=4),
        data,
        train=6,
        validation=2,
        test=2,
        config=CONFIG,
    )
    db_session.commit()

    assert len(windows) == 6
    stored = repository.list_experiments(db_session, limit=100)
    assert len(stored) == 6 * 3
    assert {e.split_role for e in stored} == {"train", "validation", "test"}
    assert {e.split_index for e in stored} == set(range(6))
    # Every window records the parent series it was cut from.
    assert {e.dataset_parent_fingerprint for e in stored} == {
        data.identity.fingerprint
    }


def test_walk_forward_can_record_only_the_out_of_sample_windows(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    windows = run_walk_forward(
        db_session,
        MovingAverageCrossover(fast=2, slow=4),
        dataset(),
        train=6,
        validation=2,
        test=2,
        config=CONFIG,
        roles=("test",),
    )
    db_session.commit()

    assert all(len(window.outcomes) == 1 for window in windows)
    stored = repository.list_experiments(db_session, limit=100)
    assert {e.split_role for e in stored} == {"test"}


# --- configuration --------------------------------------------------------


def test_the_config_and_policy_come_from_settings() -> None:
    settings = Settings(
        _env_file=None,
        backtest_initial_capital=Decimal(555),
        backtest_fee_bps=Decimal(7),
        backtest_slippage_bps=Decimal(3),
        backtest_max_missing_fraction=Decimal("0.02"),
        freshness_tolerance_intervals=5,
    )
    config = config_from_settings(settings)
    policy = policy_from_settings(settings)

    assert config.initial_capital == Decimal(555)
    assert (config.fee_bps, config.slippage_bps) == (Decimal(7), Decimal(3))
    assert policy.max_missing_fraction == Decimal("0.02")
    assert policy.freshness_tolerance_intervals == 5


def test_an_experiment_can_be_run_without_persisting(db_session: Session) -> None:
    seed_candles(db_session)
    outcome = run(db_session, persist=False)
    db_session.commit()

    assert outcome.status is ExperimentStatus.COMPLETED
    assert outcome.stored_id is None
    assert db_session.query(Experiment).count() == 0
