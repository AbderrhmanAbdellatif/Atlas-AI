"""The benchmark strategies, and the contract they are examples of.

These strategies are engineering fixtures: the assertions are about
determinism and about what a strategy is *not* allowed to reach, not about
profitability.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.backtest.bars import BarHistory, LookAheadError, PositionView
from app.strategies.base import Signal, Strategy, describe
from app.strategies.baselines import BuyAndHold, MovingAverageCrossover, NoTrade
from tests.phase3_helpers import PRICES, bars

SERIES = bars(PRICES)
FLAT = PositionView.flat()
LONG = PositionView(quantity=Decimal(1), average_entry_price=Decimal(100), bars_held=1)


def history(cursor: int) -> BarHistory:
    return BarHistory(SERIES, cursor)


# --- the contract ---------------------------------------------------------


@pytest.mark.parametrize(
    "strategy", [BuyAndHold(), NoTrade(), MovingAverageCrossover()], ids=lambda s: s.name
)
def test_a_baseline_satisfies_the_strategy_protocol(strategy: Strategy) -> None:
    assert isinstance(strategy, Strategy)
    assert strategy.name and strategy.version
    assert strategy.warmup_bars >= 0
    assert isinstance(strategy.parameters(), dict)


@pytest.mark.parametrize(
    "strategy", [BuyAndHold(), NoTrade(), MovingAverageCrossover()], ids=lambda s: s.name
)
def test_a_decision_is_a_pure_function_of_its_inputs(strategy: Strategy) -> None:
    """Called twice with the same view, it must answer the same thing."""
    for cursor in range(len(SERIES)):
        first = strategy.decide(history(cursor), FLAT)
        second = strategy.decide(history(cursor), FLAT)
        assert first is second


@pytest.mark.parametrize(
    "strategy", [BuyAndHold(), NoTrade(), MovingAverageCrossover()], ids=lambda s: s.name
)
def test_a_strategy_returns_only_signals(strategy: Strategy) -> None:
    signals = {strategy.decide(history(cursor), FLAT) for cursor in range(len(SERIES))}
    assert signals <= set(Signal)


def test_describe_is_stable_and_sorted() -> None:
    identity = describe(MovingAverageCrossover(fast=3, slow=9))
    assert identity == {
        "name": "sma_crossover",
        "version": "1.0.0",
        "warmup_bars": 9,
        "parameters": {"fast": 3, "slow": 9},
    }
    assert list(identity["parameters"]) == sorted(identity["parameters"])  # type: ignore[arg-type]


def test_a_strategy_cannot_see_the_next_bar() -> None:
    """Not a property of these strategies - a property of what they are given."""
    view = history(3)
    with pytest.raises(LookAheadError):
        view[4]


# --- buy and hold ---------------------------------------------------------


def test_buy_and_hold_enters_once_then_holds() -> None:
    strategy = BuyAndHold()
    assert strategy.decide(history(0), FLAT) is Signal.ENTER
    assert strategy.decide(history(0), LONG) is Signal.HOLD
    assert strategy.decide(history(10), LONG) is Signal.HOLD


def test_buy_and_hold_never_exits() -> None:
    strategy = BuyAndHold()
    assert Signal.EXIT not in {
        strategy.decide(history(cursor), LONG) for cursor in range(len(SERIES))
    }


# --- no trade -------------------------------------------------------------


def test_no_trade_always_holds() -> None:
    strategy = NoTrade()
    assert {
        strategy.decide(history(cursor), position)
        for cursor in range(len(SERIES))
        for position in (FLAT, LONG)
    } == {Signal.HOLD}


# --- moving average crossover --------------------------------------------


def test_the_crossover_holds_until_its_slow_window_is_full() -> None:
    strategy = MovingAverageCrossover(fast=3, slow=8)
    for cursor in range(strategy.slow - 1):
        assert strategy.decide(history(cursor), FLAT) is Signal.HOLD


def test_the_crossover_enters_when_the_fast_mean_leads() -> None:
    strategy = MovingAverageCrossover(fast=2, slow=4)
    rising = bars(("10", "20", "30", "40", "50"))
    assert strategy.decide(BarHistory(rising, 4), FLAT) is Signal.ENTER


def test_the_crossover_exits_when_the_fast_mean_lags() -> None:
    strategy = MovingAverageCrossover(fast=2, slow=4)
    falling = bars(("50", "40", "30", "20", "10"))
    assert strategy.decide(BarHistory(falling, 4), LONG) is Signal.EXIT


def test_the_crossover_does_nothing_on_an_exact_tie() -> None:
    """A tie is arithmetic, not evidence; acting on it would be noise."""
    strategy = MovingAverageCrossover(fast=2, slow=4)
    flat_series = bars(("100", "100", "100", "100", "100"))
    assert strategy.decide(BarHistory(flat_series, 4), FLAT) is Signal.HOLD
    assert strategy.decide(BarHistory(flat_series, 4), LONG) is Signal.HOLD


def test_the_crossover_means_are_exact_decimals() -> None:
    """A float mean of 0.1-like prices would drift; this must not."""
    strategy = MovingAverageCrossover(fast=2, slow=3)
    series = bars(("0.1", "0.1", "0.1", "0.1"))
    assert strategy.decide(BarHistory(series, 3), FLAT) is Signal.HOLD
    assert isinstance(strategy._mean((Decimal("0.1"), Decimal("0.2"))), Decimal)
    assert strategy._mean((Decimal("0.1"), Decimal("0.2"))) == Decimal("0.15")


def test_window_lengths_are_validated() -> None:
    with pytest.raises(ValueError, match="shorter than"):
        MovingAverageCrossover(fast=8, slow=8)
    with pytest.raises(ValueError, match="positive"):
        MovingAverageCrossover(fast=0, slow=5)


def test_the_crossover_does_not_read_beyond_its_windows() -> None:
    """A strategy asking for more history than it declared is a bug."""
    strategy = MovingAverageCrossover(fast=2, slow=4)
    view = BarHistory(SERIES, 3)
    assert strategy.decide(view, FLAT) in set(Signal)
    assert len(view) == 4
