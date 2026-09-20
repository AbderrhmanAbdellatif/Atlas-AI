"""Deterministic benchmark strategies.

These exist to verify the framework, and to give a later hypothesis
something to be compared against. They are engineering fixtures, **not
investment recommendations**, and none of them is expected to be profitable.

All three are pure functions of the visible history plus the current
position, with integer/Decimal parameters only - no randomness, no clock, no
floating point.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from app.backtest.bars import BarHistory, PositionView
from app.strategies.base import Signal


class BuyAndHold:
    """Enter on the first decidable bar, then never act again.

    The reference point every other result is read against: it is what an
    investor who did nothing would have got, including the fees and slippage
    of the single entry. Because it runs through the same engine as the
    strategy under test, the comparison cannot be flattered by a different
    fee assumption.
    """

    name = "buy_and_hold"
    version = "1.0.0"
    warmup_bars = 0

    def parameters(self) -> Mapping[str, object]:
        return {}

    def decide(self, history: BarHistory, position: PositionView) -> Signal:
        if position.is_open:
            return Signal.HOLD
        # An ENTER on the last bar cannot be filled (there is no next bar to
        # open), and the engine records that rather than inventing a price.
        return Signal.ENTER


class NoTrade:
    """Never trade. The floor: capital, minus nothing.

    Its value is diagnostic - a framework that reports a non-zero return,
    any fees, or any exposure for this strategy has a bug in the accounting
    rather than in a strategy.
    """

    name = "no_trade"
    version = "1.0.0"
    warmup_bars = 0

    def parameters(self) -> Mapping[str, object]:
        return {}

    def decide(self, history: BarHistory, position: PositionView) -> Signal:
        return Signal.HOLD


class MovingAverageCrossover:
    """Long while the fast mean is above the slow mean.

    The textbook baseline, included because it actually exercises the
    machinery the other two do not: repeated entries and exits, so trade
    matching, fees on both sides, turnover and exposure all get non-trivial
    values.

    Means are computed over **closed** bars only, from the history view, so
    the indicator cannot be contaminated by a bar the decision could not
    see. They are exact rational means of Decimals - no float, and no
    incremental accumulator whose value would depend on how many bars had
    been processed before it.
    """

    name = "sma_crossover"
    version = "1.0.0"

    def __init__(self, fast: int = 3, slow: int = 8) -> None:
        if fast < 1 or slow < 1:
            raise ValueError("window lengths must be positive")
        if fast >= slow:
            raise ValueError(f"fast window {fast} must be shorter than slow window {slow}")
        self.fast = fast
        self.slow = slow
        # One extra bar so the first decision has a full slow window *and* a
        # previous value to compare against; a crossover is a change, and a
        # strategy that cannot see the previous state cannot detect one.
        self.warmup_bars = slow

    def parameters(self) -> Mapping[str, object]:
        return {"fast": self.fast, "slow": self.slow}

    @staticmethod
    def _mean(values: tuple[Decimal, ...]) -> Decimal:
        return sum(values, start=Decimal(0)) / Decimal(len(values))

    def decide(self, history: BarHistory, position: PositionView) -> Signal:
        if len(history) < self.slow:
            return Signal.HOLD
        closes = history.closes()
        fast_mean = self._mean(closes[-self.fast :])
        slow_mean = self._mean(closes[-self.slow :])
        if fast_mean > slow_mean:
            return Signal.HOLD if position.is_open else Signal.ENTER
        if fast_mean < slow_mean:
            return Signal.EXIT if position.is_open else Signal.HOLD
        # Exactly equal means: no evidence either way, so no action. Picking
        # a side here would make the result depend on a tie that arithmetic,
        # not the market, produced.
        return Signal.HOLD
