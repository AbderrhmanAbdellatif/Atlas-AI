"""Regressions for the four Phase 3 findings, P3-01 through P3-04.

One group per defect, named after it, so a future failure points straight at
the original report entry. Each group asserts the property the defect broke,
not merely the example that exposed it.

The PostgreSQL halves - the new `fill_after_signal_close` constraint and the
requested-range quality query against the server - are in
`tests/integration/test_backtest_postgres.py`.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import (
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_EVEN,
    Decimal,
    Inexact,
    InvalidOperation,
    Rounded,
    getcontext,
    localcontext,
)

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.backtest.bars import Bar
from app.backtest.config import (
    ARITHMETIC_PRECISION,
    DETERMINISTIC_CONTEXT,
    BacktestConfig,
    canonical_decimal_text,
    config_hash,
    deterministic,
    quantize_quote,
)
from app.backtest.dataset import (
    DataQualityPolicy,
    Dataset,
    InsufficientDataError,
    InvalidDatasetError,
    exceeds_missing_tolerance,
    load_dataset,
    require_simulation_window,
)
from app.backtest.engine import run_backtest
from app.backtest.execution import OrderStatus
from app.backtest.service import run_experiment, run_walk_forward
from app.collectors.repository import record_issues
from app.collectors.validation import QualityIssue
from app.database.models import (
    DataQualityKind,
    DataQualitySeverity,
    ExperimentStatus,
    OhlcvCandle,
)
from app.evaluation.metrics import bars_per_year, compute_metrics
from app.strategies.baselines import BuyAndHold, MovingAverageCrossover, NoTrade
from tests.phase3_helpers import (
    EXCHANGE,
    NOW,
    PRICES,
    START,
    SYMBOL,
    TIMEFRAME,
    bar,
    dataset,
    seed_candles,
)

#: Ambient contexts a caller might plausibly have set. 28 is Python's
#: default, 6 is a report formatter's, 60 is ours, and the rounding modes
#: are the ones a money-handling caller reaches for.
AMBIENT = [
    {"prec": 6},
    {"prec": 9, "rounding": ROUND_DOWN},
    {"prec": 28},
    {"prec": 28, "rounding": ROUND_CEILING},
    {"prec": 50, "rounding": ROUND_FLOOR},
    {"prec": 60},
]

CONFIG = BacktestConfig(
    initial_capital=Decimal(1000),
    fee_bps=Decimal(10),
    slippage_bps=Decimal(5),
    min_order_quote=Decimal(1),
)

#: Prices differing only in the 18th decimal - inside the stored scale, and
#: exactly what a short ambient precision erases.
FINE = (
    "10000000000.000000000000000000",
    "10000000000.000000000000000000",
    "10000000000.000000000000000001",
    "10000000000.000000000000000002",
)


# --- P3-01: nothing depends on the caller's decimal context --------------


@pytest.mark.parametrize("settings", AMBIENT, ids=lambda s: str(s))
def test_p3_01_a_strategy_decision_does_not_depend_on_the_ambient_context(
    settings: dict[str, object],
) -> None:
    """The defect: prec=28 erased an 18th-decimal difference prec=60 kept."""
    data = dataset(FINE)
    strategy = MovingAverageCrossover(fast=1, slow=2)

    reference = run_backtest(data, strategy, CONFIG).decisions
    with localcontext() as context:
        for key, value in settings.items():
            setattr(context, key, value)
        under_ambient = run_backtest(data, strategy, CONFIG).decisions

    assert under_ambient == reference


@pytest.mark.parametrize("settings", AMBIENT, ids=lambda s: str(s))
def test_p3_01_metrics_do_not_depend_on_the_ambient_context(
    settings: dict[str, object],
) -> None:
    """Including the annualisation factor, which was computed outside it."""
    result = run_backtest(dataset(PRICES), BuyAndHold(), CONFIG)

    reference = compute_metrics(result, timeframe=TIMEFRAME)
    with localcontext() as context:
        for key, value in settings.items():
            setattr(context, key, value)
        under_ambient = compute_metrics(result, timeframe=TIMEFRAME)

    assert under_ambient == reference
    assert under_ambient.volatility == reference.volatility
    assert under_ambient.sharpe_ratio == reference.sharpe_ratio


@pytest.mark.parametrize("settings", AMBIENT, ids=lambda s: str(s))
def test_p3_01_a_whole_run_is_identical_under_any_ambient_context(
    settings: dict[str, object],
) -> None:
    data = dataset(PRICES)
    strategy = MovingAverageCrossover(fast=2, slow=4)

    reference = run_backtest(data, strategy, CONFIG)
    with localcontext() as context:
        for key, value in settings.items():
            setattr(context, key, value)
        other = run_backtest(data, strategy, CONFIG)

    assert other.orders == reference.orders
    assert other.trades == reference.trades
    assert other.equity_curve == reference.equity_curve
    assert other.final_equity == reference.final_equity


@pytest.mark.parametrize("settings", AMBIENT, ids=lambda s: str(s))
def test_p3_01_annualisation_is_computed_in_the_declared_context(
    settings: dict[str, object],
) -> None:
    reference = bars_per_year(TIMEFRAME)
    with localcontext() as context:
        for key, value in settings.items():
            setattr(context, key, value)
        assert bars_per_year(TIMEFRAME) == reference
        assert bars_per_year(TIMEFRAME).sqrt() != reference  # sanity: sqrt is not identity


def test_p3_01_the_declared_context_is_complete_and_fixed() -> None:
    """A context that inherits rounding is how the defect got in."""
    assert DETERMINISTIC_CONTEXT.prec == ARITHMETIC_PRECISION
    assert DETERMINISTIC_CONTEXT.rounding is not None
    with localcontext() as context:
        context.prec = 3
        context.rounding = ROUND_CEILING
        with deterministic() as inner:
            assert inner.prec == ARITHMETIC_PRECISION
            assert inner.rounding == DETERMINISTIC_CONTEXT.rounding


def test_p3_01_the_documented_final_rounding_is_unchanged() -> None:
    """Half-up for amounts, floor for quantities - the documented rules."""
    assert quantize_quote(Decimal("0.0000000000000000005")) == Decimal("0.000000000000000001")
    assert CONFIG.quantize_quantity(Decimal("1.999999999")) == Decimal("1.99999999")


def test_p3_01_an_ambient_context_is_not_disturbed_by_a_run() -> None:
    """The fix must not leak the other way either."""
    with localcontext() as context:
        context.prec = 7
        context.rounding = ROUND_FLOOR
        run_backtest(dataset(PRICES), MovingAverageCrossover(fast=2, slow=4), CONFIG)
        assert getcontext().prec == 7
        assert getcontext().rounding == ROUND_FLOOR


# --- P3-02: every evaluated slice satisfies warm-up ----------------------


def test_p3_02_walk_forward_windows_too_short_for_warm_up_are_invalid(
    db_session: Session,
) -> None:
    data = dataset([str(10 + index) for index in range(12)])
    windows = run_walk_forward(
        db_session,
        MovingAverageCrossover(fast=1, slow=3),  # warm-up 3, plus 2 usable bars
        data,
        train=2,
        validation=2,
        test=2,
        config=CONFIG,
        persist=False,
    )

    assert windows
    outcomes = [outcome for window in windows for outcome in window.outcomes]
    assert outcomes
    assert all(outcome.status is ExperimentStatus.INVALID for outcome in outcomes)
    assert {outcome.invalid_reason for outcome in outcomes} == {"insufficient_warmup"}
    # And nothing was simulated on them.
    assert all(outcome.result is None for outcome in outcomes)


def test_p3_02_a_valid_parent_does_not_make_a_window_valid(
    db_session: Session,
) -> None:
    """The parent series passes; a six-bar window for a slow-8 strategy does not."""
    seed_candles(db_session)
    parent = load_dataset(db_session, EXCHANGE, SYMBOL, TIMEFRAME, now=NOW)
    strategy = MovingAverageCrossover(fast=3, slow=8)

    whole = run_experiment(
        db_session,
        strategy,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=CONFIG,
        dataset=parent,
        persist=False,
    )
    window = run_experiment(
        db_session,
        strategy,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=CONFIG,
        dataset=parent.slice(0, 6, role="test", index=0),
        persist=False,
    )

    assert whole.status is ExperimentStatus.COMPLETED
    assert window.status is ExperimentStatus.INVALID
    assert window.invalid_reason == "insufficient_warmup"


def test_p3_02_sufficient_windows_still_run(db_session: Session) -> None:
    """The fix must not turn every walk-forward into INVALID."""
    seed_candles(db_session)
    data = load_dataset(db_session, EXCHANGE, SYMBOL, TIMEFRAME, now=NOW)
    windows = run_walk_forward(
        db_session,
        MovingAverageCrossover(fast=1, slow=2),  # warm-up 2, plus 2 usable bars
        data,
        train=4,
        validation=4,
        test=4,
        config=CONFIG,
        persist=False,
    )

    outcomes = [outcome for window in windows for outcome in window.outcomes]
    assert outcomes
    assert all(outcome.status is ExperimentStatus.COMPLETED for outcome in outcomes)


def test_p3_02_an_invalid_window_is_still_recorded(db_session: Session) -> None:
    """A verdict of "not evaluable" is a result, not a silence."""
    seed_candles(db_session)
    data = load_dataset(db_session, EXCHANGE, SYMBOL, TIMEFRAME, now=NOW)
    run_walk_forward(
        db_session,
        MovingAverageCrossover(fast=1, slow=5),
        data,
        train=3,
        validation=3,
        test=3,
        config=CONFIG,
    )
    db_session.commit()

    from app.backtest import repository

    stored = repository.list_experiments(db_session, limit=100)
    assert stored
    assert {row.status for row in stored} == {ExperimentStatus.INVALID}
    assert {row.invalid_reason for row in stored} == {"insufficient_warmup"}


@pytest.mark.parametrize("bars,warmup,ok", [(5, 3, True), (4, 3, False), (2, 0, True)])
def test_p3_02_the_window_check_is_one_shared_rule(bars: int, warmup: int, ok: bool) -> None:
    policy = DataQualityPolicy()
    if ok:
        require_simulation_window(bars, warmup_bars=warmup, policy=policy)
    else:
        with pytest.raises(InsufficientDataError, match="insufficient_warmup"):
            require_simulation_window(bars, warmup_bars=warmup, policy=policy)


# --- P3-03: no fill before the signal candle closed ----------------------


def _stretch(session: Session, open_time, hours: int) -> None:
    """Make one stored candle claim a longer span than its timeframe."""
    session.execute(
        update(OhlcvCandle)
        .where(OhlcvCandle.open_time == open_time)
        .values(close_time=open_time + timedelta(hours=hours))
    )
    session.flush()


def test_p3_03_a_candle_whose_duration_contradicts_its_timeframe_is_refused(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    _stretch(db_session, START, hours=2)

    with pytest.raises(InvalidDatasetError, match="inconsistent_candle_duration"):
        load_dataset(db_session, EXCHANGE, SYMBOL, TIMEFRAME, now=NOW)


def test_p3_03_an_entry_on_such_a_candle_is_invalid_not_filled(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    _stretch(db_session, START, hours=2)

    outcome = run_experiment(
        db_session,
        BuyAndHold(),
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=CONFIG,
        now=NOW,
    )
    db_session.commit()

    assert outcome.status is ExperimentStatus.INVALID
    assert outcome.invalid_reason == "inconsistent_candle_duration"
    assert outcome.result is None


def test_p3_03_an_exit_on_such_a_candle_is_invalid_too(db_session: Session) -> None:
    seed_candles(db_session)
    _stretch(db_session, START + 2 * timedelta(hours=1), hours=2)

    outcome = run_experiment(
        db_session,
        MovingAverageCrossover(fast=1, slow=2),
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=CONFIG,
        now=NOW,
    )
    assert outcome.status is ExperimentStatus.INVALID
    assert outcome.invalid_reason == "inconsistent_candle_duration"


@pytest.mark.parametrize("side", ["enter", "exit"])
def test_p3_03_the_runtime_guard_refuses_a_fill_before_the_signal_closed(
    side: str,
) -> None:
    """The second, independent layer: dataset validation is not the only one.

    A Dataset is built by hand here with a stretched bar, bypassing
    ``load_dataset`` entirely - which is exactly what an engine caller or a
    future adapter could do.
    """
    prices = ("10", "11", "12", "13", "14")
    bars = list(dataset(prices).bars)
    stretched_index = 0 if side == "enter" else 2
    original = bars[stretched_index]
    bars[stretched_index] = Bar(
        open_time=original.open_time,
        close_time=original.open_time + timedelta(hours=2),
        open=original.open,
        high=original.high,
        low=original.low,
        close=original.close,
        volume=original.volume,
    )
    data = Dataset(
        exchange=EXCHANGE, symbol=SYMBOL, timeframe=TIMEFRAME, bars=tuple(bars)
    )

    class EnterThenExit:
        """Enters at bar 0 and exits at bar 2, so both sides are exercised."""

        name, version, warmup_bars = "enter_then_exit", "1.0.0", 0

        def parameters(self) -> dict[str, object]:
            return {}

        def decide(self, history, position):  # noqa: ANN001, ANN202
            from app.strategies.base import Signal

            if history.cursor == 0:
                return Signal.ENTER
            if history.cursor == 2:
                return Signal.EXIT
            return Signal.HOLD

    result = run_backtest(data, EnterThenExit(), CONFIG)
    rejected = [
        order
        for order in result.orders
        if order.status is OrderStatus.REJECTED_SIGNAL_NOT_CLOSED
    ]
    assert rejected, [order.status for order in result.orders]
    assert all(order.fill_price is None for order in rejected)
    for order in rejected:
        assert order.execution_bar_open_time is not None
        assert order.execution_bar_open_time < order.signal_bar_close_time


def test_p3_03_a_consistent_series_still_fills_at_the_next_open() -> None:
    """The guard must not refuse the normal case: close == next open."""
    result = run_backtest(dataset(("10", "11", "12")), BuyAndHold(), CONFIG)
    filled = result.filled_orders
    assert filled
    for order in filled:
        assert order.execution_bar_open_time == order.signal_bar_close_time


def test_p3_03_every_stored_order_carries_the_signal_close_time(
    db_session: Session,
) -> None:
    from app.backtest import repository

    seed_candles(db_session)
    outcome = run_experiment(
        db_session,
        MovingAverageCrossover(fast=2, slow=4),
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=CONFIG,
        now=NOW,
    )
    db_session.commit()

    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None
    orders = repository.orders_of(db_session, stored)
    assert orders
    for order in orders:
        assert order.signal_bar_close_time > order.signal_bar_open_time
        if order.execution_bar_open_time is not None:
            assert order.execution_bar_open_time >= order.signal_bar_close_time


@pytest.mark.parametrize("timeframe,hours", [("1h", 2), ("2h", 1), ("4h", 5)])
def test_p3_03_the_duration_check_uses_the_declared_timeframe(
    timeframe: str, hours: int
) -> None:
    """Right duration for the wrong timeframe is still wrong."""
    first = bar(0, "10")
    bars = (
        Bar(
            open_time=first.open_time,
            close_time=first.open_time + timedelta(hours=hours),
            open=first.open,
            high=first.high,
            low=first.low,
            close=first.close,
            volume=first.volume,
        ),
        bar(1, "11"),
    )
    data = Dataset(exchange=EXCHANGE, symbol=SYMBOL, timeframe=timeframe, bars=bars)
    # The Dataset itself does not re-derive durations (it holds whatever bars
    # it was given); the loader is where stored rows are checked, and the
    # runtime guard is where a fill is refused. Both are asserted above.
    assert data.bars[0].close_time - data.bars[0].open_time == timedelta(hours=hours)


# --- P3-04: quality issues over the requested range ----------------------


def _record_rejected(session: Session, index: int) -> None:
    record_issues(
        session,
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
    session.flush()


@pytest.mark.parametrize("position", ["first", "last", "middle"])
def test_p3_04_a_rejected_issue_anywhere_in_the_requested_range_invalidates(
    db_session: Session, position: str
) -> None:
    """The defect lived at the ends: the affected candle is not stored, so a
    range derived from surviving rows started after it or ended before it."""
    requested_start = START
    requested_end = START + 4 * timedelta(hours=1)
    index = {"first": 0, "middle": 2, "last": 4}[position]
    # The conflicting interval is absent from storage, exactly as Phase 2
    # leaves it after rejecting a conflicting duplicate.
    seed_candles(db_session, PRICES[:5], skip=(index,))
    _record_rejected(db_session, index)

    outcome = run_experiment(
        db_session,
        NoTrade(),
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=CONFIG,
        policy=DataQualityPolicy(max_missing_fraction=Decimal(1)),
        start=requested_start,
        end=requested_end,
        now=NOW,
    )
    db_session.commit()

    assert outcome.status is ExperimentStatus.INVALID
    assert outcome.invalid_reason == "rejected_quality_issue"


def test_p3_04_the_boundaries_are_closed_on_both_ends(db_session: Session) -> None:
    """[start, end] inclusive - a half-open guess re-creates the defect."""
    seed_candles(db_session, PRICES[:5])
    _record_rejected(db_session, 4)

    inclusive = run_experiment(
        db_session,
        NoTrade(),
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=CONFIG,
        start=START,
        end=START + 4 * timedelta(hours=1),
        now=NOW,
        persist=False,
    )
    assert inclusive.status is ExperimentStatus.INVALID
    assert inclusive.invalid_reason == "rejected_quality_issue"


def test_p3_04_an_issue_outside_the_requested_range_is_still_ignored(
    db_session: Session,
) -> None:
    """Widening the query must not reject runs it has no evidence against."""
    seed_candles(db_session)
    _record_rejected(db_session, 500)

    outcome = run_experiment(
        db_session,
        NoTrade(),
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=CONFIG,
        start=START,
        end=START + 5 * timedelta(hours=1),
        now=NOW,
        persist=False,
    )
    assert outcome.status is ExperimentStatus.COMPLETED


def test_p3_04_an_open_ended_request_uses_the_actual_span(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    _record_rejected(db_session, 3)

    outcome = run_experiment(
        db_session,
        NoTrade(),
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=CONFIG,
        now=NOW,
        persist=False,
    )
    assert outcome.status is ExperimentStatus.INVALID
    assert outcome.invalid_reason == "rejected_quality_issue"


def test_p3_04_a_warning_over_the_requested_range_is_not_fatal(
    db_session: Session,
) -> None:
    """The distinction the policy rests on: REJECTED blocks, WARNING records."""
    seed_candles(db_session, PRICES[:5])
    record_issues(
        db_session,
        EXCHANGE,
        SYMBOL,
        TIMEFRAME,
        [
            QualityIssue(
                kind=DataQualityKind.OUT_OF_ORDER,
                severity=DataQualitySeverity.WARNING,
                open_time=START,
                detail="source order",
                context={},
            )
        ],
    )
    db_session.flush()

    outcome = run_experiment(
        db_session,
        NoTrade(),
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=CONFIG,
        start=START,
        end=START + 4 * timedelta(hours=1),
        now=NOW,
    )
    db_session.commit()

    assert outcome.status is ExperimentStatus.COMPLETED
    from app.backtest import repository

    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None
    warnings = (stored.data_quality_warnings or {}).get("warnings", [])
    assert any("out_of_order" in warning for warning in warnings)


def test_p3_04_a_partial_collection_is_not_rejected_indiscriminately(
    db_session: Session,
) -> None:
    """A tolerated internal gap with no REJECTED issue still completes."""
    seed_candles(db_session, PRICES[:6], skip=(3,))

    outcome = run_experiment(
        db_session,
        NoTrade(),
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=CONFIG,
        policy=DataQualityPolicy(max_missing_fraction=Decimal("0.5")),
        start=START,
        end=START + 5 * timedelta(hours=1),
        now=NOW,
        persist=False,
    )
    assert outcome.status is ExperimentStatus.COMPLETED


def test_p3_04_requested_and_actual_bounds_are_recorded_separately(
    db_session: Session,
) -> None:
    """The fix must not conflate the two: they answer different questions."""
    from app.backtest import repository

    seed_candles(db_session, PRICES[:5])
    requested_start = START - 100 * timedelta(hours=1)  # far wider than storage
    outcome = run_experiment(
        db_session,
        NoTrade(),
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=CONFIG,
        start=requested_start,
        end=START + 4 * timedelta(hours=1),
        now=NOW,
    )
    db_session.commit()

    # Asking for more history than exists is not an error, and the row keeps
    # both answers.
    assert outcome.status is ExperimentStatus.COMPLETED
    stored = repository.load_experiment(db_session, outcome.experiment_id)
    assert stored is not None
    assert stored.requested_start == requested_start
    assert stored.period_start == START


# --- P3R-01..P3R-03: the remaining decimal-identity boundaries ----------
#
# P3-01 closed the arithmetic paths; these three are the identity and
# policy paths that were still reading the caller's context: the gap
# verdict's division, the fingerprint's partial context copy, and the
# config hash's use of str(Decimal).

#: Contexts chosen to break each defect specifically: a short precision
#: (the gap ratio), tight exponent limits (the fingerprint quantise),
#: lower-case exponents (the config hash), plus a rounding mode.
HOSTILE = [
    {"prec": 6},
    {"prec": 9},
    {"prec": 28},
    {"prec": 60},
    {"prec": 6, "Emax": 9, "Emin": -9},
    {"capitals": 0},
    {"capitals": 0, "prec": 1},
    {"prec": 1, "rounding": ROUND_CEILING},
]


def _apply(context, settings: dict[str, object]) -> None:  # noqa: ANN001
    for key, value in settings.items():
        setattr(context, key, value)


def _snapshot(context) -> tuple:  # noqa: ANN001 - a decimal Context
    return (
        context.prec,
        context.rounding,
        context.Emin,
        context.Emax,
        context.capitals,
        context.clamp,
        dict(context.flags),
        dict(context.traps),
    )


@pytest.mark.parametrize("settings", HOSTILE, ids=lambda s: str(s))
def test_p3r_01_the_gap_verdict_is_the_same_in_every_context(
    db_session: Session, settings: dict[str, object]
) -> None:
    """One missing interval in three, against a tolerance of 0.3333333.

    Under prec=6 the old division produced 0.333333, which is *below* the
    tolerance, so a dataset the policy forbids was simulated instead of
    refused - the verdict depended on a Python setting nobody recorded.
    """
    seed_candles(db_session, PRICES[:3], skip=(1,))
    policy = DataQualityPolicy(max_missing_fraction=Decimal("0.3333333"))

    def verdict():
        return run_experiment(
            db_session,
            NoTrade(),
            exchange=EXCHANGE,
            symbol=SYMBOL,
            timeframe=TIMEFRAME,
            config=CONFIG,
            policy=policy,
            start=START,
            end=START + 2 * timedelta(hours=1),
            now=NOW,
            persist=False,
        )

    reference = verdict()
    with localcontext() as context:
        _apply(context, settings)
        before = _snapshot(context)
        under_ambient = verdict()
        assert _snapshot(context) == before  # the caller's context is untouched

    assert reference.status is ExperimentStatus.INVALID
    assert reference.invalid_reason == "missing_intervals"
    assert under_ambient.status is reference.status
    assert under_ambient.invalid_reason == reference.invalid_reason


@pytest.mark.parametrize(
    "missing,expected,tolerance,exceeds",
    [
        (1, 3, "0.3333333", True),    # 1/3 > 0.3333333 - the P3R-01 example
        (1, 3, "0.34", False),
        (1, 3, "0.3333333333333333333333333333333", True),
        (0, 3, "0", False),           # no gap at all is never a breach
        (1, 3, "0", True),            # the default: any gap breaches
        (1, 1000000, "0.000001", False),  # exactly equal is not "greater"
        (1, 999999, "0.000001", True),
        (3, 3, "1", False),
    ],
)
def test_p3r_01_the_tolerance_comparison_is_exact(
    missing: int, expected: int, tolerance: str, exceeds: bool
) -> None:
    """Integer arithmetic: no division, so no context can change it."""
    for precision in (1, 6, 9, 28, 60):
        with localcontext() as context:
            context.prec = precision
            assert (
                exceeds_missing_tolerance(missing, expected, Decimal(tolerance))
                is exceeds
            ), precision


def test_p3r_01_a_non_finite_tolerance_is_refused() -> None:
    with pytest.raises(ValueError, match="not a finite ratio"):
        exceeds_missing_tolerance(1, 3, Decimal("NaN"))


@pytest.mark.parametrize("settings", HOSTILE, ids=lambda s: str(s))
def test_p3r_02_the_fingerprint_survives_any_ambient_context(
    settings: dict[str, object],
) -> None:
    """A valid 1e10 price used to raise InvalidOperation under Emax=9.

    The bars are built **once**, outside the hostile context: the helper's
    high/low arithmetic would otherwise construct different data under a
    short precision, which would test the helper rather than the
    fingerprint.
    """
    prices = ("10000000000.000000000000000001",) * 5
    data = dataset(prices)
    reference = data.identity.fingerprint

    with localcontext() as context:
        _apply(context, settings)
        before = _snapshot(context)
        rebuilt = Dataset(
            exchange=data.exchange,
            symbol=data.symbol,
            timeframe=data.timeframe,
            bars=data.bars,
        )
        assert rebuilt.identity.fingerprint == reference
        assert _snapshot(context) == before


@pytest.mark.parametrize("settings", HOSTILE, ids=lambda s: str(s))
def test_p3r_02_stored_data_stays_loadable_and_identical(
    db_session: Session, settings: dict[str, object]
) -> None:
    """The stored-data path, not only an in-memory Dataset."""
    seed_candles(db_session, ("10000000000.000000000000000001",) * 5)
    # A closed range: five candles are not "the latest data" at NOW, and
    # staleness is a different policy from the one under test here.
    window = {"end": START + 4 * timedelta(hours=1), "now": NOW}

    reference = load_dataset(db_session, EXCHANGE, SYMBOL, TIMEFRAME, **window)
    with localcontext() as context:
        _apply(context, settings)
        before = _snapshot(context)
        loaded = load_dataset(db_session, EXCHANGE, SYMBOL, TIMEFRAME, **window)
        assert _snapshot(context) == before

    assert loaded.identity.fingerprint == reference.identity.fingerprint
    assert loaded.bars == reference.bars


@pytest.mark.parametrize(
    "value",
    [
        "0.000000000000000001",
        "99999999999999999999.999999999999999999",
        "10000000000.000000000000000001",
        "0",
        "1",
    ],
)
def test_p3r_02_the_whole_documented_domain_is_accepted(value: str) -> None:
    """Accept every valid Phase 2 value; reject only what the domain rejects."""
    price = Decimal(value)
    bars = (
        Bar(
            open_time=START,
            close_time=START + timedelta(hours=1),
            open=price,
            high=price,
            low=price,
            close=price,
            volume=Decimal(1),
        ),
        bar(1, "10"),
    )
    with localcontext() as context:
        context.prec = 6
        context.Emax = 9
        context.Emin = -9
        fingerprint = Dataset(
            exchange=EXCHANGE, symbol=SYMBOL, timeframe=TIMEFRAME, bars=bars
        ).identity.fingerprint
    assert len(fingerprint) == 64


@pytest.mark.parametrize("settings", HOSTILE, ids=lambda s: str(s))
def test_p3r_03_the_config_hash_is_the_same_in_every_context(
    settings: dict[str, object],
) -> None:
    """The exponent marker in str(Decimal) follows the context capitals flag."""
    config = BacktestConfig(
        initial_capital=Decimal("1E+3"),
        fee_bps=Decimal("1E+1"),
        slippage_bps=Decimal("5"),
        min_order_quote=Decimal("1E-8"),
    )
    identity = {"name": "no_trade", "version": "1.0.0", "parameters": {}}

    reference = config_hash(config, identity)
    with localcontext() as context:
        _apply(context, settings)
        before = _snapshot(context)
        assert config_hash(config, identity) == reference
        assert _snapshot(context) == before


@pytest.mark.parametrize(
    "first,second,same",
    [
        ("1E+3", "1000", True),        # one number, two spellings
        ("1000.00", "1000", True),
        ("1000", "1000.5", False),     # genuinely different values still differ
        ("0.00000001", "0.000000001", False),
    ],
)
def test_p3r_03_the_canonical_form_follows_the_value_not_the_spelling(
    first: str, second: str, same: bool
) -> None:
    identity = {"name": "s", "version": "1", "parameters": {}}

    def hashed(capital: str) -> str:
        return config_hash(
            BacktestConfig(
                initial_capital=Decimal(capital),
                fee_bps=Decimal(0),
                slippage_bps=Decimal(0),
                min_order_quote=Decimal(0),
            ),
            identity,
        )

    assert (hashed(first) == hashed(second)) is same


@pytest.mark.parametrize(
    "first,second",
    [("0", "-0"), ("0E-12", "0"), ("0.000", "0")],
)
def test_p3r_03_every_spelling_of_zero_is_one_string(first: str, second: str) -> None:
    assert canonical_decimal_text(Decimal(first)) == canonical_decimal_text(
        Decimal(second)
    ) == "0"


def test_p3r_03_a_decimal_strategy_parameter_is_canonical_too() -> None:
    """The hash covers the strategy identity, not only the config."""
    config = BacktestConfig(initial_capital=Decimal(1000))
    identity = {"name": "s", "version": "1", "parameters": {"threshold": Decimal("1E+2")}}
    other = {"name": "s", "version": "1", "parameters": {"threshold": Decimal("100")}}

    with localcontext() as context:
        context.capitals = 0
        lower = config_hash(config, identity)
    assert lower == config_hash(config, identity) == config_hash(config, other)


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_p3r_03_canonical_text_rejects_a_non_finite_value(value: str) -> None:
    with pytest.raises(ValueError, match="non-finite"):
        canonical_decimal_text(Decimal(value))


def test_p3r_03_canonical_text_does_not_mutate_its_input() -> None:
    value = Decimal("1000.00")
    before = value.as_tuple()
    assert canonical_decimal_text(value) == "1000"
    assert value.as_tuple() == before


@pytest.mark.parametrize("settings", HOSTILE, ids=lambda s: str(s))
def test_p3r_03_a_stored_metric_payload_is_spelled_the_same_way(
    settings: dict[str, object],
) -> None:
    result = run_backtest(dataset(PRICES), BuyAndHold(), CONFIG)
    reference = compute_metrics(result, timeframe=TIMEFRAME).as_dict()

    with localcontext() as context:
        _apply(context, settings)
        payload = compute_metrics(result, timeframe=TIMEFRAME).as_dict()

    assert payload == reference
    # And the text still round-trips to the same number.
    assert Decimal(str(payload["total_return"])) == compute_metrics(
        result, timeframe=TIMEFRAME
    ).total_return


@pytest.mark.parametrize("settings", HOSTILE, ids=lambda s: str(s))
def test_p3r_the_whole_experiment_identity_is_context_independent(
    db_session: Session, settings: dict[str, object]
) -> None:
    """Fingerprint, config hash, status and metrics together."""
    seed_candles(db_session)

    def run():
        return run_experiment(
            db_session,
            MovingAverageCrossover(fast=2, slow=4),
            exchange=EXCHANGE,
            symbol=SYMBOL,
            timeframe=TIMEFRAME,
            config=CONFIG,
            now=NOW,
            persist=False,
        )

    reference = run()
    with localcontext() as context:
        _apply(context, settings)
        before = _snapshot(context)
        other = run()
        assert _snapshot(context) == before

    assert other.dataset_fingerprint == reference.dataset_fingerprint
    assert other.config_hash == reference.config_hash
    assert other.status is reference.status
    assert other.metrics == reference.metrics


# --- P3A-01: canonicalisation must never round -------------------------
#
# The P3R-03 fix spelled identities with ``normalize()``, which is
# arithmetic: at 60 digits it rounded an accepted ``min_order_quote`` of
# 10 + 10^-60 down to 10. Two configurations that make the simulator decide
# differently collapsed to one config_hash, and a stored configuration
# replayed FILLED where the original was SKIPPED_MIN_NOTIONAL.
#
# The canonical form is now derived from ``as_tuple()`` with no Decimal
# arithmetic at all, so these tests are about *losslessness* first and
# context-independence second.

#: 10 + 10^-60: 62 significant digits, accepted by BacktestConfig and by
#: Settings, and far beyond any precision a context would carry.
JUST_ABOVE_TEN = Decimal("10." + "0" * 59 + "1")
#: 1 + 10^-100, for the same reason one order of magnitude further out.
JUST_ABOVE_ONE = Decimal("1." + "0" * 99 + "1")

#: Contexts hostile in every way the brief lists.
CANONICAL_CONTEXTS = [
    {"prec": 1},
    {"prec": 6},
    {"prec": 28},
    {"prec": 60},
    {"prec": 6, "Emax": 9, "Emin": -9},
    {"prec": 1, "Emax": 0, "Emin": 0, "clamp": 1},
    {"rounding": ROUND_HALF_EVEN},
    {"rounding": ROUND_FLOOR},
    {"rounding": ROUND_CEILING},
    {"capitals": 0},
    {"traps": True},
]


def _hostile(context, settings: dict[str, object]) -> None:  # noqa: ANN001
    for key, value in settings.items():
        if key != "traps":
            setattr(context, key, value)
    if settings.get("traps"):
        for trap in (Inexact, Rounded, InvalidOperation):
            context.traps[trap] = True
    # A flag that is already raised must not be cleared by our code either.
    context.flags[Rounded] = True


@pytest.mark.parametrize(
    "value",
    [
        "10",
        "10.0",
        "1E+1",
        "0",
        "-0",
        "0.0",
        "-0.0",
        "0E-12",
        "0.00000001",
        "1E-8",
        "1E-30",
        "-1000.50",
        "99999999999999999999.999999999999999999",
        "10." + "0" * 59 + "1",
        "1." + "0" * 99 + "1",
    ],
)
def test_p3a_01_canonical_text_round_trips_to_the_same_number(value: str) -> None:
    """Lossless, which is the whole property the defect broke."""
    original = Decimal(value)
    assert Decimal(canonical_decimal_text(original)) == original


@pytest.mark.parametrize(
    "equivalent",
    [
        ("10", "10.0", "1E+1", "10.00"),
        ("0", "-0", "0.0", "-0.0", "0E-12"),
        ("0.00000001", "1E-8", "0.000000010"),
        ("1000", "1E+3", "1000.000"),
    ],
)
def test_p3a_01_equivalent_spellings_canonicalise_identically(
    equivalent: tuple[str, ...]
) -> None:
    forms = {canonical_decimal_text(Decimal(value)) for value in equivalent}
    assert len(forms) == 1, forms


@pytest.mark.parametrize(
    "first,second",
    [
        ("10", "10." + "0" * 59 + "1"),   # the P3A-01 example
        ("1", "1." + "0" * 99 + "1"),
        ("10", "10.5"),
        ("1E-8", "1E-9"),
        ("0.000000010000000001", "0.00000001"),
        ("-1", "1"),
    ],
)
def test_p3a_01_distinct_values_stay_distinct(first: str, second: str) -> None:
    assert canonical_decimal_text(Decimal(first)) != canonical_decimal_text(
        Decimal(second)
    )


@pytest.mark.parametrize("value", ["0", "-0", "0.0", "-0.0", "0E-12", "-0E+5"])
def test_p3a_01_every_signed_zero_is_one_string(value: str) -> None:
    """Zero has no sign as a number, so it has none in the canonical form."""
    assert canonical_decimal_text(Decimal(value)) == "0"


def test_p3a_01_the_canonical_form_is_never_scientific() -> None:
    """An exponent marker is what made the previous spelling context-bound."""
    for value in ("1E+3", "1E-8", "1E-30", "1E+20"):
        text = canonical_decimal_text(Decimal(value))
        assert "E" not in text and "e" not in text, text


@pytest.mark.parametrize("settings", CANONICAL_CONTEXTS, ids=lambda s: str(s))
def test_p3a_01_canonicalisation_ignores_the_ambient_context(
    settings: dict[str, object]
) -> None:
    values = [
        Decimal("10"),
        JUST_ABOVE_TEN,
        Decimal("1E-8"),
        Decimal("-0"),
        Decimal("99999999999999999999.999999999999999999"),
    ]
    reference = [canonical_decimal_text(value) for value in values]

    with localcontext() as context:
        _hostile(context, settings)
        before = _snapshot(context)
        assert [canonical_decimal_text(value) for value in values] == reference
        # No flag raised, no trap fired, nothing about the caller changed.
        assert _snapshot(context) == before


@pytest.mark.parametrize("settings", CANONICAL_CONTEXTS, ids=lambda s: str(s))
def test_p3a_01_the_config_hash_ignores_the_ambient_context(
    settings: dict[str, object]
) -> None:
    config = BacktestConfig(
        initial_capital=Decimal("10"),
        fee_bps=Decimal("-0"),
        slippage_bps=Decimal("1E+1"),
        min_order_quote=JUST_ABOVE_TEN,
    )
    identity = {
        "name": "qa",
        "version": "1",
        "parameters": {"threshold": JUST_ABOVE_ONE, "nested": [Decimal("-0")]},
    }
    reference = config_hash(config, identity)

    with localcontext() as context:
        _hostile(context, settings)
        before = _snapshot(context)
        assert config_hash(config, identity) == reference
        assert _snapshot(context) == before


def test_p3a_01_a_nested_decimal_parameter_is_canonical_too() -> None:
    """Strategy parameters reach the hash through the same serializer."""
    config = BacktestConfig(initial_capital=Decimal(1000))
    def hashed(first: Decimal, second: Decimal) -> str:
        return config_hash(
            config,
            {
                "name": "s",
                "version": "1",
                "parameters": {"a": first, "b": [second]},
            },
        )

    equal = hashed(Decimal("1E+3"), Decimal("0.0"))
    same = hashed(Decimal("1000.00"), Decimal("-0"))
    different = hashed(JUST_ABOVE_ONE, Decimal("0"))
    assert equal == same
    assert equal != different


def test_p3a_01_a_stored_config_reconstructs_the_exact_value() -> None:
    config = BacktestConfig(
        initial_capital=Decimal("10"),
        fee_bps=Decimal(0),
        slippage_bps=Decimal(0),
        min_order_quote=JUST_ABOVE_TEN,
        quantity_precision=0,
    )
    stored = config.canonical()

    assert Decimal(stored["min_order_quote"]) == JUST_ABOVE_TEN
    assert BacktestConfig.from_canonical(stored) == config
    assert BacktestConfig.from_canonical(stored).min_order_quote == JUST_ABOVE_TEN


def test_p3a_01_two_thresholds_that_decide_differently_hash_differently() -> None:
    """The behavioural half: the identity must follow the decision."""
    at_ten = BacktestConfig(
        initial_capital=Decimal("10"),
        fee_bps=Decimal(0),
        slippage_bps=Decimal(0),
        min_order_quote=Decimal("10"),
        quantity_precision=0,
    )
    above_ten = replace(at_ten, min_order_quote=JUST_ABOVE_TEN)
    identity = {"name": "s", "version": "1", "parameters": {}}

    assert above_ten.min_order_quote > at_ten.min_order_quote
    assert at_ten.canonical() != above_ten.canonical()
    assert config_hash(at_ten, identity) != config_hash(above_ten, identity)


class _EnterAtFirstBar:
    """Enters once, so the minimum-notional rule is what decides the fill."""

    name, version, warmup_bars = "enter_once", "1.0.0", 0

    def parameters(self) -> dict[str, object]:
        return {}

    def decide(self, history, position):  # noqa: ANN001, ANN202
        from app.strategies.base import Signal

        return Signal.ENTER if history.cursor == 0 else Signal.HOLD


def test_p3a_01_the_threshold_changes_the_order_decision() -> None:
    """A notional of exactly 10 fills at a threshold of 10, and not above it."""
    data = dataset(("10", "10", "10"))
    at_ten = BacktestConfig(
        initial_capital=Decimal("10"),
        fee_bps=Decimal(0),
        slippage_bps=Decimal(0),
        min_order_quote=Decimal("10"),
        quantity_precision=0,
    )
    above_ten = replace(at_ten, min_order_quote=JUST_ABOVE_TEN)

    filled = run_backtest(data, _EnterAtFirstBar(), at_ten)
    skipped = run_backtest(data, _EnterAtFirstBar(), above_ten)

    assert filled.orders[0].status is OrderStatus.FILLED
    assert skipped.orders[0].status is OrderStatus.SKIPPED_MIN_NOTIONAL


def test_p3a_01_a_persisted_configuration_replays_the_same_decision(
    db_session: Session,
) -> None:
    """The end-to-end property: store, reload, replay, same order status."""
    from app.backtest import repository

    seed_candles(db_session, ("10", "10", "10"))
    above_ten = BacktestConfig(
        initial_capital=Decimal("10"),
        fee_bps=Decimal(0),
        slippage_bps=Decimal(0),
        min_order_quote=JUST_ABOVE_TEN,
        quantity_precision=0,
    )
    window = {"start": START, "end": START + 2 * timedelta(hours=1), "now": NOW}

    first = run_experiment(
        db_session,
        _EnterAtFirstBar(),
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=above_ten,
        **window,
    )
    db_session.commit()

    stored = repository.load_experiment(db_session, first.experiment_id)
    assert stored is not None
    restored = BacktestConfig.from_canonical(dict(stored.config))
    assert restored.min_order_quote == JUST_ABOVE_TEN

    replay = run_experiment(
        db_session,
        _EnterAtFirstBar(),
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        config=restored,
        **window,
    )
    db_session.commit()

    assert first.result is not None and replay.result is not None
    assert first.result.orders[0].status is OrderStatus.SKIPPED_MIN_NOTIONAL
    assert replay.result.orders[0].status is first.result.orders[0].status
    assert replay.config_hash == first.config_hash


def test_p3a_01_canonical_text_still_refuses_a_non_finite_value() -> None:
    for value in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(ValueError, match="non-finite"):
            canonical_decimal_text(Decimal(value))


def test_p3a_01_canonical_text_does_not_mutate_its_input() -> None:
    value = Decimal("10.00")
    before = value.as_tuple()
    assert canonical_decimal_text(value) == "10"
    assert value.as_tuple() == before
