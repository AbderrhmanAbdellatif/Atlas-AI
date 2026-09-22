"""Cross-run aggregation: "what happened", across windows, honestly.

This module answers one question - *what did this rule do over these
windows?* - and it is deliberately incapable of answering the other one,
*which rule should we pick?* That lives in :mod:`app.evaluation.selection`.
Keeping them apart is not tidiness: ranking is where multiple-comparisons
risk enters, and a sort at the end of an aggregate would hide it behind a
function that looks descriptive.

Four properties the tests hold this module to:

* **Comparability is a gate, not a warning.** Runs that answer different
  questions are never averaged; a mismatch raises and nothing is written.
* **Exclusions are accounted.** ``candidate_count == included_count +
  excluded_count`` is asserted at construction, every exclusion carries a
  reason from a fixed vocabulary, and the ids on both sides are cited.
  Silent exclusion is how an aggregate flatters itself. A *repeated* window
  is one of those reasons rather than an error: re-running an experiment is
  allowed, compounding the same window twice is not.
* **Undefined stays undefined.** Phase 3 returns ``None`` for an undefined
  Sharpe ratio because reporting ``0`` would read as "mediocre" rather than
  "not applicable". An aggregate over a series containing ``None`` is
  ``None``, with ``undefined_inputs`` recorded beside it. This is P4-06's
  lesson (unavailable is not false) applied to numbers.
* **Arithmetic is exact and context-free.** Every number is a ``Decimal``
  computed inside ``DETERMINISTIC_CONTEXT``; returns compound rather than
  average; nothing passes through ``float``, and the caller's ambient
  decimal context cannot change a result or be changed by one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from app.backtest.config import canonical_decimal_text, canonical_utc_text, deterministic
from app.database.models import Experiment, ExperimentStatus, HypothesisEvaluation, ResearchVerdict

#: Aggregator contract version. Bumped when a formula changes, because a
#: report's numbers are only reproducible against the code that defined them.
AGGREGATOR_VERSION = "1.0.0"


class ExclusionReason(StrEnum):
    """Why a matched run did not enter the numbers. Fixed, and exhaustive."""

    EXPERIMENT_NOT_COMPLETED = "experiment_not_completed"
    VERDICT_INVALID_DATA = "verdict_invalid_data"
    EVALUATION_NOT_ACCEPTED = "evaluation_not_accepted"
    SUITABILITY_UNUSABLE = "suitability_unusable"
    WINDOW_OUTSIDE_REQUEST = "window_outside_request"
    METRICS_ABSENT = "metrics_absent"
    #: A second run of the same rule on the same window. Re-running an
    #: experiment is always allowed (Phase 3 says so explicitly), but
    #: *aggregating* both copies would compound one window's return twice.
    #: So the repeat is excluded - counted and reasoned, never silent.
    DUPLICATE_WINDOW = "duplicate_window"
    #: An evaluation that cites no experiment at all - INVALID_DATA is a
    #: verdict too. It matched the query, so it is counted and reasoned here
    #: rather than filtered out upstream, which was P5-08.
    EXPERIMENT_ABSENT = "experiment_absent"


#: Reasons whose excluded items are identified by an *evaluation* id,
#: because no experiment exists to name. Every other reason must name its
#: experiments, which is what makes the accounting checkable rather than
#: merely arithmetic (P5-08).
EVALUATION_IDENTIFIED_REASONS: frozenset[ExclusionReason] = frozenset(
    {ExclusionReason.EXPERIMENT_ABSENT}
)


class AggregationError(ValueError):
    """An aggregate could not be built honestly, so it was not built."""

    def __init__(self, reason: str, detail: str) -> None:
        self.reason = reason
        super().__init__(f"{reason}: {detail}")


class ComparabilityError(AggregationError):
    """Runs that answer different questions were handed to one aggregate.

    Refused rather than averaged. A mean over two fee assumptions, two
    symbols or two datasets is a number with no referent, and it is exactly
    the kind of number that survives review because it looks like the others.
    """

    def __init__(self, fields: tuple[str, ...]) -> None:
        self.fields = fields
        super().__init__("comparability_mismatch", f"disagreeing on {', '.join(fields)}")


class ExclusionAccountingError(AggregationError):
    """The books did not balance, so the aggregate is invalid."""

    def __init__(self, detail: str) -> None:
        super().__init__("exclusions_unaccounted", detail)


class WindowOverlapError(AggregationError):
    """Two windows cover the same bar, or run backwards."""

    def __init__(self, detail: str) -> None:
        super().__init__("window_overlap", detail)


@dataclass(frozen=True, slots=True)
class ComparabilityKey:
    """What must match before two runs may be aggregated.

    ``config_hash`` already covers the fee, slippage, capital, minimum
    notional and precision assumptions, so those are inside the key by
    construction. ``fee_bps`` and ``slippage_bps`` are carried *in addition*
    and reported in the clear, because a reviewer should not have to invert a
    hash to see what the simulation charged.

    ``code_version`` is deliberately **not** a component: it is nullable by
    design ("null when it could not be determined, never a guess"), and a
    nullable component would split every group into singletons. It is
    reported alongside instead.

    ``validator_version`` and ``compiler_version`` are components, but they
    are *optional* ones: they exist only when a research evaluation cites the
    run. A bare Phase 3 run of the same rule has neither, and that is an
    absence rather than a disagreement - so ``None`` on either side is
    compatible with any value, while two **stated** versions that differ are
    refused. The distinction matters: treating "not applicable" as
    "different" would refuse comparable groups (most visibly, a completed run
    beside one that produced no metrics), and treating two different stated
    validators as the same would mix documents that were not checked the same
    way.
    """

    specification_hash: str | None
    exchange: str
    symbol: str
    timeframe: str
    config_hash: str
    dataset_lineage: str | None
    engine: str
    fee_bps: Decimal
    slippage_bps: Decimal
    validator_version: str | None = None
    compiler_version: str | None = None

    #: Components that must match exactly.
    FIELDS = (
        "specification_hash",
        "exchange",
        "symbol",
        "timeframe",
        "config_hash",
        "dataset_lineage",
        "engine",
        "fee_bps",
        "slippage_bps",
    )
    #: Components where ``None`` means "not applicable", not "different".
    OPTIONAL_FIELDS = ("validator_version", "compiler_version")

    def as_dict(self) -> dict[str, Any]:
        return {
            "specification_hash": self.specification_hash,
            "exchange": self.exchange,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "config_hash": self.config_hash,
            "dataset_lineage": self.dataset_lineage,
            "engine": self.engine,
            "fee_bps": canonical_decimal_text(self.fee_bps),
            "slippage_bps": canonical_decimal_text(self.slippage_bps),
            "validator_version": self.validator_version,
            "compiler_version": self.compiler_version,
        }

    def disagreements(self, other: ComparabilityKey) -> tuple[str, ...]:
        """Pairwise disagreement on the components that must match exactly.

        Optional components are **not** compared pairwise: see
        :func:`_optional_disagreements`. Comparing them against a single
        reference row was P5-05 - when the reference happened to state
        nothing, two members stating *different* versions each compared
        compatible with it and the group was accepted.
        """
        return tuple(
            name for name in self.FIELDS if getattr(self, name) != getattr(other, name)
        )


def _optional_disagreements(keys: list[ComparabilityKey]) -> tuple[str, ...]:
    """Optional components, judged over the whole group rather than pairwise.

    For each optional field: collect every *stated* value across all members.
    Zero stated values means unknown and therefore compatible; one distinct
    stated value is compatible; two or more is a mismatch. The answer is a
    function of the set, so it cannot depend on which row came first - which
    is the property P5-05 lacked.
    """
    disagreeing: list[str] = []
    for name in ComparabilityKey.OPTIONAL_FIELDS:
        stated = {
            getattr(key, name) for key in keys if getattr(key, name) is not None
        }
        if len(stated) > 1:
            disagreeing.append(name)
    return tuple(disagreeing)


def key_of(
    experiment: Experiment, evaluation: HypothesisEvaluation | None = None
) -> ComparabilityKey:
    """The comparability key of one run, read off the persisted rows."""
    parameters = experiment.strategy_parameters or {}
    return ComparabilityKey(
        specification_hash=(
            evaluation.specification_hash
            if evaluation is not None
            else parameters.get("specification_hash")
        ),
        exchange=experiment.exchange,
        symbol=experiment.symbol,
        timeframe=experiment.timeframe,
        config_hash=experiment.config_hash,
        # A walk-forward window carries its parent's fingerprint; a whole
        # dataset is its own lineage root. Windows of different parents are
        # not one series, however similar their numbers look.
        dataset_lineage=experiment.dataset_parent_fingerprint
        or experiment.dataset_fingerprint,
        engine=experiment.engine,
        fee_bps=experiment.fee_bps,
        slippage_bps=experiment.slippage_bps,
        validator_version=None if evaluation is None else evaluation.validator_version,
        compiler_version=None if evaluation is None else evaluation.compiler_version,
    )


@dataclass(frozen=True, slots=True)
class Exclusion:
    """One reason, the runs it applied to, and how many there were."""

    reason: ExclusionReason
    count: int
    experiment_ids: tuple[str, ...]
    evaluation_ids: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "reason": self.reason.value,
            "count": self.count,
            "experiment_ids": list(self.experiment_ids),
            "evaluation_ids": list(self.evaluation_ids),
        }


@dataclass(frozen=True, slots=True)
class WindowPoint:
    """One window's contribution, with its identity attached.

    ``split_role`` is the **research** role - development, validation, test
    or full - which lives on ``hypothesis_evaluations``. The Phase 3
    ``experiments.split_role`` column means something else: it is the
    walk-forward window role (train/validation/test) of a rolling split, and
    it is null for a run the research layer drove. Two columns, two
    vocabularies; conflating them would silently mislabel every window an
    aggregate reports, so the evaluation's role wins and the experiment's is
    only a fallback.
    """

    split_index: int | None
    split_role: str | None
    period_start: datetime | None
    period_end: datetime | None
    experiment_id: str
    evaluation_id: str | None
    total_return: Decimal | None
    benchmark_return: Decimal | None
    excess_return: Decimal | None
    sharpe_ratio: Decimal | None
    trades: int

    def as_dict(self) -> dict[str, Any]:
        def text(value: Decimal | None) -> str | None:
            return None if value is None else canonical_decimal_text(value)

        return {
            "split_index": self.split_index,
            "split_role": self.split_role,
            "period_start": (
                None if self.period_start is None else canonical_utc_text(self.period_start)
            ),
            "period_end": (
                None if self.period_end is None else canonical_utc_text(self.period_end)
            ),
            "experiment_id": self.experiment_id,
            "evaluation_id": self.evaluation_id,
            "total_return": text(self.total_return),
            "benchmark_return": text(self.benchmark_return),
            "excess_return": text(self.excess_return),
            "sharpe_ratio": text(self.sharpe_ratio),
            "trades": self.trades,
        }


@dataclass(frozen=True, slots=True)
class Aggregate:
    """What happened across one comparability group.

    Construction asserts the exclusion books balance: an aggregate that
    cannot say what it left out does not exist.
    """

    comparability_key: ComparabilityKey
    split_roles: tuple[str, ...]
    windows: tuple[WindowPoint, ...]
    candidate_count: int
    included_count: int
    excluded_count: int
    exclusions: tuple[Exclusion, ...]
    included_experiment_ids: tuple[str, ...]
    included_evaluation_ids: tuple[str, ...]
    excluded_experiment_ids: tuple[str, ...]
    excluded_evaluation_ids: tuple[str, ...]
    compounded_total_return: Decimal | None
    compounded_benchmark_return: Decimal | None
    compounded_excess_return: Decimal | None
    mean_excess_return: Decimal | None
    stdev_excess_return: Decimal | None
    sign_stability: Decimal | None
    first_half_excess_return: Decimal | None
    second_half_excess_return: Decimal | None
    mean_sharpe_ratio: Decimal | None
    undefined_inputs: dict[str, int]
    trades: int
    code_versions: tuple[str | None, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        """Assert the accounting, by reason and by id - not only by total.

        P5-08 was that this checked arithmetic alone, so an exclusion could
        keep its count and lose the ids that say *which* runs it was about.
        A count with no identified items is a number, not an account.
        """
        if self.candidate_count != self.included_count + self.excluded_count:
            raise ExclusionAccountingError(
                f"candidates {self.candidate_count} != included "
                f"{self.included_count} + excluded {self.excluded_count}"
            )
        if self.excluded_count != sum(item.count for item in self.exclusions):
            raise ExclusionAccountingError(
                f"excluded {self.excluded_count} != the sum of reasoned exclusions"
            )
        if self.included_count != len(self.windows):
            raise ExclusionAccountingError(
                f"included {self.included_count} != {len(self.windows)} windows"
            )

        # Every exclusion must identify its items, with the id kind its
        # reason implies: an experiment that was dropped is named by its
        # experiment id, and an evaluation with no experiment by its own.
        for item in self.exclusions:
            identified = (
                item.evaluation_ids
                if item.reason in EVALUATION_IDENTIFIED_REASONS
                else item.experiment_ids
            )
            if len(identified) != item.count:
                raise ExclusionAccountingError(
                    f"exclusion {item.reason.value} counts {item.count} but "
                    f"identifies {len(identified)} item(s)"
                )

        # The roll-up must be the union of the parts, in both directions.
        listed_experiments = {
            value for item in self.exclusions for value in item.experiment_ids
        }
        if listed_experiments != set(self.excluded_experiment_ids):
            raise ExclusionAccountingError(
                "excluded_experiment_ids is not the union of the reasoned exclusions"
            )
        listed_evaluations = {
            value for item in self.exclusions for value in item.evaluation_ids
        }
        if listed_evaluations != set(self.excluded_evaluation_ids):
            raise ExclusionAccountingError(
                "excluded_evaluation_ids is not the union of the reasoned exclusions"
            )
        if self.included_count and len(set(self.included_experiment_ids)) != len(
            self.included_experiment_ids
        ):
            raise ExclusionAccountingError("an experiment is included twice")

    def as_dict(self) -> dict[str, Any]:
        def text(value: Decimal | None) -> str | None:
            return None if value is None else canonical_decimal_text(value)

        return {
            "aggregator_version": AGGREGATOR_VERSION,
            "comparability_key": self.comparability_key.as_dict(),
            "split_roles": list(self.split_roles),
            "accounting": {
                "candidate_count": self.candidate_count,
                "included_count": self.included_count,
                "excluded_count": self.excluded_count,
                "exclusions": [item.as_dict() for item in self.exclusions],
                "included_experiment_ids": list(self.included_experiment_ids),
                "included_evaluation_ids": list(self.included_evaluation_ids),
                "excluded_experiment_ids": list(self.excluded_experiment_ids),
                "excluded_evaluation_ids": list(self.excluded_evaluation_ids),
            },
            "windows": [point.as_dict() for point in self.windows],
            "statistics": {
                "compounded_total_return": text(self.compounded_total_return),
                "compounded_benchmark_return": text(self.compounded_benchmark_return),
                "compounded_excess_return": text(self.compounded_excess_return),
                "mean_excess_return": text(self.mean_excess_return),
                "stdev_excess_return": text(self.stdev_excess_return),
                "sign_stability": text(self.sign_stability),
                "first_half_excess_return": text(self.first_half_excess_return),
                "second_half_excess_return": text(self.second_half_excess_return),
                "mean_sharpe_ratio": text(self.mean_sharpe_ratio),
                "trades": self.trades,
            },
            "undefined_inputs": dict(sorted(self.undefined_inputs.items())),
            "code_versions": [version for version in self.code_versions],
        }


def _decimal(value: object) -> Decimal | None:
    """Parse a stored metric back to an exact Decimal. Never through float."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, str):
        return Decimal(value) if value else None
    # A float in a metrics payload would mean something upstream broke the
    # Phase 3 contract. Refusing is better than silently narrowing it.
    raise AggregationError("metric_not_exact", f"{type(value).__name__} is not exact")


def _compound(values: list[Decimal | None]) -> Decimal | None:
    """∏(1 + rᵢ) − 1. Returns compound; they do not average."""
    if not values or any(value is None for value in values):
        return None
    with deterministic():
        product = Decimal(1)
        for value in values:
            product = product * (Decimal(1) + value)  # type: ignore[operator]
        return product - Decimal(1)


def _mean(values: list[Decimal | None]) -> Decimal | None:
    if not values or any(value is None for value in values):
        return None
    with deterministic():
        total = Decimal(0)
        for value in values:
            total = total + value  # type: ignore[operator]
        return total / Decimal(len(values))


def _stdev(values: list[Decimal | None]) -> Decimal | None:
    """Population standard deviation. ``None`` for fewer than two values.

    Undefined rather than zero, for the same reason Phase 3 leaves an
    undefined Sharpe ratio as ``None``: a dispersion of "0" over one window
    reads as "stable", and it is not a measurement at all.
    """
    if len(values) < 2 or any(value is None for value in values):
        return None
    with deterministic():
        mean = _mean(values)
        assert mean is not None
        squares = Decimal(0)
        for value in values:
            delta = value - mean  # type: ignore[operator]
            squares = squares + delta * delta
        return (squares / Decimal(len(values))).sqrt()


def _sign_stability(values: list[Decimal | None]) -> Decimal | None:
    if not values or any(value is None for value in values):
        return None
    with deterministic():
        positive = sum(1 for value in values if value > 0)  # type: ignore[operator]
        return Decimal(positive) / Decimal(len(values))


def _halves(values: list[Decimal | None]) -> tuple[Decimal | None, Decimal | None]:
    """First and second half, in window order, for a decay read.

    Reported, not tested: there is no trend statistic here and no p-value,
    because a significance claim over a handful of windows would be a
    stronger statement than the data supports.
    """
    if len(values) < 2:
        return None, None
    middle = len(values) // 2
    return _compound(values[:middle]), _compound(values[middle:])


def _deduplicate(
    points: list[WindowPoint],
) -> tuple[list[WindowPoint], list[WindowPoint]]:
    """Split repeated windows off from the series they would double-count.

    Two rows covering *exactly* the same window are a re-run, which Phase 3
    explicitly permits: "re-running an experiment is always allowed - it
    creates a new row with the same ``config_hash``". They are not an
    overlap, and refusing them would make an aggregate impossible in any
    database where a job ran twice.

    But compounding both copies would square that window's contribution, so
    exactly one is kept. The kept one is the lexicographically smallest
    ``experiment_id``: a deterministic choice that does not depend on
    insertion order, so the same rows produce the same aggregate even after
    being copied into another database. The rest become an accounted
    exclusion.
    """
    groups: dict[tuple[object, object], list[WindowPoint]] = {}
    for point in points:
        groups.setdefault((point.period_start, point.period_end), []).append(point)

    kept: list[WindowPoint] = []
    dropped: list[WindowPoint] = []
    for window in sorted(groups, key=lambda item: (str(item[0]), str(item[1]))):
        members = sorted(groups[window], key=lambda point: point.experiment_id)
        kept.append(members[0])
        dropped.extend(members[1:])
    kept.sort(
        key=lambda point: (
            point.period_start or datetime.min.replace(tzinfo=None),
            point.split_index if point.split_index is not None else -1,
            point.experiment_id,
        )
    )
    return kept, dropped


def _check_windows(points: list[WindowPoint]) -> None:
    """Windows must be disjoint and chronological.

    Research periods are half-open ``[start, end)`` - the convention P4-02
    was about - so ``previous.period_end <= next.period_start`` is the test.
    An overlap double-counts a bar; a backwards pair means the ordering that
    produced the series was not the ordering the numbers assume.

    Exact repeats never reach this function: :func:`_deduplicate` has already
    reduced them to one window and accounted for the rest.
    """
    ordered = [point for point in points if point.period_start and point.period_end]
    for previous, current in zip(ordered, ordered[1:], strict=False):
        if current.period_start < previous.period_end:  # type: ignore[operator]
            raise WindowOverlapError(
                f"window starting {current.period_start.isoformat()} overlaps the "  # type: ignore[union-attr]
                f"window ending {previous.period_end.isoformat()}"  # type: ignore[union-attr]
            )
        if current.period_end <= current.period_start:  # type: ignore[operator]
            raise WindowOverlapError(
                f"window starting {current.period_start.isoformat()} does not end after it"  # type: ignore[union-attr]
            )


def aggregate_runs(
    pairs: list[tuple[Experiment | None, HypothesisEvaluation | None]],
    *,
    unusable_experiment_ids: frozenset[str] = frozenset(),
    requested_start: datetime | None = None,
    requested_end: datetime | None = None,
) -> Aggregate:
    """Aggregate one comparability group, or refuse.

    ``pairs`` are the matched runs, each an experiment and (optionally) the
    research evaluation that cites it. An evaluation with **no** experiment
    is a legitimate pair too - ``(None, evaluation)`` - because INVALID_DATA
    is a verdict, and a query that matched it must account for it rather
    than filter it away (P5-08). Every pair is either included or excluded
    with a reason; nothing is dropped quietly.
    """
    if not pairs:
        raise AggregationError("no_qualifying_evidence", "no runs were supplied")

    keys = [
        key_of(experiment, evaluation)
        for experiment, evaluation in pairs
        if experiment is not None
    ]
    if keys:
        first = keys[0]
        for other in keys[1:]:
            fields = first.disagreements(other)
            if fields:
                raise ComparabilityError(fields)
        optional = _optional_disagreements(keys)
        if optional:
            raise ComparabilityError(optional)
    else:
        raise AggregationError(
            "no_qualifying_evidence",
            "every supplied pair lacks an experiment, so there is nothing to "
            "aggregate and no comparability key to state",
        )
    # Sorted by content, so which member supplies a rolled-up optional
    # version does not depend on the caller's ordering.
    sorted_keys = sorted(keys, key=lambda key: json.dumps(key.as_dict(), sort_keys=True))

    # Report the stated optional versions when any member states them. The
    # group has already been shown to state at most one distinct value per
    # field, so this is a roll-up rather than a choice, and a key that said
    # None because the first row happened to lack an evaluation would be
    # less informative than the rows it summarises.
    if first.validator_version is None or first.compiler_version is None:
        import dataclasses as _dataclasses

        first = _dataclasses.replace(
            first,
            validator_version=next(
                (key.validator_version for key in sorted_keys if key.validator_version), None
            ),
            compiler_version=next(
                (key.compiler_version for key in sorted_keys if key.compiler_version), None
            ),
        )

    included: list[tuple[Experiment, HypothesisEvaluation | None]] = []
    buckets: dict[ExclusionReason, list[tuple[Experiment | None, HypothesisEvaluation | None]]] = {}
    by_experiment = {
        experiment.experiment_id: (experiment, evaluation)
        for experiment, evaluation in pairs
        if experiment is not None
    }

    def exclude(
        reason: ExclusionReason,
        experiment: Experiment | None,
        evaluation: HypothesisEvaluation | None,
    ) -> None:
        buckets.setdefault(reason, []).append((experiment, evaluation))

    for experiment, evaluation in pairs:
        if experiment is None:
            exclude(ExclusionReason.EXPERIMENT_ABSENT, None, evaluation)
            continue
        if experiment.experiment_id in unusable_experiment_ids:
            exclude(ExclusionReason.SUITABILITY_UNUSABLE, experiment, evaluation)
            continue
        if experiment.status != ExperimentStatus.COMPLETED.value:
            exclude(ExclusionReason.EXPERIMENT_NOT_COMPLETED, experiment, evaluation)
            continue
        if evaluation is not None and evaluation.validation_status != "accepted":
            exclude(ExclusionReason.EVALUATION_NOT_ACCEPTED, experiment, evaluation)
            continue
        if evaluation is not None and evaluation.verdict == ResearchVerdict.INVALID_DATA.value:
            exclude(ExclusionReason.VERDICT_INVALID_DATA, experiment, evaluation)
            continue
        if not experiment.metrics:
            exclude(ExclusionReason.METRICS_ABSENT, experiment, evaluation)
            continue
        if requested_start is not None and (
            experiment.period_start is None or experiment.period_start < requested_start
        ):
            exclude(ExclusionReason.WINDOW_OUTSIDE_REQUEST, experiment, evaluation)
            continue
        if requested_end is not None and (
            experiment.period_end is None or experiment.period_end > requested_end
        ):
            exclude(ExclusionReason.WINDOW_OUTSIDE_REQUEST, experiment, evaluation)
            continue
        included.append((experiment, evaluation))

    points: list[WindowPoint] = []
    for experiment, evaluation in included:
        metrics = experiment.metrics or {}
        points.append(
            WindowPoint(
                split_index=experiment.split_index,
                split_role=(
                    evaluation.split_role if evaluation is not None else experiment.split_role
                ),
                period_start=experiment.period_start,
                period_end=experiment.period_end,
                experiment_id=experiment.experiment_id,
                evaluation_id=None if evaluation is None else evaluation.evaluation_id,
                total_return=_decimal(metrics.get("total_return")),
                benchmark_return=_decimal(metrics.get("benchmark_return")),
                excess_return=_decimal(metrics.get("excess_return")),
                sharpe_ratio=_decimal(metrics.get("sharpe_ratio")),
                trades=int(metrics.get("trades") or 0),
            )
        )

    # Window order: the period first, then the split index, then the id, so
    # the series is chronological and the order is total.
    points.sort(
        key=lambda point: (
            point.period_start or datetime.min.replace(tzinfo=None),
            point.split_index if point.split_index is not None else -1,
            point.experiment_id,
        )
    )
    points, repeats = _deduplicate(points)
    for repeat in repeats:
        pair = by_experiment.get(repeat.experiment_id)
        if pair is not None:
            exclude(ExclusionReason.DUPLICATE_WINDOW, *pair)
    _check_windows(points)

    totals = [point.total_return for point in points]
    benchmarks = [point.benchmark_return for point in points]
    excesses = [point.excess_return for point in points]
    sharpes = [point.sharpe_ratio for point in points]

    undefined = {
        "total_return": sum(1 for value in totals if value is None),
        "benchmark_return": sum(1 for value in benchmarks if value is None),
        "excess_return": sum(1 for value in excesses if value is None),
        "sharpe_ratio": sum(1 for value in sharpes if value is None),
    }
    first_half, second_half = _halves(excesses)

    exclusions = tuple(
        Exclusion(
            reason=reason,
            count=len(entries),
            experiment_ids=tuple(
                sorted(
                    experiment.experiment_id
                    for experiment, _ in entries
                    if experiment is not None
                )
            ),
            evaluation_ids=tuple(
                sorted(
                    evaluation.evaluation_id
                    for _, evaluation in entries
                    if evaluation is not None
                )
            ),
        )
        # Deterministic grouping: reasons in their declared order, ids sorted.
        for reason in ExclusionReason
        if (entries := buckets.get(reason))
    )

    return Aggregate(
        comparability_key=first,
        split_roles=tuple(
            sorted({point.split_role for point in points if point.split_role})
        ),
        windows=tuple(points),
        candidate_count=len(pairs),
        included_count=len(points),
        excluded_count=sum(len(entries) for entries in buckets.values()),
        exclusions=exclusions,
        included_experiment_ids=tuple(point.experiment_id for point in points),
        included_evaluation_ids=tuple(
            point.evaluation_id for point in points if point.evaluation_id
        ),
        excluded_experiment_ids=tuple(
            sorted(
                experiment.experiment_id
                for entries in buckets.values()
                for experiment, _ in entries
                if experiment is not None
            )
        ),
        excluded_evaluation_ids=tuple(
            sorted(
                evaluation.evaluation_id
                for entries in buckets.values()
                for _, evaluation in entries
                if evaluation is not None
            )
        ),
        compounded_total_return=_compound(totals),
        compounded_benchmark_return=_compound(benchmarks),
        compounded_excess_return=_compound(excesses),
        mean_excess_return=_mean(excesses),
        stdev_excess_return=_stdev(excesses),
        sign_stability=_sign_stability(excesses),
        first_half_excess_return=first_half,
        second_half_excess_return=second_half,
        mean_sharpe_ratio=_mean(sharpes),
        undefined_inputs=undefined,
        trades=sum(point.trades for point in points),
        code_versions=tuple(
            sorted({experiment.code_version for experiment, _ in included}, key=str)
        ),
    )
