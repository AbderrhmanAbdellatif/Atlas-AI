"""Performance metrics for simulated runs (Phase 3).

Definitions live in :mod:`app.evaluation.metrics` and in docs/phase-3.md §8,
and the two must agree. Every number here describes a historical simulation;
none of them is a prediction.
"""

from app.evaluation.metrics import Metrics, bars_per_year, compute_metrics, max_drawdown
from app.evaluation.research import DISCLAIMER, ResearchOutcome, judge

__all__ = [
    "DISCLAIMER",
    "Metrics",
    "ResearchOutcome",
    "bars_per_year",
    "compute_metrics",
    "judge",
    "max_drawdown",
]
