"""Read-only queries over the Phase 3 experiments and Phase 4 evaluations.

Three rules hold everywhere in this module:

* **It never writes.** There is no ``add``, no ``flush``, no ``commit``. The
  append-only guards would refuse a mutation anyway; not having the code is
  the stronger guarantee, and it is the same argument Phase 3 made for not
  installing a live trading library.
* **Ordering is total and explicit.** Every query ends in a stable tie-break,
  because "the first row" must not depend on what the planner felt like
  doing. A ranking built on an unstable read is a ranking that changes
  between runs (defect class P3R-02).
* **Filters are typed, not strings.** A filter is a frozen dataclass that
  canonicalises into the report payload, so the query that produced a number
  is part of the number's identity.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.backtest.config import canonical_utc_text
from app.database.models import (
    Experiment,
    ExperimentStatus,
    HypothesisEvaluation,
    ResearchVerdict,
)

#: Verdicts that mean the rule was actually examined - everything except
#: INVALID_DATA, which is the verdict for "nothing could be evaluated".
#: Defined here rather than imported from ``app.research.service`` so the
#: tracking layer does not depend on the research service; the values are
#: asserted equal to it by ``tests/unit/test_phase5_tracking.py``.
EVALUATED_VERDICTS: frozenset[str] = frozenset(
    {
        ResearchVerdict.SUPPORTED_IN_SAMPLE.value,
        ResearchVerdict.NOT_SUPPORTED.value,
        ResearchVerdict.INSUFFICIENT_DATA.value,
    }
)


def _canonical(value: Any) -> Any:
    """Filter values as they appear in a report payload: text, sorted, exact."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return canonical_utc_text(value)
    if isinstance(value, frozenset | set):
        return sorted(str(item) for item in value)
    if isinstance(value, tuple | list):
        return [_canonical(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class ExperimentFilter:
    """Which experiments a query means. Canonicalisable, so it can be cited."""

    exchange: str | None = None
    symbol: str | None = None
    timeframe: str | None = None
    strategy_name: str | None = None
    config_hash: str | None = None
    dataset_fingerprint: str | None = None
    split_role: str | None = None
    status: str | None = None
    specification_hash: str | None = None
    period_start_at_or_after: datetime | None = None
    period_end_at_or_before: datetime | None = None
    experiment_ids: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {
            name: _canonical(getattr(self, name))
            for name in (
                "exchange",
                "symbol",
                "timeframe",
                "strategy_name",
                "config_hash",
                "dataset_fingerprint",
                "split_role",
                "status",
                "specification_hash",
                "period_start_at_or_after",
                "period_end_at_or_before",
                "experiment_ids",
            )
        }


@dataclass(frozen=True, slots=True)
class EvaluationFilter:
    """Which evaluations a query means."""

    hypothesis_id: str | None = None
    hypothesis_version: int | None = None
    specification_id: str | None = None
    specification_hash: str | None = None
    split_role: str | None = None
    split_roles: tuple[str, ...] = field(default_factory=tuple)
    verdict: str | None = None
    validation_status: str | None = None
    period_start_at_or_after: datetime | None = None
    period_end_at_or_before: datetime | None = None
    evaluation_ids: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {
            name: _canonical(getattr(self, name))
            for name in (
                "hypothesis_id",
                "hypothesis_version",
                "specification_id",
                "specification_hash",
                "split_role",
                "split_roles",
                "verdict",
                "validation_status",
                "period_start_at_or_after",
                "period_end_at_or_before",
                "evaluation_ids",
            )
        }


def _experiment_statement(query: ExperimentFilter) -> Select[tuple[Experiment]]:
    statement = select(Experiment)
    if query.exchange is not None:
        statement = statement.where(Experiment.exchange == query.exchange)
    if query.symbol is not None:
        statement = statement.where(Experiment.symbol == query.symbol)
    if query.timeframe is not None:
        statement = statement.where(Experiment.timeframe == query.timeframe)
    if query.strategy_name is not None:
        statement = statement.where(Experiment.strategy_name == query.strategy_name)
    if query.config_hash is not None:
        statement = statement.where(Experiment.config_hash == query.config_hash)
    if query.dataset_fingerprint is not None:
        statement = statement.where(
            Experiment.dataset_fingerprint == query.dataset_fingerprint
        )
    if query.split_role is not None:
        statement = statement.where(Experiment.split_role == query.split_role)
    if query.status is not None:
        statement = statement.where(Experiment.status == query.status)
    if query.period_start_at_or_after is not None:
        statement = statement.where(
            Experiment.period_start >= query.period_start_at_or_after
        )
    if query.period_end_at_or_before is not None:
        statement = statement.where(
            Experiment.period_end <= query.period_end_at_or_before
        )
    if query.experiment_ids:
        statement = statement.where(
            Experiment.experiment_id.in_(sorted(query.experiment_ids))
        )
    # Total order: the window first (so a series reads chronologically), then
    # the surrogate key, which is unique and therefore breaks every tie.
    return statement.order_by(
        Experiment.period_start, Experiment.split_index, Experiment.id
    )


def experiments(
    session: Session, query: ExperimentFilter, *, limit: int | None = None
) -> list[Experiment]:
    """Experiments matching ``query``, in a totally ordered sequence.

    ``specification_hash`` is applied in Python rather than in SQL: it lives
    inside the JSON ``strategy_parameters`` column, and a JSON path predicate
    is spelled differently on SQLite and PostgreSQL. Filtering here keeps one
    behaviour on both engines - which is the same reason
    ``app.research.repository.qualifying_evaluations`` checks the executed
    hash in Python.
    """
    statement = _experiment_statement(query)
    rows = list(session.execute(statement).scalars())
    if query.specification_hash is not None:
        rows = [
            row
            for row in rows
            if (row.strategy_parameters or {}).get("specification_hash")
            == query.specification_hash
        ]
    return rows[:limit] if limit is not None else rows


def experiment_by_id(session: Session, experiment_id: str) -> Experiment | None:
    """One experiment by its stable external id, or None."""
    if not experiment_id:
        return None
    return session.execute(
        select(Experiment).where(Experiment.experiment_id == experiment_id)
    ).scalar_one_or_none()


def evaluations(
    session: Session, query: EvaluationFilter, *, limit: int | None = None
) -> list[HypothesisEvaluation]:
    """Hypothesis evaluations matching ``query``, totally ordered."""
    statement = select(HypothesisEvaluation)
    if query.hypothesis_id is not None:
        statement = statement.where(HypothesisEvaluation.hypothesis_id == query.hypothesis_id)
    if query.hypothesis_version is not None:
        statement = statement.where(
            HypothesisEvaluation.hypothesis_version == query.hypothesis_version
        )
    if query.specification_id is not None:
        statement = statement.where(
            HypothesisEvaluation.specification_id == query.specification_id
        )
    if query.specification_hash is not None:
        statement = statement.where(
            HypothesisEvaluation.specification_hash == query.specification_hash
        )
    if query.split_role is not None:
        statement = statement.where(HypothesisEvaluation.split_role == query.split_role)
    if query.split_roles:
        statement = statement.where(
            HypothesisEvaluation.split_role.in_(sorted(query.split_roles))
        )
    if query.verdict is not None:
        statement = statement.where(HypothesisEvaluation.verdict == query.verdict)
    if query.validation_status is not None:
        statement = statement.where(
            HypothesisEvaluation.validation_status == query.validation_status
        )
    if query.period_start_at_or_after is not None:
        statement = statement.where(
            HypothesisEvaluation.period_start >= query.period_start_at_or_after
        )
    if query.period_end_at_or_before is not None:
        statement = statement.where(
            HypothesisEvaluation.period_end <= query.period_end_at_or_before
        )
    if query.evaluation_ids:
        statement = statement.where(
            HypothesisEvaluation.evaluation_id.in_(sorted(query.evaluation_ids))
        )
    statement = statement.order_by(
        HypothesisEvaluation.period_start, HypothesisEvaluation.id
    )
    rows = list(session.execute(statement).scalars())
    return rows[:limit] if limit is not None else rows


def held_out_consultations(
    session: Session, specification_hash: str
) -> list[HypothesisEvaluation]:
    """Every *qualifying* look at the held-out window for one rule.

    Named ``held_out_`` rather than ``test_`` deliberately: a public function
    whose name starts with ``test_`` is collected as a test case by pytest in
    every module that imports it, which is a real bug rather than a style
    preference.

    This is the ledger the Phase 5 test budget is enforced against, and it is
    **derived**: there is no counter column anywhere, so the number the guard
    checks and the number an auditor counts are read from the same rows.

    A row qualifies only when it proves an examination happened, and the
    proof is cross-checked against an independently written record:

    * ``split_role = 'test'`` and ``validation_status = 'accepted'``;
    * a verdict other than INVALID_DATA - "nothing could be evaluated" is
      not a consultation;
    * both ``experiment_id`` and ``experiment_row_id`` set, and the joined
      experiment's own ``experiment_id`` agreeing with the citation;
    * that experiment ``completed``;
    * and that experiment's stored parameters carrying **this** hash, so a
      row cannot vouch for itself.

    This is deliberately the shape of
    ``app.research.repository.qualifying_evaluations``, applied to the test
    role. It is the reason a direct low-level Phase 4 call cannot bypass the
    Phase 5 budget: the evaluation it creates lands in this ledger, and the
    next Phase 5 report or selection that leans on it is refused.
    """
    if not specification_hash:
        return []
    statement = (
        select(HypothesisEvaluation, Experiment)
        .join(Experiment, Experiment.id == HypothesisEvaluation.experiment_row_id)
        .where(
            HypothesisEvaluation.specification_hash == specification_hash,
            HypothesisEvaluation.split_role == "test",
            HypothesisEvaluation.validation_status == "accepted",
            HypothesisEvaluation.verdict.in_(sorted(EVALUATED_VERDICTS)),
            HypothesisEvaluation.experiment_id.is_not(None),
            Experiment.experiment_id == HypothesisEvaluation.experiment_id,
            Experiment.status == ExperimentStatus.COMPLETED.value,
        )
        .order_by(HypothesisEvaluation.id)
    )
    return [
        evaluation
        for evaluation, experiment in session.execute(statement).all()
        if (experiment.strategy_parameters or {}).get("specification_hash")
        == specification_hash
    ]
