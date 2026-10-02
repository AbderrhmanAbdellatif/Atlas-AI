"""The strategy contract.

The smallest interface that can express a research hypothesis: given the
history that existed at time T and the position currently held, say ENTER,
EXIT or HOLD. Nothing more is granted, and the omissions are the design:

* **no session** - a strategy cannot read or write the database;
* **no exchange client** - it cannot reach the network, let alone an order
  endpoint;
* **no clock** - it cannot ask what time it is now and behave differently in
  a backtest than in a later live-shaped run;
* **no engine** - it cannot change fees, capital, or its own fills.

What it does get is a :class:`~app.backtest.bars.BarHistory`, which refuses
to look past the current bar, and a read-only
:class:`~app.backtest.bars.PositionView`.

``decide`` must be pure. Two calls with equal arguments must return the same
signal, because §10 of the Phase 3 brief requires that a repeated run with
identical inputs produces identical results, and an engine cannot provide
that on top of a strategy that consults a random number generator or the
wall clock.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:  # pragma: no cover - typing only
    # Annotation-only, and deliberately not a runtime import. The engine
    # imports this module, so importing app.backtest here would mean
    # ``import app.strategies`` could only succeed when something else had
    # already imported app.backtest first - which is how it behaved, and why
    # Phase 4 (whose specification modules live in app.strategies) tripped
    # over it. ``from __future__ import annotations`` keeps the signatures
    # readable and checkable without the cycle.
    from app.backtest.bars import BarHistory, PositionView


class Signal(StrEnum):
    """A research signal. Deliberately not an order.

    A signal says what the hypothesis believes; the execution model decides
    whether an order results, at what price, and whether it can be filled at
    all. Keeping the two apart is what stops a strategy from expressing
    "buy at this exact price", which is where look-ahead bias hides.
    """

    ENTER = "enter"
    EXIT = "exit"
    HOLD = "hold"


@runtime_checkable
class Strategy(Protocol):
    """What the engine needs from a strategy, and nothing else."""

    #: Stable identifier, stored on every experiment.
    name: str
    #: Bumped whenever the logic changes, so old results stay interpretable.
    version: str
    #: Bars the strategy needs before its first meaningful decision. The
    #: engine holds it to HOLD until they exist, and the dataset policy
    #: refuses a series too short to supply them.
    warmup_bars: int

    def parameters(self) -> Mapping[str, object]:
        """The strategy's own settings, hashed into the experiment config.

        Must be JSON-serialisable and fully determine the behaviour: a
        parameter left out here makes the stored experiment unreproducible.
        """
        ...

    def decide(self, history: BarHistory, position: PositionView) -> Signal:
        """The signal for the current bar. Pure; no side effects."""
        ...


def describe(strategy: Strategy) -> dict[str, object]:
    """Canonical identity of a strategy, for hashing and for storage."""
    return {
        "name": strategy.name,
        "version": strategy.version,
        "warmup_bars": int(strategy.warmup_bars),
        "parameters": {key: strategy.parameters()[key] for key in sorted(strategy.parameters())},
    }
