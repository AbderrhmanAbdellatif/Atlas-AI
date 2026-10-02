"""The simulator: execution convention, fees, slippage, sizing, determinism.

The numbers in this file are computed by hand in the test, from the same
inputs the engine gets, rather than pasted from a run. A test that asserts
whatever the code printed last week cannot detect the code changing.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.backtest.bars import BarHistory, PositionView
from app.backtest.config import (
    BacktestConfig,
    ExecutionConvention,
    SizingMode,
    quantize_quote,
)
from app.backtest.engine import ATLAS_NATIVE_ENGINE, AtlasNativeEngine, run_backtest
from app.backtest.execution import OrderSide, OrderStatus
from app.backtest.portfolio import InsufficientCashError, Portfolio
from app.strategies.base import Signal
from app.strategies.baselines import BuyAndHold, MovingAverageCrossover, NoTrade
from tests.phase3_helpers import PRICES, dataset

RISING = ("100", "110", "120", "130", "140")


class EnterAt:
    """Enters on one nominated bar index and never exits."""

    name = "enter_at"
    version = "1.0.0"
    warmup_bars = 0

    def __init__(self, index: int) -> None:
        self.index = index

    def parameters(self) -> dict[str, object]:
        return {"index": self.index}

    def decide(self, history: BarHistory, position: PositionView) -> Signal:
        return Signal.ENTER if history.cursor == self.index else Signal.HOLD


class ExitAt(EnterAt):
    name = "exit_at"

    def decide(self, history: BarHistory, position: PositionView) -> Signal:
        if history.cursor == 0:
            return Signal.ENTER
        return Signal.EXIT if history.cursor == self.index else Signal.HOLD


def config(**overrides: object) -> BacktestConfig:
    defaults: dict[str, object] = {
        "initial_capital": Decimal(1000),
        "fee_bps": Decimal(0),
        "slippage_bps": Decimal(0),
        "min_order_quote": Decimal(0),
        "quantity_precision": 8,
    }
    defaults.update(overrides)
    return BacktestConfig(**defaults)  # type: ignore[arg-type]


# --- the execution convention --------------------------------------------


def test_a_signal_fills_at_the_next_bars_open() -> None:
    """The whole anti-leakage rule, asserted on the recorded order."""
    data = dataset(RISING)
    result = run_backtest(data, EnterAt(1), config())

    order = result.orders[0]
    assert order.status is OrderStatus.FILLED
    assert order.signal_bar_open_time == data.bars[1].open_time
    assert order.execution_bar_open_time == data.bars[2].open_time
    assert order.reference_price == data.bars[2].open
    assert order.execution_bar_open_time > order.signal_bar_open_time


def test_the_configured_convention_is_the_only_one() -> None:
    assert config().execution is ExecutionConvention.NEXT_BAR_OPEN
    assert [member.value for member in ExecutionConvention] == ["next_bar_open"]


def test_a_signal_on_the_last_bar_expires_unfilled() -> None:
    """No later open exists, so no price may be invented."""
    data = dataset(RISING)
    result = run_backtest(data, EnterAt(len(RISING) - 1), config())

    order = result.orders[-1]
    assert order.status is OrderStatus.EXPIRED_NO_NEXT_BAR
    assert order.fill_price is None
    assert order.execution_bar_open_time is None
    assert result.final_equity == config().initial_capital
    assert result.trades == ()


def test_the_position_is_marked_not_force_closed_at_the_end() -> None:
    data = dataset(RISING)
    result = run_backtest(data, EnterAt(0), config())

    assert result.final_quantity > 0
    assert [order.side for order in result.filled_orders] == [OrderSide.BUY]
    trade = result.trades[-1]
    assert trade.open_at_end is True
    assert trade.exit_price is None
    assert trade.is_win is False and trade.is_loss is False


# --- fees and slippage ----------------------------------------------------


def test_slippage_moves_the_fill_price_against_the_trade() -> None:
    data = dataset(RISING)
    reference = data.bars[1].open

    buy = run_backtest(data, EnterAt(0), config(slippage_bps=Decimal(100))).orders[0]
    assert buy.fill_price == quantize_quote(reference * Decimal("1.01"))

    sell = [
        order
        for order in run_backtest(data, ExitAt(2), config(slippage_bps=Decimal(100))).orders
        if order.side is OrderSide.SELL
    ][0]
    assert sell.fill_price == quantize_quote(data.bars[3].open * Decimal("0.99"))


def test_slippage_reduces_the_result() -> None:
    data = dataset(RISING)
    without = run_backtest(data, EnterAt(0), config()).final_equity
    with_slippage = run_backtest(
        data, EnterAt(0), config(slippage_bps=Decimal(50))
    ).final_equity
    assert with_slippage < without


def test_a_fee_is_charged_on_both_sides_and_reduces_the_result() -> None:
    data = dataset(RISING)
    priced = config(fee_bps=Decimal(100))  # 1%
    result = run_backtest(data, ExitAt(2), priced)

    buy, sell = result.orders[0], result.orders[1]
    assert buy.fee == quantize_quote(buy.notional * Decimal("0.01"))
    assert sell.fee == quantize_quote(sell.notional * Decimal("0.01"))
    assert result.fees_paid == quantize_quote(buy.fee + sell.fee)
    assert result.final_equity < run_backtest(data, ExitAt(2), config()).final_equity


def test_a_zero_fee_run_charges_nothing() -> None:
    result = run_backtest(dataset(RISING), ExitAt(2), config())
    assert result.fees_paid == 0


def test_the_fee_is_affordable_by_construction() -> None:
    """Sizing must include the fee, or the last trade overspends."""
    result = run_backtest(
        dataset(RISING), EnterAt(0), config(fee_bps=Decimal(500))  # 5%
    )
    assert result.final_cash >= 0
    order = result.orders[0]
    assert quantize_quote(order.notional + order.fee) <= config().initial_capital


# --- sizing and the minimum notional -------------------------------------


def test_a_fraction_of_equity_limits_the_position() -> None:
    result = run_backtest(
        dataset(RISING), EnterAt(0), config(position_fraction=Decimal("0.25"))
    )
    order = result.orders[0]
    assert order.notional <= Decimal(250)
    assert result.final_cash >= Decimal(750)


def test_a_fixed_quote_amount_is_used_when_configured() -> None:
    result = run_backtest(
        dataset(RISING),
        EnterAt(0),
        config(sizing=SizingMode.FIXED_QUOTE, fixed_quote_amount=Decimal(100)),
    )
    assert result.orders[0].notional <= Decimal(100)


def test_an_order_below_the_minimum_notional_is_recorded_not_filled() -> None:
    result = run_backtest(
        dataset(RISING), EnterAt(0), config(min_order_quote=Decimal(5000))
    )
    order = result.orders[0]
    assert order.status is OrderStatus.SKIPPED_MIN_NOTIONAL
    assert "below the minimum" in (order.detail or "")
    assert result.final_equity == config().initial_capital


def test_quantity_precision_floors_the_size() -> None:
    result = run_backtest(dataset(RISING), EnterAt(0), config(quantity_precision=0))
    quantity = result.orders[0].quantity
    assert quantity == quantity.to_integral_value()


def test_a_size_that_rounds_to_zero_is_refused() -> None:
    result = run_backtest(
        dataset(("100000", "100000", "100000")),
        EnterAt(0),
        config(initial_capital=Decimal(10), quantity_precision=0),
    )
    order = result.orders[0]
    assert order.status is OrderStatus.SKIPPED_INSUFFICIENT_CASH
    assert order.quantity == 0


def test_entering_while_open_is_a_recorded_no_op() -> None:
    class AlwaysEnter(EnterAt):
        def decide(self, history: BarHistory, position: PositionView) -> Signal:
            return Signal.ENTER

    result = run_backtest(dataset(RISING), AlwaysEnter(0), config())
    statuses = [order.status for order in result.orders]
    assert statuses[0] is OrderStatus.FILLED
    assert set(statuses[1:-1]) == {OrderStatus.SKIPPED_ALREADY_OPEN}


def test_exiting_while_flat_is_a_recorded_no_op() -> None:
    class AlwaysExit:
        name, version, warmup_bars = "always_exit", "1.0.0", 0

        def parameters(self) -> dict[str, object]:
            return {}

        def decide(self, history: BarHistory, position: PositionView) -> Signal:
            return Signal.EXIT

    result = run_backtest(dataset(RISING), AlwaysExit(), config())
    assert {order.status for order in result.orders[:-1]} == {
        OrderStatus.SKIPPED_NO_POSITION
    }
    assert result.trades == ()


# --- accounting -----------------------------------------------------------


def test_a_round_trip_trade_records_both_legs_and_its_pnl() -> None:
    data = dataset(RISING)
    result = run_backtest(data, ExitAt(2), config())

    trade = result.trades[0]
    buy, sell = result.orders[0], result.orders[1]
    assert trade.entry_price == buy.fill_price
    assert trade.exit_price == sell.fill_price
    assert trade.quantity == buy.quantity
    assert trade.pnl_quote == quantize_quote(
        (sell.notional - sell.fee) - (buy.notional + buy.fee)
    )
    assert trade.is_win is True
    assert trade.open_at_end is False


def test_equity_is_marked_at_each_bar_close() -> None:
    data = dataset(RISING)
    result = run_backtest(data, EnterAt(0), config())

    assert len(result.equity_curve) == len(RISING)
    for point, bar in zip(result.equity_curve, data.bars, strict=True):
        assert point.mark_price == bar.close
        assert point.equity == quantize_quote(point.cash + point.quantity * bar.close)


def test_cash_never_goes_negative_and_shorting_is_impossible() -> None:
    portfolio = Portfolio(cash=Decimal(100))
    with pytest.raises(InsufficientCashError):
        portfolio.buy(quantity=Decimal(2), price=Decimal(100), fee=Decimal(0), bar_index=0)
    with pytest.raises(ValueError, match="short selling is not simulated"):
        portfolio.sell(quantity=Decimal(1), price=Decimal(100), fee=Decimal(0))


def test_no_trade_touches_nothing() -> None:
    result = run_backtest(dataset(PRICES), NoTrade(), config())
    assert (result.orders, result.trades) == ((), ())
    assert result.final_equity == config().initial_capital
    assert result.fees_paid == 0
    assert result.bars_in_position == 0


# --- warm-up and determinism ---------------------------------------------


def test_warm_up_holds_the_strategy_back() -> None:
    data = dataset(PRICES)
    strategy = MovingAverageCrossover(fast=3, slow=8)
    result = run_backtest(data, strategy, config())

    held = [d for d in result.decisions if d.bar_index < strategy.warmup_bars]
    assert all(d.signal is Signal.HOLD for d in held)
    assert result.orders[0].signal_bar_open_time >= data.bars[strategy.warmup_bars].open_time


def test_two_identical_runs_are_identical() -> None:
    data = dataset(PRICES)
    first = run_backtest(data, MovingAverageCrossover(fast=2, slow=4), config())
    second = run_backtest(data, MovingAverageCrossover(fast=2, slow=4), config())

    assert first.orders == second.orders
    assert first.trades == second.trades
    assert first.equity_curve == second.equity_curve
    assert first.decisions == second.decisions
    assert (first.final_equity, first.fees_paid) == (second.final_equity, second.fees_paid)


def test_the_engine_records_which_engine_ran() -> None:
    result = AtlasNativeEngine().run(dataset(RISING), BuyAndHold(), config())
    assert result.engine_id == ATLAS_NATIVE_ENGINE
    assert result.strategy["name"] == "buy_and_hold"
    assert result.dataset["fingerprint"] == dataset(RISING).identity.fingerprint


def test_a_strategy_returning_a_non_signal_is_rejected() -> None:
    class Broken:
        name, version, warmup_bars = "broken", "1.0.0", 0

        def parameters(self) -> dict[str, object]:
            return {}

        def decide(self, history: BarHistory, position: PositionView) -> Signal:
            return "buy"  # type: ignore[return-value]

    with pytest.raises(TypeError, match="a Signal is required"):
        run_backtest(dataset(RISING), Broken(), config())
