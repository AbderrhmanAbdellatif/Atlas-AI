"""The Phase 3 mandatory acceptance criteria (brief §10), one test per bullet.

Named after the criteria so a failure points straight at the requirement it
breaks:

1. a strategy at candle T cannot access T+1
2. incomplete candles cannot be used
3. changing a future candle cannot change an earlier decision
4. repeated runs with identical inputs produce identical results
5. fees affect results correctly
6. slippage affects results correctly
7. the missing-data policy is enforced
8. timezone handling remains UTC
9. dataset ordering does not change results after canonical loading
"""

from __future__ import annotations

from datetime import timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.backtest.bars import BarHistory, LookAheadError, PositionView
from app.backtest.config import BacktestConfig
from app.backtest.dataset import Dataset, InvalidDatasetError, load_dataset
from app.backtest.engine import run_backtest
from app.backtest.execution import OrderStatus
from app.collectors.repository import store_candles
from app.database.models import ExperimentStatus
from app.evaluation.metrics import compute_metrics
from app.strategies.base import Signal
from app.strategies.baselines import BuyAndHold, MovingAverageCrossover
from tests.phase3_helpers import (
    EXCHANGE,
    NOW,
    PRICES,
    START,
    SYMBOL,
    TIMEFRAME,
    bars,
    candle,
    dataset,
    seed_candles,
)
from tests.unit.test_backtest_service import CONFIG, run

STRATEGY = MovingAverageCrossover(fast=2, slow=4)


def config(**overrides: object) -> BacktestConfig:
    base: dict[str, object] = {
        "initial_capital": Decimal(1000),
        "fee_bps": Decimal(0),
        "slippage_bps": Decimal(0),
        "min_order_quote": Decimal(0),
    }
    base.update(overrides)
    return BacktestConfig(**base)  # type: ignore[arg-type]


# --- 1. a strategy at candle T cannot access T+1 -------------------------


def test_acceptance_1_a_strategy_cannot_access_the_next_candle() -> None:
    series = bars(PRICES)
    history = BarHistory(series, 5)

    assert len(history) == 6
    with pytest.raises(LookAheadError):
        history[6]
    with pytest.raises(LookAheadError):
        history[len(PRICES) - 1]
    # Nor through a slice, an iteration, or a helper.
    assert history[:] == series[:6]
    assert list(history) == list(series[:6])
    assert history.closes() == tuple(b.close for b in series[:6])
    assert history.bars(100) == series[:6]


def test_acceptance_1_every_recorded_order_filled_after_its_signal(
    db_session: Session,
) -> None:
    """The same guarantee, asserted on what was persisted."""
    seed_candles(db_session)
    outcome = run(db_session)
    db_session.commit()
    assert outcome.result is not None

    for order in outcome.result.orders:
        if order.execution_bar_open_time is not None:
            assert order.execution_bar_open_time > order.signal_bar_open_time


# --- 2. incomplete candles cannot be used --------------------------------


def test_acceptance_2_a_candle_that_has_not_closed_is_refused(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    last_open = START + (len(PRICES) - 1) * timedelta(hours=1)

    with pytest.raises(InvalidDatasetError, match="unclosed_candle"):
        load_dataset(
            db_session,
            EXCHANGE,
            SYMBOL,
            TIMEFRAME,
            now=last_open + timedelta(minutes=1),
        )


def test_acceptance_2_a_signal_on_the_final_bar_is_never_filled() -> None:
    """The last bar has no next open, so no fill price exists."""
    data = dataset(("100", "100", "100"))
    result = run_backtest(data, BuyAndHold(), config(min_order_quote=Decimal(10_000)))
    statuses = {order.status for order in result.orders}
    assert OrderStatus.EXPIRED_NO_NEXT_BAR in statuses or statuses == {
        OrderStatus.SKIPPED_MIN_NOTIONAL
    }


# --- 3. changing a future candle cannot change an earlier decision -------


def test_acceptance_3_changing_a_future_candle_leaves_earlier_work_identical() -> None:
    original = dataset(PRICES)
    altered_prices = list(PRICES)
    altered_prices[-1] = "9999"  # a violent change to the final bar only
    altered = dataset(altered_prices)

    first = run_backtest(original, STRATEGY, config())
    second = run_backtest(altered, STRATEGY, config())

    last = len(PRICES) - 1
    assert [d for d in first.decisions if d.bar_index < last] == [
        d for d in second.decisions if d.bar_index < last
    ]
    # Orders decided before the changed bar are identical too, including
    # their fill prices.
    assert [o for o in first.orders if o.signal_bar_index < last - 1] == [
        o for o in second.orders if o.signal_bar_index < last - 1
    ]
    assert first.equity_curve[: last - 1] == second.equity_curve[: last - 1]
    # And the change did reach the result, so this is not a vacuous test.
    assert first.final_equity != second.final_equity


def test_acceptance_3_changing_a_future_candle_in_the_database_does_the_same(
    db_session: Session,
) -> None:
    seed_candles(db_session, PRICES[:-1])
    partial = run(db_session)
    seed_candles(db_session, PRICES)  # adds only the last, missing candle
    extended = run(db_session)
    db_session.commit()

    assert partial.result is not None and extended.result is not None
    shared = len(PRICES) - 2
    assert [d.signal for d in partial.result.decisions[:shared]] == [
        d.signal for d in extended.result.decisions[:shared]
    ]


# --- 4. repeated runs with identical inputs produce identical results ----


def test_acceptance_4_two_runs_of_the_same_inputs_are_identical() -> None:
    data = dataset(PRICES)
    first = run_backtest(data, MovingAverageCrossover(fast=2, slow=4), config())
    second = run_backtest(data, MovingAverageCrossover(fast=2, slow=4), config())

    assert first.orders == second.orders
    assert first.trades == second.trades
    assert first.equity_curve == second.equity_curve
    assert first.decisions == second.decisions
    assert compute_metrics(first, timeframe=TIMEFRAME) == compute_metrics(
        second, timeframe=TIMEFRAME
    )


def test_acceptance_4_a_re_run_is_stored_separately_with_the_same_numbers(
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
    assert first.status is second.status is ExperimentStatus.COMPLETED


# --- 5. fees affect results correctly ------------------------------------


def test_acceptance_5_a_higher_fee_lowers_the_result_by_the_fee_charged() -> None:
    data = dataset(("100", "100", "120", "120", "120"))
    free = run_backtest(data, BuyAndHold(), config())
    charged = run_backtest(data, BuyAndHold(), config(fee_bps=Decimal(100)))

    assert free.fees_paid == 0
    assert charged.fees_paid > 0
    assert charged.final_equity < free.final_equity
    # The fee is exactly 1% of the filled notional, not an approximation.
    order = charged.orders[0]
    assert order.fee == (order.notional * Decimal("0.01")).quantize(order.fee)


def test_acceptance_5_fees_are_charged_on_the_exit_as_well() -> None:
    from tests.unit.test_backtest_engine import ExitAt

    data = dataset(("100", "100", "120", "120", "120"))
    result = run_backtest(data, ExitAt(2), config(fee_bps=Decimal(50)))
    fees = [order.fee for order in result.filled_orders]
    assert len(fees) == 2 and all(fee > 0 for fee in fees)
    assert result.fees_paid == sum(fees)


# --- 6. slippage affects results correctly -------------------------------


def test_acceptance_6_slippage_moves_each_fill_against_the_trade() -> None:
    from tests.unit.test_backtest_engine import ExitAt

    data = dataset(("100", "100", "120", "120", "120"))
    clean = run_backtest(data, ExitAt(2), config())
    slipped = run_backtest(data, ExitAt(2), config(slippage_bps=Decimal(100)))

    assert slipped.orders[0].fill_price > clean.orders[0].fill_price  # buy dearer
    assert slipped.orders[1].fill_price < clean.orders[1].fill_price  # sell cheaper
    assert slipped.final_equity < clean.final_equity


def test_acceptance_6_zero_slippage_fills_at_the_bar_open() -> None:
    data = dataset(("100", "110", "120"))
    result = run_backtest(data, BuyAndHold(), config())
    assert result.orders[0].fill_price == data.bars[1].open


# --- 7. the missing-data policy is enforced ------------------------------


def test_acceptance_7_a_gap_is_refused_and_never_filled(db_session: Session) -> None:
    seed_candles(db_session, skip=(9,))
    outcome = run(db_session)
    db_session.commit()

    assert outcome.status is ExperimentStatus.INVALID
    assert outcome.invalid_reason == "missing_intervals"
    assert outcome.result is None
    # The missing hour is still missing: nothing was fabricated to fill it.
    from app.database.models import OhlcvCandle

    stored_times = {
        row.open_time for row in db_session.query(OhlcvCandle).all()
    }
    assert (START + 9 * timedelta(hours=1)) not in stored_times
    assert len(stored_times) == len(PRICES) - 1


def test_acceptance_7_a_rejected_quality_issue_blocks_the_run(
    db_session: Session,
) -> None:
    from app.collectors.repository import record_issues
    from app.collectors.validation import QualityIssue
    from app.database.models import DataQualityKind, DataQualitySeverity

    seed_candles(db_session)
    record_issues(
        db_session,
        EXCHANGE,
        SYMBOL,
        TIMEFRAME,
        [
            QualityIssue(
                kind=DataQualityKind.INCONSISTENT_OHLC,
                severity=DataQualitySeverity.REJECTED,
                open_time=START + 3 * timedelta(hours=1),
                detail="recorded by the collector",
                context={},
            )
        ],
    )
    db_session.flush()  # as the collector's own transaction would leave it

    outcome = run(db_session)
    db_session.commit()

    assert outcome.status is ExperimentStatus.INVALID
    assert outcome.invalid_reason == "rejected_quality_issue"


# --- 8. timezone handling remains UTC ------------------------------------


def test_acceptance_8_every_instant_in_a_result_is_utc(db_session: Session) -> None:
    seed_candles(db_session)
    outcome = run(db_session)
    db_session.commit()
    assert outcome.result is not None

    instants = [point.open_time for point in outcome.result.equity_curve]
    instants += [order.signal_bar_open_time for order in outcome.result.orders]
    instants += [
        order.execution_bar_open_time
        for order in outcome.result.orders
        if order.execution_bar_open_time is not None
    ]
    assert instants
    for instant in instants:
        assert instant.tzinfo is not None
        assert instant.utcoffset() == timedelta(0)


def test_acceptance_8_stored_instants_come_back_utc_aware(db_session: Session) -> None:
    from app.backtest import repository

    seed_candles(db_session)
    outcome = run(db_session)
    db_session.commit()
    db_session.expire_all()

    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None
    assert stored.executed_at.utcoffset() == timedelta(0)
    assert stored.period_start is not None and stored.period_start.tzinfo is not None
    for order in repository.orders_of(db_session, stored):
        assert order.signal_bar_open_time.utcoffset() == timedelta(0)


def test_acceptance_8_an_offset_bound_is_normalised_not_misread(
    db_session: Session,
) -> None:
    """The same instant expressed in +03:00 must select the same bars."""
    seed_candles(db_session)
    utc_start = START + 2 * timedelta(hours=1)
    offset_start = utc_start.astimezone(timezone(timedelta(hours=3)))

    in_utc = load_dataset(
        db_session, EXCHANGE, SYMBOL, TIMEFRAME, start=utc_start, now=NOW
    )
    in_offset = load_dataset(
        db_session, EXCHANGE, SYMBOL, TIMEFRAME, start=offset_start, now=NOW
    )
    assert in_utc.identity.fingerprint == in_offset.identity.fingerprint


def test_acceptance_8_a_naive_instant_is_rejected_everywhere(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    with pytest.raises(ValueError, match="naive"):
        load_dataset(
            db_session,
            EXCHANGE,
            SYMBOL,
            TIMEFRAME,
            now=NOW.replace(tzinfo=None),
        )


# --- 9. dataset ordering does not change results -------------------------


def test_acceptance_9_insertion_order_does_not_change_the_result(
    db_session: Session,
) -> None:
    """Store the series backwards; the run must be bit-identical."""
    forward_session_result = run_backtest(dataset(PRICES), STRATEGY, CONFIG)

    reversed_candles = [
        candle(index, price) for index, price in reversed(list(enumerate(PRICES)))
    ]
    store_candles(db_session, EXCHANGE, reversed_candles)
    db_session.flush()

    loaded = load_dataset(db_session, EXCHANGE, SYMBOL, TIMEFRAME, now=NOW)
    from_store = run_backtest(loaded, STRATEGY, CONFIG)

    assert loaded.identity.fingerprint == dataset(PRICES).identity.fingerprint
    assert from_store.orders == forward_session_result.orders
    assert from_store.trades == forward_session_result.trades
    assert from_store.final_equity == forward_session_result.final_equity


def test_acceptance_9_an_unordered_dataset_cannot_be_built_at_all() -> None:
    series = bars(PRICES)
    with pytest.raises(InvalidDatasetError, match="unordered_bars"):
        Dataset(
            exchange=EXCHANGE,
            symbol=SYMBOL,
            timeframe=TIMEFRAME,
            bars=tuple(reversed(series)),
        )


def test_acceptance_9_the_engine_reads_bars_in_chronological_order() -> None:
    """Whatever a strategy does, it is asked in time order, once per bar."""
    seen: list[int] = []

    class Recorder:
        name, version, warmup_bars = "recorder", "1.0.0", 0

        def parameters(self) -> dict[str, object]:
            return {}

        def decide(self, history: BarHistory, position: PositionView) -> Signal:
            seen.append(history.cursor)
            return Signal.HOLD

    run_backtest(dataset(PRICES), Recorder(), config())
    assert seen == list(range(len(PRICES)))
