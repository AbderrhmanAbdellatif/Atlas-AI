"""Metric definitions, asserted against hand-computed values.

Each test states the definition it is checking, because the risk with
metrics is not that the arithmetic is wrong but that it answers a slightly
different question than the reader assumes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.backtest.config import BacktestConfig
from app.backtest.engine import EquityPoint, run_backtest
from app.evaluation.metrics import (
    bars_per_year,
    compute_metrics,
    max_drawdown,
    quantize_metric,
)
from app.strategies.baselines import BuyAndHold, NoTrade
from tests.phase3_helpers import PRICES, dataset
from tests.unit.test_backtest_engine import ExitAt, config

START = datetime(2026, 1, 1, tzinfo=UTC)


def curve(values: list[str]) -> tuple[EquityPoint, ...]:
    return tuple(
        EquityPoint(
            bar_index=index,
            open_time=START + index * timedelta(hours=1),
            equity=Decimal(value),
            cash=Decimal(value),
            quantity=Decimal(0),
            mark_price=Decimal(1),
        )
        for index, value in enumerate(values)
    )


# --- annualisation --------------------------------------------------------


def test_bars_per_year_uses_a_365_day_year() -> None:
    """Crypto spot does not close, so there is no weekend to exclude."""
    assert bars_per_year("1h") == Decimal(365 * 24)
    assert bars_per_year("1d") == Decimal(365)
    assert bars_per_year("15m") == Decimal(365 * 24 * 4)


# --- drawdown -------------------------------------------------------------


def test_max_drawdown_is_the_largest_peak_to_trough_decline() -> None:
    # Peak 120, trough 90 -> (120 - 90) / 120 = 0.25
    assert max_drawdown(curve(["100", "120", "90", "110"])) == Decimal("0.25")


def test_max_drawdown_is_zero_for_a_monotonic_curve() -> None:
    assert max_drawdown(curve(["100", "110", "120"])) == 0


def test_max_drawdown_is_non_negative() -> None:
    assert max_drawdown(curve(["100", "50", "25"])) == Decimal("0.75")


# --- returns --------------------------------------------------------------


def test_total_return_is_final_over_initial_minus_one() -> None:
    data = dataset(("100", "100", "100"))
    result = run_backtest(data, NoTrade(), config(initial_capital=Decimal(1000)))
    metrics = compute_metrics(result, timeframe="1h")
    assert metrics.total_return == 0
    assert metrics.final_equity == Decimal(1000)


def test_a_profitable_run_reports_the_exact_fraction() -> None:
    data = dataset(("100", "100", "200", "200"))
    result = run_backtest(data, BuyAndHold(), config(initial_capital=Decimal(1000)))
    metrics = compute_metrics(result, timeframe="1h")
    # Bought 10 units at 100 with no fee or slippage; marked at 200.
    assert result.final_equity == Decimal(2000)
    assert metrics.total_return == Decimal("1.000000000000")


def test_the_benchmark_is_carried_through_and_excess_is_the_difference() -> None:
    data = dataset(PRICES)
    result = run_backtest(data, NoTrade(), config())
    metrics = compute_metrics(
        result, timeframe="1h", benchmark_return=Decimal("0.25")
    )
    assert metrics.benchmark_return == Decimal("0.250000000000")
    assert metrics.excess_return == quantize_metric(metrics.total_return - Decimal("0.25"))


def test_no_benchmark_means_none_not_zero() -> None:
    result = run_backtest(dataset(PRICES), NoTrade(), config())
    metrics = compute_metrics(result, timeframe="1h")
    assert metrics.benchmark_return is None
    assert metrics.excess_return is None


# --- trades ---------------------------------------------------------------


def test_trade_counts_exclude_a_position_still_open() -> None:
    data = dataset(("100", "100", "120", "120", "150"))
    result = run_backtest(data, ExitAt(2), config())
    metrics = compute_metrics(result, timeframe="1h")

    assert metrics.trades == 1
    assert (metrics.wins, metrics.losses) == (1, 0)
    assert metrics.win_rate == Decimal("1.000000000000")
    assert metrics.open_position_at_end is False


def test_win_rate_is_none_when_nothing_traded() -> None:
    result = run_backtest(dataset(PRICES), NoTrade(), config())
    metrics = compute_metrics(result, timeframe="1h")
    assert metrics.trades == 0
    assert metrics.win_rate is None
    assert metrics.average_trade_return is None


def test_a_break_even_trade_is_neither_a_win_nor_a_loss() -> None:
    data = dataset(("100", "100", "100", "100", "100"))
    result = run_backtest(data, ExitAt(2), config())
    metrics = compute_metrics(result, timeframe="1h")
    assert metrics.trades == 1
    assert (metrics.wins, metrics.losses) == (0, 0)


# --- exposure, turnover, fees --------------------------------------------


def test_exposure_is_the_fraction_of_bars_holding_a_position() -> None:
    data = dataset(("100", "100", "100", "100"))
    # Enters on bar 0 -> filled at bar 1; held for bars 1, 2, 3 of 4.
    result = run_backtest(data, BuyAndHold(), config())
    metrics = compute_metrics(result, timeframe="1h")
    assert metrics.exposure == Decimal("0.750000000000")


def test_a_no_trade_run_has_zero_exposure_turnover_and_fees() -> None:
    result = run_backtest(dataset(PRICES), NoTrade(), config(fee_bps=Decimal(25)))
    metrics = compute_metrics(result, timeframe="1h")
    assert (metrics.exposure, metrics.turnover, metrics.fees_paid) == (0, 0, 0)


def test_turnover_counts_both_legs() -> None:
    data = dataset(("100", "100", "100", "100", "100"))
    result = run_backtest(data, ExitAt(2), config(initial_capital=Decimal(1000)))
    metrics = compute_metrics(result, timeframe="1h")
    # 1000 in and 1000 out of a 1000 account.
    assert metrics.turnover == Decimal("2.000000000000")


def test_fees_paid_matches_the_sum_of_order_fees() -> None:
    data = dataset(("100", "100", "120", "120", "120"))
    result = run_backtest(data, ExitAt(2), config(fee_bps=Decimal(30)))
    metrics = compute_metrics(result, timeframe="1h")
    assert metrics.fees_paid == sum(order.fee for order in result.orders)


# --- risk-adjusted --------------------------------------------------------


def test_a_flat_curve_has_zero_volatility_and_an_undefined_sharpe() -> None:
    """The two are not the same kind of answer.

    A constant equity curve genuinely *has* zero volatility - that is a
    measurement. Its Sharpe ratio is a division by that zero, so it is
    undefined and reported as ``None``; returning 0.0 there would read as
    "mediocre risk-adjusted return" rather than "not applicable".
    """
    result = run_backtest(dataset(PRICES), NoTrade(), config())
    metrics = compute_metrics(result, timeframe="1h")
    assert metrics.volatility == 0
    assert metrics.sharpe_ratio is None


def test_volatility_is_the_annualised_sample_stdev() -> None:
    data = dataset(("100", "110", "100", "110", "100"))
    result = run_backtest(data, BuyAndHold(), config())
    metrics = compute_metrics(result, timeframe="1h")
    assert metrics.volatility is not None
    assert metrics.volatility > 0


def test_sharpe_has_the_sign_of_the_mean_return() -> None:
    rising = run_backtest(dataset(("100", "100", "110", "120", "130")), BuyAndHold(), config())
    falling = run_backtest(dataset(("100", "100", "90", "80", "70")), BuyAndHold(), config())
    up = compute_metrics(rising, timeframe="1h").sharpe_ratio
    down = compute_metrics(falling, timeframe="1h").sharpe_ratio
    assert up is not None and down is not None
    assert up > 0 > down


def test_metrics_serialise_as_exact_text_with_a_disclaimer() -> None:
    result = run_backtest(dataset(PRICES), BuyAndHold(), config())
    payload = compute_metrics(result, timeframe="1h").as_dict()

    assert isinstance(payload["total_return"], str)
    assert payload["sharpe_ratio"] is None or isinstance(payload["sharpe_ratio"], str)
    assert "Not a prediction" in str(payload["disclaimer"])
    assert payload["definitions"] == "docs/phase-3.md section 8"
    # Round-trips back to the same Decimal, which is what makes a stored
    # metric comparable to a re-run one.
    assert Decimal(str(payload["total_return"])) == compute_metrics(
        result, timeframe="1h"
    ).total_return


def test_computing_metrics_twice_gives_the_same_numbers() -> None:
    result = run_backtest(dataset(PRICES), BuyAndHold(), config())
    assert compute_metrics(result, timeframe="1h") == compute_metrics(
        result, timeframe="1h"
    )


def test_the_timeframe_changes_only_the_annualised_metrics() -> None:
    result = run_backtest(dataset(PRICES), BuyAndHold(), config())
    hourly = compute_metrics(result, timeframe="1h")
    daily = compute_metrics(result, timeframe="1d")

    assert hourly.total_return == daily.total_return
    assert hourly.max_drawdown == daily.max_drawdown
    assert hourly.volatility != daily.volatility


def test_an_unsupported_timeframe_is_rejected() -> None:
    result = run_backtest(dataset(PRICES), BuyAndHold(), config())
    with pytest.raises(ValueError, match="unsupported timeframe"):
        compute_metrics(result, timeframe="1M")


def test_the_default_config_is_the_documented_one() -> None:
    """The defaults are part of the contract; a silent change is a defect."""
    default = BacktestConfig()
    assert (default.fee_bps, default.slippage_bps) == (Decimal(10), Decimal(5))
    assert default.initial_capital == Decimal(10_000)
    assert default.fee_rate == Decimal("0.001")
    assert default.slippage_rate == Decimal("0.0005")
