"""Bars, and the boundary that stops a strategy seeing the future.

A backtest is only worth reading if the strategy could not have known
anything the market had not yet published. That guarantee is easy to state
and easy to lose: one `dataset[i + 1]`, one indicator computed over the
whole series before the loop starts, and the result becomes a description of
hindsight rather than of a strategy.

So the strategy is never handed the dataset. It is handed a
:class:`BarHistory` - a view with a cursor - and every access goes through
one method that refuses to look past it. The refusal is an exception, not a
clamp: silently returning the last visible bar for `history[i + 1]` would
hide the bug that asked for it.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


class LookAheadError(IndexError):
    """A strategy asked for a bar it is not allowed to see.

    Subclasses ``IndexError`` so that ordinary defensive code (``try:
    history[i + 1] except IndexError``) still behaves, while a test - and a
    reader of a traceback - gets the specific name.
    """


@dataclass(frozen=True, slots=True)
class Bar:
    """One closed candle, as the simulation sees it.

    A deliberate copy of the stored row rather than the ORM object: an
    attached ``OhlcvCandle`` carries a live session, a strategy could lazy-load
    through it, and the whole point of this layer is that a strategy has no
    database. Frozen, so nothing downstream can mutate market data.
    """

    open_time: datetime
    close_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal

    def __post_init__(self) -> None:
        if self.open_time.tzinfo is None or self.close_time.tzinfo is None:
            raise ValueError("naive datetime rejected: every bar instant must be UTC-aware")
        if self.close_time <= self.open_time:
            raise ValueError(f"bar at {self.open_time.isoformat()} closes before it opens")


@dataclass(frozen=True, slots=True)
class PositionView:
    """What a strategy is allowed to know about its own position.

    Read-only and by value. A strategy that could reach the real portfolio
    could also change the cash balance, which would make the accounting a
    function of strategy code rather than of fills.
    """

    quantity: Decimal
    average_entry_price: Decimal
    bars_held: int

    @property
    def is_open(self) -> bool:
        return self.quantity > 0

    @classmethod
    def flat(cls) -> PositionView:
        return cls(quantity=Decimal(0), average_entry_price=Decimal(0), bars_held=0)


class BarHistory:
    """The bars up to and including the current one. Nothing else.

    ``len(history)`` is the number of *visible* bars, so a strategy written
    against ``history[-1]`` or ``history[len(history) - 1]`` reads the
    current bar and can never accidentally read the next one. Slices are
    clamped to the visible window rather than extended into it.
    """

    __slots__ = ("_bars", "_cursor")

    def __init__(self, bars: Sequence[Bar], cursor: int) -> None:
        if not 0 <= cursor < len(bars):
            raise ValueError(f"cursor {cursor} outside 0..{len(bars) - 1}")
        # Copied into a tuple: a caller holding the original list could
        # otherwise append to it mid-run, which would change what "the
        # future" is while the simulation is reading it.
        self._bars: tuple[Bar, ...] = tuple(bars)
        self._cursor = cursor

    @property
    def cursor(self) -> int:
        """Index of the current bar in the underlying series."""
        return self._cursor

    @property
    def current(self) -> Bar:
        """The bar the decision is being made on. Closed, so final."""
        return self._bars[self._cursor]

    def __len__(self) -> int:
        return self._cursor + 1

    def __iter__(self) -> Iterator[Bar]:
        return iter(self._bars[: self._cursor + 1])

    def __getitem__(self, index: int | slice) -> Bar | tuple[Bar, ...]:
        visible = self._cursor + 1
        if isinstance(index, slice):
            # The slice is resolved against the visible length, so
            # ``history[:]`` and ``history[0:10_000]`` both stop at the
            # current bar instead of reaching into the future.
            return self._bars[:visible][index]
        position = index + visible if index < 0 else index
        if position < 0 or position >= visible:
            raise LookAheadError(
                f"bar {index} is not visible at cursor {self._cursor}: "
                f"only bars 0..{self._cursor} are closed at this point in the simulation"
            )
        return self._bars[position]

    def closes(self, count: int | None = None) -> tuple[Decimal, ...]:
        """Closing prices, oldest first; the last ``count`` when given."""
        values = tuple(bar.close for bar in self)
        if count is None:
            return values
        if count < 0:
            raise ValueError("count must not be negative")
        return values[-count:] if count else ()

    def bars(self, count: int | None = None) -> tuple[Bar, ...]:
        """Visible bars, oldest first; the last ``count`` when given."""
        values = self._bars[: self._cursor + 1]
        if count is None:
            return values
        if count < 0:
            raise ValueError("count must not be negative")
        return values[-count:] if count else ()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"<BarHistory visible={len(self)} current={self.current.open_time.isoformat()}>"
        )
