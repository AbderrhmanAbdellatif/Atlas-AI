"""The deterministic simulator, and the seam a second engine would plug into.

The loop is deliberately boring, because determinism is the product here:

1. at bar *i*, first fill any order that bar *i - 1* produced, at bar *i*'s
   **open** (adjusted for slippage);
2. then record equity at bar *i*'s **close**;
3. then ask the strategy for a signal, giving it a history that ends at bar
   *i*, and park the resulting order for bar *i + 1*.

Nothing in the loop reads a clock, a random source, a file or a database, and
no step can see a bar the previous step could not. Two runs over the same
dataset with the same config therefore produce byte-identical orders, trades
and equity - which is what makes the §10 reproducibility tests meaningful
rather than hopeful.

Why a ``Protocol`` for something with one implementation: the Phase 3
architecture decision (docs/phase-3.md §1) is to keep Freqtrade out of the
import graph while leaving room to add it later as a second engine for
cross-checking. The seam is this protocol plus the ``engine_id`` recorded on
every result; without them, "we could add an adapter later" is a sentence
rather than a design.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, localcontext
from typing import Protocol

from app.backtest.bars import Bar, BarHistory
from app.backtest.config import ARITHMETIC_PRECISION, BacktestConfig, quantize_quote
from app.backtest.dataset import Dataset
from app.backtest.execution import (
    OrderIntent,
    OrderRecord,
    OrderSide,
    OrderStatus,
    execute,
)
from app.backtest.portfolio import Portfolio
from app.strategies.base import Signal, Strategy, describe

#: Identifier of the built-in simulator, stored on every experiment so a
#: result can never be attributed to the wrong engine.
ATLAS_NATIVE_ENGINE = "atlas-native-v1"


@dataclass(frozen=True, slots=True)
class EquityPoint:
    """Mark-to-market state at one bar's close."""

    bar_index: int
    open_time: datetime
    equity: Decimal
    cash: Decimal
    quantity: Decimal
    mark_price: Decimal


@dataclass(frozen=True, slots=True)
class TradeRecord:
    """A matched entry/exit pair, or a position still open at the end.

    ``open_at_end`` trades are reported but excluded from win/loss counts:
    their result is unrealised, and counting a mark-to-market number as a
    win would flatter a strategy that simply never sold.
    """

    sequence: int
    entry_bar_index: int
    entry_open_time: datetime
    entry_price: Decimal
    quantity: Decimal
    entry_fee: Decimal
    exit_bar_index: int | None
    exit_open_time: datetime | None
    exit_price: Decimal | None
    exit_fee: Decimal
    pnl_quote: Decimal
    return_fraction: Decimal
    open_at_end: bool
    exit_reason: str

    @property
    def is_win(self) -> bool:
        return not self.open_at_end and self.pnl_quote > 0

    @property
    def is_loss(self) -> bool:
        return not self.open_at_end and self.pnl_quote < 0


@dataclass(frozen=True, slots=True)
class Decision:
    """What the strategy said at one bar. Kept for the look-ahead tests."""

    bar_index: int
    open_time: datetime
    signal: Signal


@dataclass(frozen=True)
class BacktestResult:
    """Everything one run produced, before metrics are computed.

    Metrics live in :mod:`app.evaluation.metrics` rather than here so the
    engine has exactly one job. A result is a record of fills, not an
    opinion about them.
    """

    engine_id: str
    strategy: dict[str, object]
    config: BacktestConfig
    dataset: dict[str, object]
    orders: tuple[OrderRecord, ...]
    trades: tuple[TradeRecord, ...]
    equity_curve: tuple[EquityPoint, ...]
    decisions: tuple[Decision, ...]
    initial_capital: Decimal
    final_cash: Decimal
    final_quantity: Decimal
    final_equity: Decimal
    fees_paid: Decimal
    filled_notional: Decimal
    bars_in_position: int
    warmup_bars: int = 0
    warnings: tuple[str, ...] = field(default=())

    @property
    def bars(self) -> int:
        return len(self.equity_curve)

    @property
    def filled_orders(self) -> tuple[OrderRecord, ...]:
        return tuple(order for order in self.orders if order.filled)


class BacktestEngine(Protocol):
    """The seam. One implementation today; a Freqtrade adapter is future work."""

    engine_id: str

    def run(
        self, dataset: Dataset, strategy: Strategy, config: BacktestConfig
    ) -> BacktestResult:
        ...


def _signal_to_side(signal: Signal) -> OrderSide | None:
    if signal is Signal.ENTER:
        return OrderSide.BUY
    if signal is Signal.EXIT:
        return OrderSide.SELL
    return None


def run_backtest(
    dataset: Dataset,
    strategy: Strategy,
    config: BacktestConfig,
    *,
    engine_id: str = ATLAS_NATIVE_ENGINE,
) -> BacktestResult:
    """Simulate ``strategy`` over ``dataset``. Pure: no I/O, no clock."""
    portfolio = Portfolio(cash=config.initial_capital)
    bars: tuple[Bar, ...] = dataset.bars

    orders: list[OrderRecord] = []
    trades: list[TradeRecord] = []
    equity_curve: list[EquityPoint] = []
    decisions: list[Decision] = []

    pending: OrderIntent | None = None
    open_entry: OrderRecord | None = None
    bars_in_position = 0
    warmup = int(getattr(strategy, "warmup_bars", 0) or 0)

    def close_trade(entry: OrderRecord, exit_order: OrderRecord) -> TradeRecord:
        with localcontext() as context:
            context.prec = ARITHMETIC_PRECISION
            cost = quantize_quote(entry.notional + entry.fee)
            proceeds = quantize_quote(exit_order.notional - exit_order.fee)
            pnl = quantize_quote(proceeds - cost)
            ratio = quantize_quote(pnl / cost) if cost > 0 else Decimal(0)
        assert entry.execution_bar_index is not None
        assert entry.execution_bar_open_time is not None
        assert entry.fill_price is not None
        return TradeRecord(
            sequence=len(trades) + 1,
            entry_bar_index=entry.execution_bar_index,
            entry_open_time=entry.execution_bar_open_time,
            entry_price=entry.fill_price,
            quantity=entry.quantity,
            entry_fee=entry.fee,
            exit_bar_index=exit_order.execution_bar_index,
            exit_open_time=exit_order.execution_bar_open_time,
            exit_price=exit_order.fill_price,
            exit_fee=exit_order.fee,
            pnl_quote=pnl,
            return_fraction=ratio,
            open_at_end=False,
            exit_reason="signal",
        )

    for index, bar in enumerate(bars):
        # --- 1. fill what the previous bar decided ---------------------
        if pending is not None:
            record = execute(
                pending,
                sequence=len(orders) + 1,
                execution_bar=bar,
                execution_bar_index=index,
                portfolio=portfolio,
                config=config,
            )
            orders.append(record)
            if record.filled:
                if record.side is OrderSide.BUY:
                    open_entry = record
                elif open_entry is not None:
                    trades.append(close_trade(open_entry, record))
                    open_entry = None
            pending = None

        # --- 2. mark the book at this bar's close ----------------------
        if portfolio.is_open:
            bars_in_position += 1
        equity_curve.append(
            EquityPoint(
                bar_index=index,
                open_time=bar.open_time,
                equity=portfolio.equity(bar.close),
                cash=portfolio.cash,
                quantity=portfolio.quantity,
                mark_price=bar.close,
            )
        )

        # --- 3. decide, for the *next* bar -----------------------------
        # The history ends at this bar; the fill will happen at the next
        # bar's open. Warm-up is enforced here rather than trusted to the
        # strategy, so a strategy that ignores its own warmup_bars still
        # cannot trade on a half-formed indicator.
        if index + 1 <= warmup:
            decisions.append(Decision(bar_index=index, open_time=bar.open_time, signal=Signal.HOLD))
            continue

        history = BarHistory(bars, index)
        signal = strategy.decide(history, portfolio.view(index))
        if not isinstance(signal, Signal):
            raise TypeError(
                f"strategy {getattr(strategy, 'name', strategy)!r} returned "
                f"{signal!r}; a Signal is required"
            )
        decisions.append(Decision(bar_index=index, open_time=bar.open_time, signal=signal))

        side = _signal_to_side(signal)
        if side is not None:
            pending = OrderIntent(
                side=side,
                signal=signal,
                signal_bar_index=index,
                signal_bar_open_time=bar.open_time,
            )

    # An order produced by the last bar has no open to fill at. Recorded as
    # expired rather than silently discarded - the decision was made, and a
    # reader of the experiment should see that it could not be executed.
    if pending is not None:
        orders.append(
            execute(
                pending,
                sequence=len(orders) + 1,
                execution_bar=None,
                execution_bar_index=None,
                portfolio=portfolio,
                config=config,
            )
        )

    final_bar = bars[-1]
    final_equity = portfolio.equity(final_bar.close)

    if open_entry is not None and portfolio.is_open:
        # Marked, not sold. See TradeRecord.open_at_end.
        with localcontext() as context:
            context.prec = ARITHMETIC_PRECISION
            cost = quantize_quote(open_entry.notional + open_entry.fee)
            marked = quantize_quote(portfolio.quantity * final_bar.close)
            pnl = quantize_quote(marked - cost)
            ratio = quantize_quote(pnl / cost) if cost > 0 else Decimal(0)
        assert open_entry.execution_bar_index is not None
        assert open_entry.execution_bar_open_time is not None
        assert open_entry.fill_price is not None
        trades.append(
            TradeRecord(
                sequence=len(trades) + 1,
                entry_bar_index=open_entry.execution_bar_index,
                entry_open_time=open_entry.execution_bar_open_time,
                entry_price=open_entry.fill_price,
                quantity=open_entry.quantity,
                entry_fee=open_entry.fee,
                exit_bar_index=None,
                exit_open_time=None,
                exit_price=None,
                exit_fee=Decimal(0),
                pnl_quote=pnl,
                return_fraction=ratio,
                open_at_end=True,
                exit_reason="open_at_end_marked_to_final_close",
            )
        )

    return BacktestResult(
        engine_id=engine_id,
        strategy=describe(strategy),
        config=config,
        dataset=dataset.describe(),
        orders=tuple(orders),
        trades=tuple(trades),
        equity_curve=tuple(equity_curve),
        decisions=tuple(decisions),
        initial_capital=config.initial_capital,
        final_cash=portfolio.cash,
        final_quantity=portfolio.quantity,
        final_equity=final_equity,
        fees_paid=portfolio.fees_paid,
        filled_notional=portfolio.filled_notional,
        bars_in_position=bars_in_position,
        warmup_bars=warmup,
        warnings=tuple(
            f"{warning.kind}: {warning.detail}" for warning in dataset.warnings
        ),
    )


class AtlasNativeEngine:
    """The default engine: :func:`run_backtest` behind the protocol."""

    engine_id = ATLAS_NATIVE_ENGINE

    def run(
        self, dataset: Dataset, strategy: Strategy, config: BacktestConfig
    ) -> BacktestResult:
        return run_backtest(dataset, strategy, config, engine_id=self.engine_id)


# Imported by the service layer; kept here so OrderStatus is re-exported with
# the engine that produces it.
__all__ = [
    "ATLAS_NATIVE_ENGINE",
    "AtlasNativeEngine",
    "BacktestEngine",
    "BacktestResult",
    "Decision",
    "EquityPoint",
    "OrderStatus",
    "TradeRecord",
    "run_backtest",
]
