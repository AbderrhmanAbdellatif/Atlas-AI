"""Strategy contract and deterministic benchmark strategies (Phase 3).

A strategy here is a research hypothesis, not a trading system: it returns
ENTER / EXIT / HOLD and has no access to a database, a network, an exchange
or a clock. The baselines are engineering fixtures used to verify the
framework - they are not investment recommendations.
"""

from app.strategies.base import Signal, Strategy, describe
from app.strategies.baselines import BuyAndHold, MovingAverageCrossover, NoTrade

__all__ = [
    "BuyAndHold",
    "MovingAverageCrossover",
    "NoTrade",
    "Signal",
    "Strategy",
    "describe",
]
