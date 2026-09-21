"""The one place Phase 5 decides what its evidence actually is.

P5-01, P5-02, P5-03 and P5-11 were one architectural mistake: a caller's
derived object - an ``Aggregate``, a ``Candidate``, a ``Ranking`` - was
trusted at the moment it was *persisted*, having only been checked at the
moment it was *built*. Anything a caller could construct, a caller could
therefore record: a metric of 999, a citation list naming other runs, a
specification hash belonging to another rule, a consultation count captured
before the held-out window was used.

Phase 4 learned the same lesson three times (P4-03 → P4F-01 → P4FA-01) and
wrote it down: **a handle is how a run is requested; it is never what a run
is recorded as.** This module applies that rule to derived objects, which is
the form the mistake takes once the identities themselves are safe.

The boundary, in order:

1. take the **ids** a payload or candidate cites;
2. load the persisted experiment and evaluation rows, refusing any citation
   that names a row which does not exist;
3. verify ownership - an evaluation vouches only for the experiment it
   cites - and identity (hypothesis, specification, hash, role);
4. **recompute** the aggregate from those rows and require it to equal the
   one being persisted, so a number's provenance is its derivation and not
   its author;
5. derive the evidence's roles and specification hashes, and enforce the
   held-out budget on what the evidence *is*, never on what a flag says;
6. only then let the caller write.

Nothing here writes. It raises, or it hands back trusted values.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database.models import (
    Experiment,
    HypothesisEvaluation,
    HypothesisRecord,
    SpecificationRecord,
)
from app.evaluation.aggregate import Aggregate, aggregate_runs

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.evaluation.selection import Candidate

#: The research role a ranking may select on, and the held-out one it may not.
VALIDATION_ROLE = "validation"
HELD_OUT_ROLE = "test"


class TrustReason(StrEnum):
    """Stable, safe refusal codes. Chosen by code, never built from input."""

    EVIDENCE_ABSENT = "evidence_absent"
    EVIDENCE_NOT_OWNED = "evidence_not_owned"
    METRICS_NOT_REPRODUCIBLE = "metrics_not_reproducible"
    CITATIONS_DISAGREE = "citations_disagree"
    SPECIFICATION_MISMATCH = "specification_mismatch"
    ROLE_MISMATCH = "role_mismatch"
    REFERENCE_ABSENT = "reference_absent"
    NO_EVIDENCE = "no_trusted_evidence"


class TrustedEvidenceError(ValueError):
    """Evidence could not be trusted, so nothing was written."""

    def __init__(self, reason: TrustReason, detail: str) -> None:
        self.reason = reason
        super().__init__(f"{reason.value}: {detail}")


@dataclass(frozen=True, slots=True)
class TrustedEvidence:
    """The persisted rows behind a set of citations, and what they say.

    ``roles`` and ``specification_hashes`` are read off the **evaluation
    rows**, so a budget or a ranking decision made from them cannot be
    steered by a label a caller chose.
    """

    experiments: tuple[Experiment, ...]
    evaluations: tuple[HypothesisEvaluation, ...]
    roles: frozenset[str]
    specification_hashes: frozenset[str]
    latest_evidence_at: datetime | None

    @property
    def uses_held_out(self) -> bool:
        return HELD_OUT_ROLE in self.roles

    @property
    def is_validation_only(self) -> bool:
        return bool(self.roles) and self.roles == {VALIDATION_ROLE}

    def sole_specification_hash(self) -> str | None:
        if len(self.specification_hashes) != 1:
            return None
        return next(iter(self.specification_hashes))


def _latest(*values: datetime | None) -> datetime | None:
    present = [value for value in values if value is not None]
    return max(present) if present else None


def load_evidence(
    session: Session,
    *,
    experiment_ids: tuple[str, ...] = (),
    evaluation_ids: tuple[str, ...] = (),
) -> TrustedEvidence:
    """Load and cross-check the rows a citation names.

    Refuses when a citation names a row that does not exist - an unpersisted
    experiment cannot support a persisted number - and when an evaluation
    cites an experiment other than the one it is paired with, which is the
    "evaluation for A vouching for B" shape.
    """
    experiments: list[Experiment] = []
    for experiment_id in sorted(set(experiment_ids)):
        row = session.execute(
            select(Experiment).where(Experiment.experiment_id == experiment_id)
        ).scalar_one_or_none()
        if row is None:
            raise TrustedEvidenceError(
                TrustReason.EVIDENCE_ABSENT,
                f"cited experiment {experiment_id[:12]} is not persisted",
            )
        experiments.append(row)

    evaluations: list[HypothesisEvaluation] = []
    for evaluation_id in sorted(set(evaluation_ids)):
        row = session.execute(
            select(HypothesisEvaluation).where(
                HypothesisEvaluation.evaluation_id == evaluation_id
            )
        ).scalar_one_or_none()
        if row is None:
            raise TrustedEvidenceError(
                TrustReason.EVIDENCE_ABSENT,
                f"cited evaluation {evaluation_id[:12]} is not persisted",
            )
        evaluations.append(row)

    known = {row.experiment_id for row in experiments}
    for evaluation in evaluations:
        # An evaluation may legitimately cite no experiment (INVALID_DATA is
        # a verdict too). What it may not do is cite one and be counted
        # against another.
        if evaluation.experiment_id is not None and evaluation.experiment_id not in known:
            raise TrustedEvidenceError(
                TrustReason.EVIDENCE_NOT_OWNED,
                f"evaluation {evaluation.evaluation_id[:12]} cites an experiment "
                "that is not among the cited experiments",
            )

    latest = None
    for experiment in experiments:
        latest = _latest(latest, experiment.period_end)
    for evaluation in evaluations:
        latest = _latest(latest, evaluation.period_end)

    return TrustedEvidence(
        experiments=tuple(experiments),
        evaluations=tuple(evaluations),
        roles=frozenset(row.split_role for row in evaluations if row.split_role),
        specification_hashes=frozenset(
            row.specification_hash for row in evaluations if row.specification_hash
        ),
        latest_evidence_at=latest,
    )


def _pairs_from(
    evidence: TrustedEvidence,
) -> list[tuple[Experiment | None, HypothesisEvaluation | None]]:
    """Rebuild the (experiment, evaluation) pairs a recomputation needs.

    Pairing is by the evaluation's own ``experiment_id``, so the
    reconstruction cannot inherit a mis-pairing from the object under test.
    """
    by_experiment = {row.experiment_id: row for row in evidence.experiments}
    pairs: list[tuple[Experiment | None, HypothesisEvaluation | None]] = []
    claimed: set[str] = set()
    for evaluation in evidence.evaluations:
        experiment = (
            by_experiment.get(evaluation.experiment_id)
            if evaluation.experiment_id is not None
            else None
        )
        if experiment is not None:
            claimed.add(experiment.experiment_id)
        pairs.append((experiment, evaluation))
    for experiment in evidence.experiments:
        if experiment.experiment_id not in claimed:
            pairs.append((experiment, None))
    return pairs


def verify_aggregate(
    session: Session, aggregate: Aggregate, *, unusable_experiment_ids: frozenset[str] = frozenset()
) -> tuple[Aggregate, TrustedEvidence]:
    """Recompute an aggregate from persisted rows and require agreement.

    This is the check that makes a metric's *derivation* its provenance. A
    caller may still build any ``Aggregate`` it likes - the class is a plain
    frozen dataclass and pure functions are allowed to be pure - but the
    moment it is offered for persistence its numbers must be the numbers the
    cited rows produce.

    Ownership is enforced here rather than in :func:`aggregate_runs` on
    purpose: aggregation is a pure function over the rows it is handed, and
    tests legitimately hand it synthetic rows. Persistence is where a claim
    about the record is made, so persistence is where the record decides.
    """
    evidence = load_evidence(
        session,
        experiment_ids=tuple(aggregate.included_experiment_ids)
        + tuple(aggregate.excluded_experiment_ids),
        evaluation_ids=tuple(aggregate.included_evaluation_ids)
        + tuple(aggregate.excluded_evaluation_ids),
    )
    for evaluation in evidence.evaluations:
        if evaluation.experiment_id is None:
            continue
        paired = next(
            (
                row
                for row in evidence.experiments
                if row.experiment_id == evaluation.experiment_id
            ),
            None,
        )
        if paired is None:  # pragma: no cover - load_evidence already refused
            raise TrustedEvidenceError(
                TrustReason.EVIDENCE_NOT_OWNED, "an evaluation lost its experiment"
            )

    # The included experiments must be exactly the ones an evaluation vouches
    # for, when evaluations are cited at all: an aggregate that reports a run
    # its own evaluations do not cite is describing something else.
    if evidence.evaluations:
        vouched = {
            evaluation.experiment_id
            for evaluation in evidence.evaluations
            if evaluation.experiment_id is not None
        }
        claimed = set(aggregate.included_experiment_ids)
        if claimed - vouched:
            raise TrustedEvidenceError(
                TrustReason.EVIDENCE_NOT_OWNED,
                "an included experiment is not cited by any cited evaluation",
            )

    recomputed = aggregate_runs(
        _pairs_from(evidence), unusable_experiment_ids=unusable_experiment_ids
    )
    if recomputed.as_dict() != aggregate.as_dict():
        raise TrustedEvidenceError(
            TrustReason.METRICS_NOT_REPRODUCIBLE,
            "the aggregate offered for persistence is not the aggregate its "
            "cited rows produce",
        )
    return recomputed, evidence


def verify_aggregate_payload(
    session: Session, body: dict[str, object]
) -> TrustedEvidence:
    """Recompute an aggregate from the citations in its own payload.

    The persisted artefact is the *payload*, so the payload is what gets
    verified: its accounting names the experiment and evaluation ids, those
    rows are loaded, the aggregate is recomputed from them, and the result
    must equal the dictionary about to be stored. A caller may hand over any
    object it likes; what is written has to be what the record produces.

    Two reconstruction details, both necessary for the recomputation to be
    faithful rather than approximately right:

    * ``suitability_unusable`` exclusions are reconstructed from the payload
      **and re-judged** against Phase 2 evidence, so a run cannot be excluded
      as unusable unless the record says it is;
    * ``window_outside_request`` exclusions need the requested bounds, which
      are read from the payload's own filters; a payload that excludes runs
      for being outside a window it does not state cannot be verified, and is
      refused rather than accepted on trust.
    """
    accounting = body.get("accounting") or {}
    if not isinstance(accounting, dict):
        raise TrustedEvidenceError(
            TrustReason.METRICS_NOT_REPRODUCIBLE, "the aggregate has no accounting"
        )

    def ids(name: str) -> tuple[str, ...]:
        value = accounting.get(name) or []
        return tuple(str(item) for item in value)

    evidence = load_evidence(
        session,
        experiment_ids=ids("included_experiment_ids") + ids("excluded_experiment_ids"),
        evaluation_ids=ids("included_evaluation_ids") + ids("excluded_evaluation_ids"),
    )

    exclusions = accounting.get("exclusions") or []
    unusable: set[str] = set()
    needs_bounds = False
    for item in exclusions:
        if not isinstance(item, dict):
            continue
        if item.get("reason") == "suitability_unusable":
            unusable.update(str(value) for value in item.get("experiment_ids") or [])
        if item.get("reason") == "window_outside_request":
            needs_bounds = True

    if unusable:
        _require_unusable(session, evidence, unusable)

    start = end = None
    if needs_bounds:
        start, end = _requested_bounds(body)
        if start is None and end is None:
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE,
                "the payload excludes runs as outside the requested window but "
                "states no window, so the exclusion cannot be verified",
            )

    recomputed = aggregate_runs(
        _pairs_from(evidence),
        unusable_experiment_ids=frozenset(unusable),
        requested_start=start,
        requested_end=end,
    )
    if recomputed.as_dict() != body:
        raise TrustedEvidenceError(
            TrustReason.METRICS_NOT_REPRODUCIBLE,
            "the aggregate offered for persistence is not the aggregate its "
            "cited rows produce",
        )
    return evidence


def _requested_bounds(body: dict[str, object]) -> tuple[datetime | None, datetime | None]:
    """The requested window a payload states, if it states one."""
    filters = body.get("filters")
    if not isinstance(filters, dict):
        return None, None

    def parse(name: str) -> datetime | None:
        raw = filters.get(name)
        if not isinstance(raw, str):
            return None
        try:
            return datetime.fromisoformat(raw)
        except ValueError:  # pragma: no cover - defensive
            return None

    return parse("period_start_at_or_after"), parse("period_end_at_or_before")


def _require_unusable(
    session: Session, evidence: TrustedEvidence, claimed: set[str]
) -> None:
    """Re-judge every run a payload excluded as unusable.

    An exclusion is a claim about the record ("Phase 2 says this window is
    unusable"), so it is checked against the record. Otherwise "unusable"
    would be a way to drop an inconvenient run while appearing to account
    for it.
    """
    from app.collectors.timeframes import timeframe_delta
    from app.evaluation.suitability import Suitability, judge_suitability

    by_id = {row.experiment_id: row for row in evidence.experiments}
    for experiment_id in sorted(claimed):
        experiment = by_id.get(experiment_id)
        if experiment is None:
            raise TrustedEvidenceError(
                TrustReason.EVIDENCE_ABSENT,
                f"experiment {experiment_id[:12]} was excluded as unusable but is "
                "not among the cited rows",
            )
        if experiment.period_start is None or experiment.period_end is None:
            continue
        judgement = judge_suitability(
            session,
            exchange=experiment.exchange,
            symbol=experiment.symbol,
            timeframe=experiment.timeframe,
            window_start=experiment.period_start,
            # The experiment's period_end is the last bar's *open* time, and
            # suitability takes a half-open window.
            window_end=experiment.period_end + timeframe_delta(experiment.timeframe),
        )
        if judgement.judgement is not Suitability.UNUSABLE:
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE,
                f"experiment {experiment_id[:12]} was excluded as unusable, but "
                f"the record judges it {judgement.judgement.value}",
            )


def verify_candidate(session: Session, candidate: Candidate) -> TrustedEvidence:
    """Verify a candidate's identity and evidence against the record.

    Checks, in order, and refusing rather than repairing:

    * the hypothesis version exists;
    * the specification version exists;
    * the specification belongs to that hypothesis;
    * the candidate's ``specification_hash`` is the row's hash;
    * every aggregate it carries recomputes from persisted rows;
    * the evidence it carries belongs to that same specification hash.
    """
    hypothesis = session.execute(
        select(HypothesisRecord).where(
            HypothesisRecord.hypothesis_id == candidate.hypothesis_id,
            HypothesisRecord.version == candidate.hypothesis_version,
        )
    ).scalar_one_or_none()
    if hypothesis is None:
        raise TrustedEvidenceError(
            TrustReason.REFERENCE_ABSENT,
            f"hypothesis v{candidate.hypothesis_version} does not exist",
        )

    specification = session.execute(
        select(SpecificationRecord).where(
            SpecificationRecord.specification_id == candidate.specification_id,
            SpecificationRecord.version == candidate.specification_version,
        )
    ).scalar_one_or_none()
    if specification is None:
        raise TrustedEvidenceError(
            TrustReason.REFERENCE_ABSENT,
            f"specification v{candidate.specification_version} does not exist",
        )
    if specification.hypothesis_id != candidate.hypothesis_id:
        raise TrustedEvidenceError(
            TrustReason.SPECIFICATION_MISMATCH,
            "the specification belongs to a different hypothesis",
        )
    if specification.specification_hash != candidate.specification_hash:
        raise TrustedEvidenceError(
            TrustReason.SPECIFICATION_MISMATCH,
            "the candidate's specification hash is not the stored row's hash",
        )

    roles: set[str] = set()
    hashes: set[str] = set()
    latest: datetime | None = None
    for aggregate in (candidate.validation, candidate.development):
        if aggregate is None:
            continue
        _, evidence = verify_aggregate(session, aggregate)
        roles |= set(evidence.roles)
        hashes |= set(evidence.specification_hashes)
        latest = _latest(latest, evidence.latest_evidence_at)

    if hashes and hashes != {candidate.specification_hash}:
        raise TrustedEvidenceError(
            TrustReason.SPECIFICATION_MISMATCH,
            "the candidate's evidence belongs to a different specification",
        )

    return TrustedEvidence(
        experiments=(),
        evaluations=(),
        roles=frozenset(roles),
        specification_hashes=frozenset(hashes or {candidate.specification_hash}),
        latest_evidence_at=latest,
    )


def require_validation_evidence(session: Session, candidate: Candidate) -> None:
    """A candidate may be ranked only on genuine validation-role evidence.

    The role is read from the persisted evaluation rows, never from the
    argument a caller passed it in. ``candidate_from_hash(..., validation=x)``
    names a slot; it does not make ``x`` validation evidence, and P5-03 was
    that the ranking believed the name.
    """
    if candidate.validation is None:
        return  # absent evidence is UNRANKABLE, which the ranking reports
    _, evidence = verify_aggregate(session, candidate.validation)
    if not evidence.roles:
        raise TrustedEvidenceError(
            TrustReason.NO_EVIDENCE,
            "the candidate's ranking evidence cites no research evaluation, so "
            "its role cannot be established",
        )
    if evidence.roles != {VALIDATION_ROLE}:
        raise TrustedEvidenceError(
            TrustReason.ROLE_MISMATCH,
            "ranking evidence must be validation-role; the cited rows are "
            f"{', '.join(sorted(evidence.roles))}",
        )


def enforce_held_out_budget(
    session: Session,
    evidence: TrustedEvidence,
    *,
    settings: Settings | None = None,
    specification_hash: str | None = None,
    purpose: str = "persistence",
) -> None:
    """Enforce the budget on what the evidence *is*.

    Derived, not declared: the roles and the specification hash come from the
    loaded evaluation rows, so a missing flag cannot skip the check and a
    supplied hash cannot redirect it (P5-01). The count is re-read here, so a
    count captured before the held-out window was used cannot authorise a
    write after it.
    """
    from app.evaluation.selection import authorise_test_consultation

    settings = settings or get_settings()
    if not evidence.uses_held_out:
        return
    hashes = evidence.specification_hashes or (
        {specification_hash} if specification_hash else set()
    )
    if not hashes:
        raise TrustedEvidenceError(
            TrustReason.NO_EVIDENCE,
            "held-out evidence was cited but names no specification, so its "
            "budget cannot be established",
        )
    for digest in sorted(hashes):
        authorise_test_consultation(session, digest, settings=settings, purpose=purpose)


def verify_reference(
    session: Session,
    *,
    hypothesis_id: str,
    hypothesis_version: int,
    specification_id: str,
    specification_version: int,
    specification_hash: str,
) -> None:
    """Pre-insert reference check, identical on SQLite and PostgreSQL.

    PostgreSQL enforces the composite keys with ``RESTRICT`` as a second
    layer; SQLite enforces foreign keys only under ``PRAGMA foreign_keys=ON``,
    so without this check the two engines disagreed about whether an orphan
    decision could be written (P5-11). The application check is the one that
    makes the behaviour the same everywhere.
    """
    hypothesis = session.execute(
        select(HypothesisRecord.id).where(
            HypothesisRecord.hypothesis_id == hypothesis_id,
            HypothesisRecord.version == hypothesis_version,
        )
    ).scalar_one_or_none()
    if hypothesis is None:
        raise TrustedEvidenceError(
            TrustReason.REFERENCE_ABSENT,
            f"hypothesis v{hypothesis_version} does not exist",
        )
    specification = session.execute(
        select(SpecificationRecord).where(
            SpecificationRecord.specification_id == specification_id,
            SpecificationRecord.version == specification_version,
        )
    ).scalar_one_or_none()
    if specification is None:
        raise TrustedEvidenceError(
            TrustReason.REFERENCE_ABSENT,
            f"specification v{specification_version} does not exist",
        )
    if specification.hypothesis_id != hypothesis_id:
        raise TrustedEvidenceError(
            TrustReason.SPECIFICATION_MISMATCH,
            "the specification belongs to a different hypothesis",
        )
    if specification.specification_hash != specification_hash:
        raise TrustedEvidenceError(
            TrustReason.SPECIFICATION_MISMATCH,
            "the specification hash does not match the stored row",
        )
