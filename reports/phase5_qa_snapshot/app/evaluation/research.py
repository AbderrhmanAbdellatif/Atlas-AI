"""Turning a simulation into a research verdict - and nothing more.

A verdict here answers one question: *on this window, with this data, did
the simulation behave as the hypothesis said it would?* It is a label on a
past computation. It is not a forecast, not a recommendation, and not an
assertion that the effect exists; every stored record carries that sentence
with it, because a four-word label travels further than the caveat around it.

The rules are deliberately blunt and written down rather than tuned:

* **INVALID_DATA** - the data-quality policy refused the window, or the
  experiment did not complete. There is nothing to conclude.
* **INSUFFICIENT_DATA** - the run completed but produced no closed trade, so
  the hypothesis was never actually exercised. Not evidence against it.
* **SUPPORTED_IN_SAMPLE** - the run beat its benchmark on this window, after
  fees and slippage. "In sample" is in the name because that is what it is.
* **NOT_SUPPORTED** - it did not.

A benchmark comparison is required for support: a positive return in a rising
market says nothing, which is exactly the mistake this label is shaped to
avoid.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from app.database.models import ExperimentStatus, ResearchVerdict
from app.evaluation.metrics import Metrics

if TYPE_CHECKING:  # pragma: no cover - typing only
    # Annotation-only: app.backtest.service imports this package's metrics
    # module, so a runtime import here would close a cycle. ``judge`` reads
    # the outcome's status and metrics and needs no class at run time.
    from app.backtest.service import ExperimentOutcome

#: The margin a run must clear to count as supported: strictly greater than
#: the benchmark. No tolerance band, because a threshold chosen after seeing
#: results is where overfitting starts.
SUPPORT_REQUIRES_EXCESS_ABOVE = Decimal(0)

DISCLAIMER = (
    "Historical simulation on stored public market data. Not a prediction, "
    "not investment advice, and not evidence that the effect will persist."
)


@dataclass(frozen=True, slots=True)
class ResearchOutcome:
    """The verdict plus the numbers it was drawn from."""

    verdict: ResearchVerdict
    split_role: str
    data_quality: str
    reason: str
    trades: int = 0
    metrics: Metrics | None = None

    @property
    def supported(self) -> bool:
        return self.verdict is ResearchVerdict.SUPPORTED_IN_SAMPLE

    def stored_numbers(self) -> dict[str, Any]:
        """The columns :mod:`app.research.repository` writes.

        Only metrics that exist are returned; a missing Sharpe ratio stays
        NULL rather than becoming 0, for the same reason it is ``None`` in
        the metric set.
        """
        if self.metrics is None:
            return {}
        numbers: dict[str, Any] = {
            "total_return": self.metrics.total_return,
            "max_drawdown": self.metrics.max_drawdown,
            "exposure": self.metrics.exposure,
            "turnover": self.metrics.turnover,
            "fees_paid": self.metrics.fees_paid,
        }
        if self.metrics.benchmark_return is not None:
            numbers["benchmark_return"] = self.metrics.benchmark_return
        if self.metrics.excess_return is not None:
            numbers["excess_return"] = self.metrics.excess_return
        if self.metrics.sharpe_ratio is not None:
            numbers["sharpe_ratio"] = self.metrics.sharpe_ratio
        return numbers

    def as_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict.value,
            "split_role": self.split_role,
            "data_quality": self.data_quality,
            "reason": self.reason,
            "trades": self.trades,
            "disclaimer": DISCLAIMER,
        }


def judge(
    outcome: ExperimentOutcome, *, split_role: str, data_quality: str = "ok"
) -> ResearchOutcome:
    """Label one experiment. Pure: no session, no I/O, no clock."""
    if outcome.status is ExperimentStatus.INVALID:
        return ResearchOutcome(
            verdict=ResearchVerdict.INVALID_DATA,
            split_role=split_role,
            data_quality=outcome.invalid_reason or data_quality,
            reason=(
                "the data-quality policy refused this window: "
                f"{outcome.invalid_reason or data_quality}"
            ),
        )

    if outcome.status is ExperimentStatus.FAILED or outcome.metrics is None:
        return ResearchOutcome(
            verdict=ResearchVerdict.INVALID_DATA,
            split_role=split_role,
            data_quality=data_quality,
            reason=(
                "the experiment did not complete, so there is nothing to conclude: "
                f"{outcome.invalid_reason or 'no metrics'}"
            ),
        )

    metrics = outcome.metrics

    if metrics.trades == 0:
        return ResearchOutcome(
            verdict=ResearchVerdict.INSUFFICIENT_DATA,
            split_role=split_role,
            data_quality=data_quality,
            reason=(
                "the rules never completed a trade on this window, so the "
                "hypothesis was not exercised - this is not evidence against it"
            ),
            trades=0,
            metrics=metrics,
        )

    if metrics.benchmark_return is None or metrics.excess_return is None:
        return ResearchOutcome(
            verdict=ResearchVerdict.INSUFFICIENT_DATA,
            split_role=split_role,
            data_quality=data_quality,
            reason=(
                "no benchmark was computed for this run; a return without a "
                "benchmark cannot support or refute a hypothesis"
            ),
            trades=metrics.trades,
            metrics=metrics,
        )

    if metrics.excess_return > SUPPORT_REQUIRES_EXCESS_ABOVE:
        return ResearchOutcome(
            verdict=ResearchVerdict.SUPPORTED_IN_SAMPLE,
            split_role=split_role,
            data_quality=data_quality,
            reason=(
                f"net of fees and slippage the run returned {metrics.total_return} "
                f"against a benchmark of {metrics.benchmark_return} "
                f"(excess {metrics.excess_return}) over {metrics.trades} trades "
                f"on the {split_role} window"
            ),
            trades=metrics.trades,
            metrics=metrics,
        )

    return ResearchOutcome(
        verdict=ResearchVerdict.NOT_SUPPORTED,
        split_role=split_role,
        data_quality=data_quality,
        reason=(
            f"the run returned {metrics.total_return} against a benchmark of "
            f"{metrics.benchmark_return} (excess {metrics.excess_return}); it did "
            "not beat simply holding the asset"
        ),
        trades=metrics.trades,
        metrics=metrics,
    )
