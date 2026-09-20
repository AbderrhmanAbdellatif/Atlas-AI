"""Metric definitions.

Every number here is defined in one place and computed in exact `Decimal`
arithmetic, because a metric whose definition is implicit is a metric two
people will read differently. The definitions are repeated in
docs/phase-3.md §8 and must stay in step with this module.

Two rules the whole module obeys:

* **A metric that cannot be computed is ``None``, never 0.** A Sharpe ratio
  with a zero standard deviation is undefined; reporting it as 0 invents an
  answer, and 0 happens to look like "mediocre" rather than "not
  applicable".
* **These are descriptions of a past simulation.** Nothing here is a
  forecast, and no caller is permitted to present it as one.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.backtest.config import canonical_decimal_text, deterministic
from app.backtest.engine import BacktestResult, EquityPoint, TradeRecord
from app.collectors.timeframes import timeframe_delta

#: Metrics are reported at 12 decimal places: enough that a basis point of a
#: basis point is visible, few enough that two runs cannot differ in a digit
#: nobody meant to compare.
METRIC_SCALE = 12
METRIC_QUANTUM = Decimal(1).scaleb(-METRIC_SCALE)

SECONDS_PER_YEAR = Decimal(365 * 24 * 60 * 60)


def quantize_metric(value: Decimal) -> Decimal:
    with deterministic():
        return value.quantize(METRIC_QUANTUM, rounding=ROUND_HALF_UP)


def bars_per_year(timeframe: str) -> Decimal:
    """Bars in a 365-day year, for annualising volatility and Sharpe.

    365 days, not 252 trading days: crypto spot markets do not close, so
    there is no weekend to exclude. Stated explicitly because the choice
    changes every annualised number by ~20%.
    """
    with deterministic():
        seconds = Decimal(str(timeframe_delta(timeframe).total_seconds()))
        return SECONDS_PER_YEAR / seconds


def _bar_returns(curve: Sequence[EquityPoint]) -> list[Decimal]:
    """Simple per-bar returns of the equity curve.

    Simple, not logarithmic: they are what the drawdown and the trade
    arithmetic use, so mixing in log returns would make two metrics in the
    same report answer slightly different questions.
    """
    returns: list[Decimal] = []
    with deterministic():
        for previous, current in zip(curve, curve[1:], strict=False):
            if previous.equity == 0:
                # Total loss: the next return is undefined rather than
                # infinite, and it is dropped rather than guessed.
                continue
            returns.append(current.equity / previous.equity - Decimal(1))
    return returns


def _mean(values: Sequence[Decimal]) -> Decimal:
    with deterministic():
        return sum(values, start=Decimal(0)) / Decimal(len(values))


def _sample_stdev(values: Sequence[Decimal]) -> Decimal | None:
    """Sample standard deviation (n - 1), or ``None`` below two points."""
    if len(values) < 2:
        return None
    with deterministic():
        average = _mean(values)
        variance = sum(((value - average) ** 2 for value in values), start=Decimal(0)) / Decimal(
            len(values) - 1
        )
        if variance < 0:  # pragma: no cover - defensive; squares are non-negative
            return None
        return variance.sqrt()


def max_drawdown(curve: Sequence[EquityPoint]) -> Decimal:
    """Largest peak-to-trough decline, as a non-negative fraction.

    Measured on bar-close equity, so an intrabar excursion the data cannot
    describe is not claimed as a drawdown.
    """
    peak = Decimal(0)
    worst = Decimal(0)
    with deterministic():
        for point in curve:
            if point.equity > peak:
                peak = point.equity
            if peak > 0:
                decline = (peak - point.equity) / peak
                if decline > worst:
                    worst = decline
    return worst


@dataclass(frozen=True, slots=True)
class Metrics:
    """The computed metric set. ``None`` means undefined, never zero."""

    total_return: Decimal
    benchmark_return: Decimal | None
    excess_return: Decimal | None
    final_equity: Decimal
    initial_capital: Decimal
    bars: int
    trades: int
    wins: int
    losses: int
    win_rate: Decimal | None
    average_trade_return: Decimal | None
    max_drawdown: Decimal
    volatility: Decimal | None
    sharpe_ratio: Decimal | None
    exposure: Decimal
    turnover: Decimal
    fees_paid: Decimal
    open_position_at_end: bool
    orders_filled: int
    orders_not_filled: int

    def as_dict(self) -> dict[str, Any]:
        """JSON-ready, decimals as canonical exact text so a metric replays.

        Canonical rather than ``str()``: the exponent marker in
        ``str(Decimal("0E-12"))`` follows the caller's ``capitals`` flag, so
        two runs of the same experiment could store metric text that differs
        without any number differing (the P3R-03 class of defect). The value
        is unchanged - ``Decimal(text) == value`` - only its spelling is
        fixed.
        """

        def text(value: Decimal | None) -> str | None:
            return None if value is None else canonical_decimal_text(value)

        return {
            "total_return": text(self.total_return),
            "benchmark_return": text(self.benchmark_return),
            "excess_return": text(self.excess_return),
            "final_equity": text(self.final_equity),
            "initial_capital": text(self.initial_capital),
            "bars": self.bars,
            "trades": self.trades,
            "wins": self.wins,
            "losses": self.losses,
            "win_rate": text(self.win_rate),
            "average_trade_return": text(self.average_trade_return),
            "max_drawdown": text(self.max_drawdown),
            "volatility": text(self.volatility),
            "sharpe_ratio": text(self.sharpe_ratio),
            "exposure": text(self.exposure),
            "turnover": text(self.turnover),
            "fees_paid": text(self.fees_paid),
            "open_position_at_end": self.open_position_at_end,
            "orders_filled": self.orders_filled,
            "orders_not_filled": self.orders_not_filled,
            "definitions": "docs/phase-3.md section 8",
            "disclaimer": (
                "Historical simulation on stored public market data. "
                "Not a prediction of future performance."
            ),
        }


def _closed(trades: Sequence[TradeRecord]) -> list[TradeRecord]:
    return [trade for trade in trades if not trade.open_at_end]


def compute_metrics(
    result: BacktestResult,
    *,
    timeframe: str,
    benchmark_return: Decimal | None = None,
) -> Metrics:
    """Derive the metric set from one run's fills and equity curve."""
    curve = result.equity_curve
    if not curve:  # pragma: no cover - a Dataset guarantees at least 2 bars
        raise ValueError("cannot compute metrics without an equity curve")

    # Everything below - including the annualisation factor, which used to be
    # computed outside any managed context and made volatility and Sharpe
    # depend on the caller's ambient precision (P3-01) - runs inside the one
    # declared context.
    with deterministic():
        closed = _closed(result.trades)
        returns = _bar_returns(curve)
        stdev = _sample_stdev(returns)
        annualiser = bars_per_year(timeframe).sqrt()

        total_return = result.final_equity / result.initial_capital - Decimal(1)
        excess = None if benchmark_return is None else total_return - benchmark_return
        win_count = sum(1 for trade in closed if trade.is_win)
        loss_count = sum(1 for trade in closed if trade.is_loss)
        win_rate = Decimal(win_count) / Decimal(len(closed)) if closed else None
        average_trade = (
            sum((trade.return_fraction for trade in closed), start=Decimal(0))
            / Decimal(len(closed))
            if closed
            else None
        )
        exposure = Decimal(result.bars_in_position) / Decimal(len(curve))
        turnover = result.filled_notional / result.initial_capital
        volatility = None if stdev is None else stdev * annualiser
        # None, not 0: dividing by a zero standard deviation is undefined,
        # and a constant equity curve has no risk to adjust for.
        undefined = stdev is None or stdev == 0
        sharpe = None if undefined else (_mean(returns) / stdev) * annualiser

    return Metrics(
        total_return=quantize_metric(total_return),
        benchmark_return=None if benchmark_return is None else quantize_metric(benchmark_return),
        excess_return=None if excess is None else quantize_metric(excess),
        final_equity=result.final_equity,
        initial_capital=result.initial_capital,
        bars=len(curve),
        trades=len(closed),
        wins=win_count,
        losses=loss_count,
        win_rate=None if win_rate is None else quantize_metric(win_rate),
        average_trade_return=None if average_trade is None else quantize_metric(average_trade),
        max_drawdown=quantize_metric(max_drawdown(curve)),
        volatility=None if volatility is None else quantize_metric(volatility),
        sharpe_ratio=None if sharpe is None else quantize_metric(sharpe),
        exposure=quantize_metric(exposure),
        turnover=quantize_metric(turnover),
        fees_paid=result.fees_paid,
        open_position_at_end=result.final_quantity > 0,
        orders_filled=len(result.filled_orders),
        orders_not_filled=len(result.orders) - len(result.filled_orders),
    )
