"""Selection discipline: what rule we chose, why, and what it cost to look.

:mod:`app.evaluation.aggregate` answers "what happened". This module answers
"what did we choose", and they are separate on purpose. Comparing rules is
where multiple-comparisons risk enters: picking the best of N held-out
results is test-set reuse however clean each run was, so the act of choosing
needs its own vocabulary, its own accounting and its own refusals.

Three rules, all enforced here rather than documented and hoped for:

1. **Ranking uses validation evidence.** The default criterion is validation
   ``compounded_excess_return``. Development metrics are diagnostics.
   **TEST metrics are never selectable** - not through the API, the CLI or
   this module - and a request naming them is refused before anything is
   computed.
2. **No silent fallback.** A candidate with no qualifying validation
   evidence is ``UNRANKABLE`` with a reason. Ranking it on development
   evidence instead would rank a rule on the data it was shaped against, and
   would do so invisibly, because the output column would look identical.
3. **The held-out window has a budget.** ``authorise_test_consultation``
   refuses once the *derived* consultation count reaches the configured
   maximum (default 1). The count comes from ``hypothesis_evaluations``, so
   a direct low-level Phase 4 call cannot bypass it: the evaluation it
   creates lands in the same ledger, and the next Phase 5 use of that
   evidence is refused.
"""

from __future__ import annotations

import functools
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy.orm import Session

from app.backtest.config import canonical_decimal_text, canonical_utc_text
from app.config import Settings, get_settings
from app.database.models import (
    AnalysisReport,
    DecidedBy,
    SelectionDecision,
    SelectionDecisionKind,
    SpecificationRecord,
)
from app.evaluation.aggregate import Aggregate, ComparabilityKey
from app.evaluation.trusted import (
    enforce_held_out_budget,
    reconstruct_decision,
    verify_reference,
)
from app.observability import get_logger
from app.tracking import repository as tracking

logger = get_logger(__name__)

#: Roles a rule may be *shaped and checked* on. Ranking may read these.
IN_SAMPLE_ROLES: frozenset[str] = frozenset({"development", "validation"})

#: The role rankings may never read, and reports may only read under budget.
HELD_OUT_ROLE = "test"

#: The default, and the only ranking criterion Phase 5 ships. Named rather
#: than implied, because the criterion is part of a ranking's meaning.
DEFAULT_RANKING_CRITERION = "validation_compounded_excess_return"

#: Criteria a caller may ask for. Development is diagnostic-only and is
#: deliberately absent: exposing it would make "rank on the data you fitted
#: to" a one-word request.
RANKING_CRITERIA: frozenset[str] = frozenset({DEFAULT_RANKING_CRITERION})


class SelectionReason(StrEnum):
    """Stable, safe refusal codes. Chosen by code, never built from input."""

    TEST_BUDGET_EXCEEDED = "test_budget_exceeded"
    TEST_METRICS_AS_CRITERION = "test_metrics_as_criterion"
    UNKNOWN_CRITERION = "unknown_ranking_criterion"
    NO_QUALIFYING_EVIDENCE = "no_qualifying_evidence"
    AS_OF_PRECEDES_EVIDENCE = "as_of_precedes_evidence"
    REPORT_ABSENT = "report_absent"
    #: The evidence offered for the ranking criterion is not validation-role
    #: evidence, whatever argument it arrived in (P5-03).
    EVIDENCE_ROLE_NOT_VALIDATION = "evidence_role_not_validation"


class UnrankableReason(StrEnum):
    """Why a candidate was listed rather than ranked."""

    NO_VALIDATION_EVIDENCE = "no_validation_evidence"
    CRITERION_UNDEFINED = "criterion_undefined"


class SelectionError(ValueError):
    """A selection was refused. Nothing was written."""

    def __init__(self, reason: SelectionReason, detail: str) -> None:
        self.reason = reason
        super().__init__(f"{reason.value}: {detail}")


class TestBudgetExceeded(SelectionError):
    """The held-out window has already been consulted as often as allowed.

    Raised *before* an experiment, an evaluation, a report or a decision row
    exists. The message names the hash prefix, the budget and the count -
    never caller-supplied text, which is the P4-01 rule.
    """

    def __init__(self, specification_hash: str, used: int, budget: int) -> None:
        self.specification_hash = specification_hash
        self.used = used
        self.budget = budget
        super().__init__(
            SelectionReason.TEST_BUDGET_EXCEEDED,
            f"specification {specification_hash[:12]} has {used} qualifying test "
            f"consultation(s) and the budget is {budget}; re-examining the "
            "held-out window would be test-set reuse",
        )


@dataclass(frozen=True, slots=True)
class TestConsultationBudget:
    """The derived ledger reading for one rule, and the limit it faces."""

    specification_hash: str
    used: int
    budget: int
    evaluation_ids: tuple[str, ...]

    @property
    def remaining(self) -> int:
        return max(self.budget - self.used, 0)

    @property
    def exhausted(self) -> bool:
        return self.used >= self.budget

    def as_dict(self) -> dict[str, Any]:
        return {
            "specification_hash": self.specification_hash,
            "used": self.used,
            "budget": self.budget,
            "remaining": self.remaining,
            "evaluation_ids": list(self.evaluation_ids),
        }


def consultation_budget(
    session: Session, specification_hash: str, *, settings: Settings | None = None
) -> TestConsultationBudget:
    """Read the ledger. No counter table, no cache - the rows are the count.

    Not ``test_consultation_budget``: pytest collects any imported callable
    whose name begins with ``test_``, so that spelling turned a public API
    function into a phantom failing test in every module that imported it.
    """
    settings = settings or get_settings()
    rows = tracking.held_out_consultations(session, specification_hash)
    return TestConsultationBudget(
        specification_hash=specification_hash,
        used=len(rows),
        budget=settings.max_test_consultations_per_specification,
        evaluation_ids=tuple(row.evaluation_id for row in rows),
    )


def authorise_test_consultation(
    session: Session,
    specification_hash: str,
    *,
    settings: Settings | None = None,
    purpose: str = "evaluation",
) -> TestConsultationBudget:
    """The one door every supported Phase 5 TEST path goes through.

    Call it before running a test-window evaluation, before generating a
    report that leans on test evidence, and before writing a decision based
    on it. It raises :class:`TestBudgetExceeded` when the derived count has
    already reached the budget, so the refusal always precedes the write.

    It does **not** reach into Phase 4. Accepted Phase 4 code is unchanged
    and does not depend on this phase; what closes the loop is that the
    count is derived from the shared ledger, so an evaluation created by a
    lower-level call still counts here.
    """
    reading = consultation_budget(session, specification_hash, settings=settings)
    if reading.exhausted:
        logger.info(
            "test_consultation_refused",
            component="evaluation",
            event_type="test_consultation_refused",
            specification_hash=specification_hash,
            reason=SelectionReason.TEST_BUDGET_EXCEEDED.value,
        )
        raise TestBudgetExceeded(specification_hash, reading.used, reading.budget)
    logger.info(
        "test_consultation_authorised",
        component="evaluation",
        event_type="test_consultation_authorised",
        specification_hash=specification_hash,
        reason=purpose,
    )
    return reading


def guard_ranking_criterion(criterion: str, *, split_roles: frozenset[str]) -> None:
    """Refuse a ranking that would select on the held-out window.

    Two doors, because a caller can arrive by two routes: naming a test
    criterion, or handing in test-role evidence and asking for a ranking
    over it. A third door - evidence of the *wrong in-sample* role arriving
    in the ``validation`` argument - is closed by
    :func:`guard_ranking_evidence`.
    """
    if criterion not in RANKING_CRITERIA:
        if HELD_OUT_ROLE in criterion:
            raise SelectionError(
                SelectionReason.TEST_METRICS_AS_CRITERION,
                "the held-out window is for final reporting, never for choosing; "
                f"supported criteria: {sorted(RANKING_CRITERIA)}",
            )
        raise SelectionError(
            SelectionReason.UNKNOWN_CRITERION,
            f"{criterion!r} is not a supported criterion; "
            f"supported: {sorted(RANKING_CRITERIA)}",
        )
    if HELD_OUT_ROLE in split_roles:
        raise SelectionError(
            SelectionReason.TEST_METRICS_AS_CRITERION,
            "test-role evidence was supplied to a ranking; rank on validation "
            "and report the held-out result separately",
        )


def guard_ranking_evidence(candidate: Candidate) -> None:
    """The criterion evidence must *be* validation evidence.

    ``candidate_from_hash(..., validation=x)`` names a slot. It does not make
    ``x`` validation evidence, and P5-03 was that the ranking believed the
    name: a development aggregate passed in that argument was ranked as
    though it had been checked out of sample.

    The role is read from ``Aggregate.split_roles``, which ``aggregate_runs``
    derives from the persisted ``hypothesis_evaluations.split_role`` of the
    rows it was given - never from an argument name. A caller could still
    forge the field on a hand-built object; that is caught at the persistence
    boundary, where the aggregate is recomputed from the record
    (:mod:`app.evaluation.trusted`).

    ``validation is None`` is not an error here: it is UNRANKABLE, which the
    ranking reports rather than raises.
    """
    if candidate.validation is None:
        return
    roles = set(candidate.validation.split_roles)
    if roles == {VALIDATION_ROLE}:
        return
    if not roles:
        raise SelectionError(
            SelectionReason.EVIDENCE_ROLE_NOT_VALIDATION,
            "the ranking evidence cites no research evaluation, so its role "
            "cannot be established; a rule is ranked on validation evidence "
            "or not at all",
        )
    if HELD_OUT_ROLE in roles:
        raise SelectionError(
            SelectionReason.TEST_METRICS_AS_CRITERION,
            "held-out evidence was supplied as the ranking criterion",
        )
    raise SelectionError(
        SelectionReason.EVIDENCE_ROLE_NOT_VALIDATION,
        f"the ranking evidence is {', '.join(sorted(roles))}-role, not "
        "validation; development results are diagnostics and are never a "
        "silent substitute",
    )


#: The role a ranking criterion must be drawn from.
VALIDATION_ROLE = "validation"


@dataclass(frozen=True, slots=True)
class Candidate:
    """One rule in a comparison, with the evidence it is judged on.

    The identity fields are the *persisted* ones, resolved from
    ``strategy_specifications`` and ``research_hypotheses`` by
    :func:`candidate_from_hash` rather than supplied by a caller. Phase 4
    learned this three times (P4-03, P4F-01, P4FA-01): a handle is how a
    request names a row, never what a record is written from.
    """

    specification_hash: str
    specification_id: str
    specification_version: int
    hypothesis_id: str
    hypothesis_version: int
    validation: Aggregate | None
    development: Aggregate | None
    test_consultations: int

    @property
    def criterion_value(self) -> Decimal | None:
        if self.validation is None:
            return None
        return self.validation.compounded_excess_return

    @property
    def sign_stability(self) -> Decimal | None:
        return None if self.validation is None else self.validation.sign_stability

    @property
    def included_count(self) -> int:
        return 0 if self.validation is None else self.validation.included_count

    @property
    def first_experiment_id(self) -> str:
        if self.validation is None or not self.validation.included_experiment_ids:
            return ""
        return min(self.validation.included_experiment_ids)

    def unrankable_reason(self) -> UnrankableReason | None:
        if self.validation is None or self.validation.included_count == 0:
            return UnrankableReason.NO_VALIDATION_EVIDENCE
        if self.criterion_value is None:
            return UnrankableReason.CRITERION_UNDEFINED
        return None

    def as_dict(self) -> dict[str, Any]:
        return {
            "specification_hash": self.specification_hash,
            "specification_id": self.specification_id,
            "specification_version": self.specification_version,
            "hypothesis_id": self.hypothesis_id,
            "hypothesis_version": self.hypothesis_version,
            "test_consultations": self.test_consultations,
            "validation": None if self.validation is None else self.validation.as_dict(),
            # Development is reported as a diagnostic, and labelled as one.
            "development_diagnostics": (
                None if self.development is None else self.development.as_dict()
            ),
        }


def candidate_from_hash(
    session: Session,
    specification_hash: str,
    *,
    validation: Aggregate | None,
    development: Aggregate | None = None,
    settings: Settings | None = None,
) -> Candidate:
    """Build a candidate, resolving its identity from the stored record.

    The specification row is looked up **by hash**, and the *accepted*
    version is preferred: a rule is identified by its content, and the
    decision's foreign keys must point at rows that exist. Refuses rather
    than inventing an identity when no such specification was ever stored.
    """
    from sqlalchemy import select as _select

    rows = list(
        session.execute(
            _select(SpecificationRecord)
            .where(SpecificationRecord.specification_hash == specification_hash)
            .order_by(SpecificationRecord.id)
        ).scalars()
    )
    accepted = [row for row in rows if row.status == "accepted"]
    record = (accepted or rows)[0] if rows else None
    if record is None:
        raise SelectionError(
            SelectionReason.NO_QUALIFYING_EVIDENCE,
            f"no stored specification has hash {specification_hash[:12]}",
        )
    reading = consultation_budget(session, specification_hash, settings=settings)
    return Candidate(
        specification_hash=record.specification_hash,
        specification_id=record.specification_id,
        specification_version=record.version,
        hypothesis_id=record.hypothesis_id,
        hypothesis_version=record.hypothesis_version,
        validation=validation,
        development=development,
        test_consultations=reading.used,
    )


@dataclass(frozen=True, slots=True)
class RankedCandidate:
    """A ranked entry, or an explicitly unranked one."""

    rank: int | None
    candidate: Candidate
    criterion: str
    criterion_value: Decimal | None
    unrankable_reason: UnrankableReason | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "criterion": self.criterion,
            "criterion_value": (
                None
                if self.criterion_value is None
                else canonical_decimal_text(self.criterion_value)
            ),
            "unrankable_reason": (
                None if self.unrankable_reason is None else self.unrankable_reason.value
            ),
            **self.candidate.as_dict(),
        }


@dataclass(frozen=True, slots=True)
class Ranking:
    """A comparison, with everything needed to read it sceptically."""

    as_of: datetime
    criterion: str
    comparability_key: ComparabilityKey
    ranked: tuple[RankedCandidate, ...]
    unrankable: tuple[RankedCandidate, ...]
    candidates_compared: int
    selection_hash: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "as_of": canonical_utc_text(self.as_of),
            "criterion": self.criterion,
            "comparability_key": self.comparability_key.as_dict(),
            "candidates_compared": self.candidates_compared,
            "ranked": [entry.as_dict() for entry in self.ranked],
            "unrankable": [entry.as_dict() for entry in self.unrankable],
            "selection_hash": self.selection_hash,
            "cited_experiment_ids": list(self.cited_experiment_ids),
            "cited_evaluation_ids": list(self.cited_evaluation_ids),
            "disclaimer": DISCLAIMER,
        }

    @property
    def cited_experiment_ids(self) -> tuple[str, ...]:
        ids: set[str] = set()
        for entry in self.ranked + self.unrankable:
            for aggregate in (entry.candidate.validation, entry.candidate.development):
                if aggregate is not None:
                    ids.update(aggregate.included_experiment_ids)
                    ids.update(aggregate.excluded_experiment_ids)
        return tuple(sorted(ids))

    @property
    def cited_evaluation_ids(self) -> tuple[str, ...]:
        ids: set[str] = set()
        for entry in self.ranked + self.unrankable:
            for aggregate in (entry.candidate.validation, entry.candidate.development):
                if aggregate is not None:
                    ids.update(aggregate.included_evaluation_ids)
                    ids.update(aggregate.excluded_evaluation_ids)
        return tuple(sorted(ids))

    @property
    def leader(self) -> Candidate | None:
        return self.ranked[0].candidate if self.ranked else None


def _latest_evidence_at(candidates: list[Candidate]) -> datetime | None:
    """The last instant any ranked candidate's evidence covers."""
    latest: datetime | None = None
    for candidate in candidates:
        for aggregate in (candidate.validation, candidate.development):
            if aggregate is None:
                continue
            for window in aggregate.windows:
                if window.period_end is not None and (
                    latest is None or window.period_end > latest
                ):
                    latest = window.period_end
    return latest


#: Attached to every ranking and report payload. A ranking describes recorded
#: history; reading it as a forecast is the error this phrase exists to block.
DISCLAIMER = (
    "Historical simulation on recorded data. A ranking describes what already "
    "happened in sample; it is not a prediction of future performance."
)


def _canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _descending(left: Decimal | None, right: Decimal | None) -> int:
    """Compare two Decimals descending, without arithmetic.

    P5-04 was one unary minus: ``-(value)`` is a *context-sensitive
    operation*, so at ``prec=6`` two values differing in the tenth digit
    rounded to the same key and the order flipped - and with the ``Inexact``
    trap armed, the caller's own trap fired inside a sort.

    Rich comparison on ``Decimal`` is exact: it neither rounds to the ambient
    precision nor touches the context's flags. So the comparator compares,
    and never computes.
    """
    if left is None and right is None:
        return 0
    if left is None:
        return 1
    if right is None:
        return -1
    if left > right:
        return -1
    if left < right:
        return 1
    return 0


def _compare_candidates(left: Candidate, right: Candidate) -> int:
    """The documented total order, as a comparator (docs/phase-5.md §9).

    1. validation ``compounded_excess_return``, descending
    2. validation ``sign_stability``, descending
    3. ``included_count``, descending
    4. ``specification_hash``, ascending
    5. earliest ``experiment_id``, ascending

    The last two are content-derived, so the order cannot depend on
    insertion order, ``dict`` iteration or locale; the first three are
    compared, not arithmetic, so it cannot depend on the decimal context.
    """
    for verdict in (
        _descending(left.criterion_value, right.criterion_value),
        _descending(left.sign_stability, right.sign_stability),
        # Integers: exact and context-free by construction.
        (right.included_count > left.included_count)
        - (right.included_count < left.included_count),
        (left.specification_hash > right.specification_hash)
        - (left.specification_hash < right.specification_hash),
        (left.first_experiment_id > right.first_experiment_id)
        - (left.first_experiment_id < right.first_experiment_id),
    ):
        if verdict:
            return verdict
    return 0


def rank_candidates(
    candidates: list[Candidate],
    *,
    as_of: datetime,
    comparability_key: ComparabilityKey,
    criterion: str = DEFAULT_RANKING_CRITERION,
) -> Ranking:
    """Order candidates on validation evidence, totally and reproducibly.

    The tie-break chain, in order, ending in two content-derived keys so the
    result cannot depend on insertion order, ``dict`` iteration or locale:

    1. validation ``compounded_excess_return``, descending
    2. validation ``sign_stability``, descending
    3. ``included_count``, descending
    4. ``specification_hash``, ascending
    5. earliest ``experiment_id``, ascending
    """
    roles: set[str] = set()
    for candidate in candidates:
        for aggregate in (candidate.validation, candidate.development):
            if aggregate is not None:
                roles.update(aggregate.split_roles)
    guard_ranking_criterion(criterion, split_roles=frozenset(roles))

    if not candidates:
        raise SelectionError(
            SelectionReason.NO_QUALIFYING_EVIDENCE, "no candidates were supplied"
        )

    for candidate in candidates:
        guard_ranking_evidence(candidate)

    # A ranking may not claim to be "as of" an instant before the evidence it
    # ranks (P5-10). Checked here as well as at report assembly, because a
    # ranking is itself a dated claim - and a ranking-only report has no
    # aggregates argument for the report gate to look at.
    latest = _latest_evidence_at(candidates)
    if latest is not None and as_of < latest:
        raise SelectionError(
            SelectionReason.AS_OF_PRECEDES_EVIDENCE,
            f"as_of {as_of.isoformat()} precedes ranked evidence ending "
            f"{latest.isoformat()}",
        )

    rankable = [item for item in candidates if item.unrankable_reason() is None]
    unrankable = [item for item in candidates if item.unrankable_reason() is not None]

    rankable.sort(key=functools.cmp_to_key(_compare_candidates))
    unrankable.sort(key=lambda item: (item.specification_hash, item.first_experiment_id))

    ranked = tuple(
        RankedCandidate(
            rank=index,
            candidate=item,
            criterion=criterion,
            criterion_value=item.criterion_value,
            unrankable_reason=None,
        )
        for index, item in enumerate(rankable, start=1)
    )
    listed = tuple(
        RankedCandidate(
            rank=None,
            candidate=item,
            criterion=criterion,
            criterion_value=item.criterion_value,
            unrankable_reason=item.unrankable_reason(),
        )
        for item in unrankable
    )

    identity = {
        "as_of": canonical_utc_text(as_of),
        "criterion": criterion,
        "comparability_key": comparability_key.as_dict(),
        "order": [
            {
                "specification_hash": entry.candidate.specification_hash,
                "criterion_value": (
                    None
                    if entry.criterion_value is None
                    else canonical_decimal_text(entry.criterion_value)
                ),
            }
            for entry in ranked
        ],
        "unrankable": [
            {
                "specification_hash": entry.candidate.specification_hash,
                "reason": entry.unrankable_reason.value if entry.unrankable_reason else None,
            }
            for entry in listed
        ],
    }
    return Ranking(
        as_of=as_of,
        criterion=criterion,
        comparability_key=comparability_key,
        ranked=ranked,
        unrankable=listed,
        candidates_compared=len(candidates),
        selection_hash=_hash(identity),
    )


def record_decision(
    session: Session,
    *,
    ranking: Ranking,
    candidate: Candidate,
    decision: SelectionDecisionKind,
    reason_code: str,
    decided_by: DecidedBy = DecidedBy.SYSTEM,
    approver_id: str | None = None,
    approved_at: datetime | None = None,
    reason_note: str | None = None,
    report_id: str | None = None,
    uses_test_evidence: bool = False,
    settings: Settings | None = None,
    decision_id: str | None = None,
) -> SelectionDecision:
    """Append one decision, verified against the record, citing its rows.

    Everything a caller hands in is checked against persisted rows before a
    row is written, because a decision is the most consequential thing this
    phase records:

    * the hypothesis and specification versions exist, the specification
      belongs to that hypothesis, and its hash is the stored hash - on both
      engines, so SQLite and PostgreSQL refuse the same orphan (P5-11);
    * every aggregate the candidate carries is **recomputed** from its cited
      rows and must agree, so a forged metric or a mis-paired evaluation
      cannot be recorded (P5-02);
    * the evidence's roles are read off those rows, and any held-out role
      spends the budget - no flag required, and no caller-supplied hash
      consulted (P5-01);
    * the consultation count is re-read **now**, inside this transaction, so
      a count captured before the held-out window was used cannot be stored
      as though it were current (P5-01).

    ``evidence`` carries the persisted ids, so the decision is
    reconstructable without trusting any derived artefact; ``report_id`` is
    an optional pointer, verified to exist when supplied.
    """
    # 1. References, identity and hash - the same check on every engine.
    verify_reference(
        session,
        hypothesis_id=candidate.hypothesis_id,
        hypothesis_version=candidate.hypothesis_version,
        specification_id=candidate.specification_id,
        specification_version=candidate.specification_version,
        specification_hash=candidate.specification_hash,
    )
    # 2. Rebuild the candidate *and the ranking* from persisted rows. The
    #    ranking's metadata is the decision's audit trail, so it is recomputed
    #    rather than copied: criterion, comparison count, as_of and
    #    selection_hash all come from the reconstruction (P5F-03), and the
    #    chosen candidate must be one the rebuilt ranking contains.
    reconstruction = reconstruct_decision(
        session, ranking=ranking, candidate=candidate, settings=settings
    )
    trusted = reconstruction.evidence
    # From here the reconstruction *is* the decision. Both names are rebound
    # so that nothing below can reach the caller's objects by accident: the
    # evidence dict, the comparison count, the criterion, the as_of and the
    # selection hash are all written from what the record produced (P5A-03).
    ranking = reconstruction.ranking
    candidate = reconstruction.candidate
    # 3. The budget follows the evidence, not the caller's flag.
    enforce_held_out_budget(
        session,
        trusted,
        settings=settings,
        specification_hash=candidate.specification_hash,
        purpose="selection_decision",
    )
    if uses_test_evidence and not trusted.uses_held_out:
        # The caller says it is spending the held-out window even though the
        # cited evidence is not held-out. Honour the claim rather than
        # silently ignoring it: an explicit spend is still a spend.
        authorise_test_consultation(
            session,
            candidate.specification_hash,
            settings=settings,
            purpose="selection_decision",
        )
    if report_id is not None:
        from sqlalchemy import select as _select

        found = session.execute(
            _select(AnalysisReport.report_id).where(AnalysisReport.report_id == report_id)
        ).scalar_one_or_none()
        if found is None:
            raise SelectionError(
                SelectionReason.REPORT_ABSENT,
                "the cited report does not exist; a decision may cite no report, "
                "but it may not cite a missing one",
            )

    evidence = {
        "specification_hash": candidate.specification_hash,
        "specification_id": candidate.specification_id,
        "specification_version": candidate.specification_version,
        "hypothesis_id": candidate.hypothesis_id,
        "hypothesis_version": candidate.hypothesis_version,
        "validation": (
            None
            if candidate.validation is None
            else {
                "included_experiment_ids": list(candidate.validation.included_experiment_ids),
                "included_evaluation_ids": list(candidate.validation.included_evaluation_ids),
                "excluded_experiment_ids": list(candidate.validation.excluded_experiment_ids),
                "excluded_evaluation_ids": list(candidate.validation.excluded_evaluation_ids),
            }
        ),
        "development_diagnostics": (
            None
            if candidate.development is None
            else {
                "included_experiment_ids": list(candidate.development.included_experiment_ids),
                "included_evaluation_ids": list(candidate.development.included_evaluation_ids),
            }
        ),
        "ranking_selection_hash": ranking.selection_hash,
        "uses_test_evidence": uses_test_evidence,
    }

    # 4. Re-read the ledger inside this transaction: the number stored is
    #    what the record says now, never what the candidate remembered.
    current = consultation_budget(
        session, candidate.specification_hash, settings=settings
    )

    row = SelectionDecision(
        decision_id=decision_id or str(uuid.uuid4()),
        hypothesis_id=candidate.hypothesis_id,
        hypothesis_version=candidate.hypothesis_version,
        specification_id=candidate.specification_id,
        specification_version=candidate.specification_version,
        specification_hash=candidate.specification_hash,
        decision=decision,
        decided_by=decided_by,
        approver_id=approver_id,
        approved_at=approved_at,
        reason_code=reason_code,
        reason_note=reason_note,
        report_id=report_id,
        evidence=evidence,
        candidates_compared=ranking.candidates_compared,
        test_consultations=current.used,
        comparability_key=ranking.comparability_key.as_dict(),
        ranking_criterion=ranking.criterion,
        as_of=ranking.as_of,
        selection_hash=ranking.selection_hash,
    )
    session.add(row)
    session.flush()
    logger.info(
        "selection_decision_recorded",
        component="evaluation",
        event_type="selection_decision_recorded",
        specification_hash=candidate.specification_hash,
        status=decision.value,
        reason=reason_code,
    )
    return row
