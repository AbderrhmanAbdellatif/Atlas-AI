"""Turning a signal into a fill - or into a recorded refusal.

This module is where the realism lives: sizing, the minimum notional a venue
would enforce, the fee, and the adverse slippage. It is also where the
simulation is kept honest about what it *cannot* do. An order that cannot be
filled is recorded with a status saying why; it is never quietly dropped, and
it is never filled at an invented price.

Nothing here reads a bar other than the execution bar it is given, and the
execution bar is always the one **after** the bar that produced the signal
(:class:`~app.backtest.config.ExecutionConvention`). That single rule is what
makes same-candle leakage structurally impossible rather than merely
unintended.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from app.backtest.bars import Bar
from app.backtest.config import (
    BacktestConfig,
    SizingMode,
    deterministic,
    quantize_quote,
)
from app.backtest.portfolio import Portfolio

if TYPE_CHECKING:  # pragma: no cover - typing only
    # Imported for the annotation only. At runtime this module must not
    # import app.strategies: strategies import app.backtest.bars, so a
    # runtime import here closes a cycle that breaks whenever
    # ``app.strategies`` happens to be the first Atlas package imported.
    # ``from __future__ import annotations`` keeps the annotation working.
    from app.strategies.base import Signal


class OrderSide(StrEnum):
    BUY = "buy"
    SELL = "sell"


class OrderStatus(StrEnum):
    """Every way an order can end. All of them are recorded."""

    FILLED = "filled"
    #: The signal came from the last bar, so there is no next open to fill
    #: at. The order expires; no price is invented.
    EXPIRED_NO_NEXT_BAR = "expired_no_next_bar"
    #: Below the venue's minimum notional.
    SKIPPED_MIN_NOTIONAL = "skipped_min_notional"
    #: Sizing produced a quantity of zero at the configured precision, or
    #: the cash left cannot buy one lot.
    SKIPPED_INSUFFICIENT_CASH = "skipped_insufficient_cash"
    #: ENTER while already long - a no-op for a one-position portfolio.
    SKIPPED_ALREADY_OPEN = "skipped_already_open"
    #: EXIT while flat - nothing to sell, and shorting is not simulated.
    SKIPPED_NO_POSITION = "skipped_no_position"
    #: The execution bar opens before the signal bar had closed. Impossible
    #: on consistent data, and refused rather than filled when a stored
    #: candle claims a duration its timeframe does not have (P3-03).
    REJECTED_SIGNAL_NOT_CLOSED = "rejected_signal_not_closed"


@dataclass(frozen=True, slots=True)
class OrderIntent:
    """A decision waiting for the next bar to open.

    Carries the bar that produced it so an audit can line the order up
    against the decision, and so the stored order proves the fill happened
    on a later bar than the signal.
    """

    side: OrderSide
    signal: Signal
    signal_bar_index: int
    signal_bar_open_time: datetime
    #: When the signal bar actually closed. Carried so the fill can be
    #: refused if the execution bar opens before it - the open times alone
    #: cannot establish that (P3-03).
    signal_bar_close_time: datetime


@dataclass(frozen=True, slots=True)
class OrderRecord:
    """What happened to one order. Immutable, and persisted verbatim."""

    sequence: int
    side: OrderSide
    status: OrderStatus
    signal_bar_index: int
    signal_bar_open_time: datetime
    signal_bar_close_time: datetime
    execution_bar_index: int | None
    execution_bar_open_time: datetime | None
    reference_price: Decimal | None
    fill_price: Decimal | None
    quantity: Decimal
    notional: Decimal
    fee: Decimal
    detail: str | None = None

    @property
    def filled(self) -> bool:
        return self.status is OrderStatus.FILLED


def fill_price(reference: Decimal, side: OrderSide, config: BacktestConfig) -> Decimal:
    """The execution price after adverse slippage.

    Adverse in both directions on purpose: a model that let slippage help
    the trade would flatter every result it produced.
    """
    with deterministic():
        rate = config.slippage_rate
        factor = (Decimal(1) + rate) if side is OrderSide.BUY else (Decimal(1) - rate)
        return quantize_quote(reference * factor)


def _target_quote(portfolio: Portfolio, price: Decimal, config: BacktestConfig) -> Decimal:
    with deterministic():
        if config.sizing is SizingMode.FIXED_QUOTE:
            assert config.fixed_quote_amount is not None  # enforced by BacktestConfig
            target = config.fixed_quote_amount
        else:
            target = portfolio.equity(price) * config.position_fraction
        # Never more than the cash actually held: this is a spot simulation,
        # so there is no borrowing.
        return quantize_quote(min(target, portfolio.cash))


def execute(
    intent: OrderIntent,
    *,
    sequence: int,
    execution_bar: Bar | None,
    execution_bar_index: int | None,
    portfolio: Portfolio,
    config: BacktestConfig,
) -> OrderRecord:
    """Apply one order intent to the portfolio and report the outcome.

    The portfolio is mutated only on a FILLED result. Every other status
    leaves it untouched, which is what makes a skipped order visible in the
    record instead of as an unexplained flat spot in the equity curve.
    """

    def record(
        status: OrderStatus,
        *,
        reference: Decimal | None = None,
        price: Decimal | None = None,
        quantity: Decimal = Decimal(0),
        notional: Decimal = Decimal(0),
        fee: Decimal = Decimal(0),
        detail: str | None = None,
    ) -> OrderRecord:
        return OrderRecord(
            sequence=sequence,
            side=intent.side,
            status=status,
            signal_bar_index=intent.signal_bar_index,
            signal_bar_open_time=intent.signal_bar_open_time,
            signal_bar_close_time=intent.signal_bar_close_time,
            execution_bar_index=execution_bar_index,
            execution_bar_open_time=execution_bar.open_time if execution_bar else None,
            reference_price=reference,
            fill_price=price,
            quantity=quantity,
            notional=notional,
            fee=fee,
            detail=detail,
        )

    if execution_bar is None or execution_bar_index is None:
        return record(
            OrderStatus.EXPIRED_NO_NEXT_BAR,
            detail=(
                "the signal came from the last bar in the dataset; no later open "
                "exists, so no fill price can be known"
            ),
        )

    # The runtime half of the P3-03 guard, checked before anything else and
    # for both sides. Dataset validation already refuses a candle whose
    # duration does not match its timeframe, but a guard at the point of
    # execution is what actually enforces the rule the whole phase rests on:
    # a decision may never be filled at a price that existed before the bar
    # it was taken from had closed. Two independent checks, because one of
    # them is the only thing between a data defect and a fabricated result.
    if execution_bar.open_time < intent.signal_bar_close_time:
        return record(
            OrderStatus.REJECTED_SIGNAL_NOT_CLOSED,
            reference=execution_bar.open,
            detail=(
                f"execution bar opens at {execution_bar.open_time.isoformat()}, "
                f"before the signal bar closed at "
                f"{intent.signal_bar_close_time.isoformat()}"
            ),
        )

    reference = execution_bar.open
    price = fill_price(reference, intent.side, config)

    if intent.side is OrderSide.BUY:
        if portfolio.is_open:
            return record(OrderStatus.SKIPPED_ALREADY_OPEN, reference=reference, price=price)
        with deterministic():
            target = _target_quote(portfolio, price, config)
            # Sized against price * (1 + fee) so the fee is affordable by
            # construction: sizing on the bare notional and charging the fee
            # afterwards is how a backtest ends up spending money it does
            # not have on its last trade.
            unit_cost = price * (Decimal(1) + config.fee_rate)
            quantity = config.quantize_quantity(target / unit_cost) if unit_cost > 0 else Decimal(0)
            notional = quantize_quote(quantity * price)
            fee = quantize_quote(notional * config.fee_rate)

        if quantity <= 0:
            return record(
                OrderStatus.SKIPPED_INSUFFICIENT_CASH,
                reference=reference,
                price=price,
                detail=f"sizing produced 0 at a precision of {config.quantity_precision} decimals",
            )
        if notional < config.min_order_quote:
            return record(
                OrderStatus.SKIPPED_MIN_NOTIONAL,
                reference=reference,
                price=price,
                quantity=quantity,
                notional=notional,
                detail=f"notional {notional} is below the minimum {config.min_order_quote}",
            )
        # Inside the context too: ``notional + fee`` is an addition, and an
        # addition rounds to the *current* precision before quantize_quote
        # ever sees it. Under a caller's prec=6 that turned an affordable
        # order into SKIPPED_INSUFFICIENT_CASH (found by the P3-01
        # regression tests, after the first round of fixes).
        with deterministic():
            cost = quantize_quote(notional + fee)
        if cost > portfolio.cash:
            return record(
                OrderStatus.SKIPPED_INSUFFICIENT_CASH,
                reference=reference,
                price=price,
                quantity=quantity,
                notional=notional,
                fee=fee,
                detail=f"cost {cost} exceeds cash {portfolio.cash}",
            )

        portfolio.buy(quantity=quantity, price=price, fee=fee, bar_index=execution_bar_index)
        return record(
            OrderStatus.FILLED,
            reference=reference,
            price=price,
            quantity=quantity,
            notional=notional,
            fee=fee,
        )

    # --- sell ---------------------------------------------------------
    if not portfolio.is_open:
        return record(OrderStatus.SKIPPED_NO_POSITION, reference=reference, price=price)

    quantity = portfolio.quantity
    with deterministic():
        notional = quantize_quote(quantity * price)
        fee = quantize_quote(notional * config.fee_rate)
    # A minimum-notional check on the exit is deliberately *not* applied: a
    # venue would refuse such an order, but refusing it here would trap the
    # simulation in a position it can never leave, which is a worse lie than
    # allowing the dust to be sold.
    portfolio.sell(quantity=quantity, price=price, fee=fee)
    return record(
        OrderStatus.FILLED,
        reference=reference,
        price=price,
        quantity=quantity,
        notional=notional,
        fee=fee,
    )
