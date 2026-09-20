"""Cash and position accounting.

Spot, long-only, one position per portfolio. Every amount is an exact
`Decimal` quantised through :mod:`app.backtest.config`, so the balance after
a thousand fills is the balance the arithmetic says it is - not a float sum
that drifts and then shows up as a "profit".

The portfolio is the only mutable object in the simulation, and only the
execution layer may call its methods; a strategy is handed an immutable
:class:`~app.backtest.bars.PositionView` instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, localcontext

from app.backtest.bars import PositionView
from app.backtest.config import ARITHMETIC_PRECISION, quantize_quote


class InsufficientCashError(ValueError):
    """A buy was attempted that the cash balance cannot cover.

    Raised rather than allowed to go negative: a portfolio with negative
    cash is leverage, and this system does not simulate leverage. The
    execution layer sizes orders so that this cannot happen, so reaching it
    means the sizing has a bug.
    """


@dataclass(slots=True)
class Portfolio:
    """Cash, one optional long position, and the totals a report needs."""

    cash: Decimal
    quantity: Decimal = Decimal(0)
    average_entry_price: Decimal = Decimal(0)
    entry_bar_index: int | None = None
    fees_paid: Decimal = field(default=Decimal(0))
    filled_notional: Decimal = field(default=Decimal(0))
    fills: int = 0

    @property
    def is_open(self) -> bool:
        return self.quantity > 0

    def equity(self, mark_price: Decimal) -> Decimal:
        """Cash plus the position marked at ``mark_price``.

        Marking, not realising: the position is still open, and pretending
        it was sold at this price would be a fabricated fill.
        """
        with localcontext() as context:
            context.prec = ARITHMETIC_PRECISION
            return quantize_quote(self.cash + self.quantity * mark_price)

    def view(self, bar_index: int) -> PositionView:
        """The read-only position a strategy sees at ``bar_index``."""
        if not self.is_open or self.entry_bar_index is None:
            return PositionView.flat()
        return PositionView(
            quantity=self.quantity,
            average_entry_price=self.average_entry_price,
            bars_held=bar_index - self.entry_bar_index,
        )

    def buy(
        self, *, quantity: Decimal, price: Decimal, fee: Decimal, bar_index: int
    ) -> Decimal:
        """Take on (more of) the long position. Returns the total cash spent."""
        if quantity <= 0:
            raise ValueError("buy quantity must be positive")
        with localcontext() as context:
            context.prec = ARITHMETIC_PRECISION
            notional = quantize_quote(quantity * price)
            spend = quantize_quote(notional + fee)
            if spend > self.cash:
                raise InsufficientCashError(
                    f"spend {spend} exceeds cash {self.cash}; sizing must prevent this"
                )
            # Weighted average entry, so a second entry does not silently
            # relabel the first one's cost basis.
            total_cost = self.average_entry_price * self.quantity + notional
            self.quantity = self.quantity + quantity
            self.average_entry_price = quantize_quote(total_cost / self.quantity)
            self.cash = quantize_quote(self.cash - spend)
            self.fees_paid = quantize_quote(self.fees_paid + fee)
            self.filled_notional = quantize_quote(self.filled_notional + notional)
        if self.entry_bar_index is None:
            self.entry_bar_index = bar_index
        self.fills += 1
        return spend

    def sell(self, *, quantity: Decimal, price: Decimal, fee: Decimal) -> Decimal:
        """Close (part of) the position. Returns the net cash received."""
        if quantity <= 0:
            raise ValueError("sell quantity must be positive")
        if quantity > self.quantity:
            raise ValueError(
                f"cannot sell {quantity}; only {self.quantity} is held and "
                "short selling is not simulated"
            )
        with localcontext() as context:
            context.prec = ARITHMETIC_PRECISION
            notional = quantize_quote(quantity * price)
            proceeds = quantize_quote(notional - fee)
            self.quantity = self.quantity - quantity
            self.cash = quantize_quote(self.cash + proceeds)
            self.fees_paid = quantize_quote(self.fees_paid + fee)
            self.filled_notional = quantize_quote(self.filled_notional + notional)
        if self.quantity == 0:
            self.average_entry_price = Decimal(0)
            self.entry_bar_index = None
        self.fills += 1
        return proceeds
