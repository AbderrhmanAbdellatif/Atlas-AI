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

There is exactly one supported rule in this module, and P5F-01 … P5F-08 were
each a place where it held for one section of an artefact and not the next:

    **Persisted rows are authoritative. A derived caller object - an
    Aggregate, a Candidate, a Ranking, a ReportPayload, a ProvenanceChain -
    is a transport object only.**

A transport object says what a caller would like recorded. It never becomes
authoritative by having passed a builder function, because a builder proves
something about the object at the moment it was built and a payload can be
edited afterwards, a database link can be dropped afterwards, and a ledger
can advance afterwards.

Which function to reach for, and what it promises:

*Trusted reconstructions - safe to persist. Each returns values rebuilt from
persisted rows and refuses rather than repairing:*

``reconstruct_report``
    The whole report: every aggregate, the ranking section, the citations,
    the evidence's roles and the latest evidence instant. Use this before any
    report write.
``reconstruct_decision``
    The whole decision: the candidate's validation role, and the ranking's
    criterion, comparison count, ``as_of`` and ``selection_hash``. Use this
    before any decision write.
``rebuild_ranking``
    One ranking section, recomputed from trusted candidates.
``rebuild_report_body``
    The whole canonical payload, reassembled from trusted parts: the
    aggregates and ranking from their reconstructions, the suitability
    verdicts re-judged, the provenance walked again, and the comparability
    key and the config/dataset/collection citations derived from those. A
    report may be persisted only when its own body equals this (P5A-04).
``rebuild_aggregate_payload``
    One aggregate payload, recomputed from the rows its accounting cites.
``discover_related_evidence``
    The evaluations the record attaches to a set of experiments, whether or
    not they were cited. Role and budget discovery must start here, never
    from a citation list - on **both** write paths. P5A-01 was that the
    decision path still started from the citations, so a held-out experiment
    in the development slot with its evaluation id dropped carried no role.
``provenance_gaps``
    Provenance re-resolved against current rows; empty means it still holds.

*Guards - they refuse, but they return nothing you may persist:*
``load_evidence``, ``verify_aggregate``, ``verify_aggregate_payload``,
``verify_candidate``, ``require_validation_evidence``,
``enforce_held_out_budget``, ``verify_reference``.

*Unsafe to persist directly, by construction:* anything a caller handed in.
In particular ``Aggregate``, ``Candidate``, ``Ranking`` and ``ReportPayload``
instances, and any value read out of ``ReportPayload.body`` - including
metrics, citation lists, ``as_of`` and ``selection_hash`` - until a
reconstruction above has agreed with it.

The one field exempted from equality is a candidate's ``test_consultations``;
:func:`_without_ledger_reading` says why, and the count that is *written* is
still re-read inside the write transaction.

Everything else a write path persists is derived. The complete list of values
that are **not** - four in a report, eight in a decision, each a question or
an act rather than a claim about rows - is
:data:`CALLER_OWNED_REPORT_FIELDS` and :data:`CALLER_OWNED_DECISION_FIELDS`.
The test for any new field: can it be derived from persisted Atlas records?
If yes, derive it. If no, validate it explicitly and name it there.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any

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
    """The evidence behind a verified aggregate payload.

    Thin wrapper over :func:`rebuild_aggregate_payload` for callers that need
    only the evidence; the reconstruction itself is what persistence uses.
    """
    _, evidence = rebuild_aggregate_payload(session, body)
    return evidence


def rebuild_aggregate_payload(
    session: Session, body: dict[str, object]
) -> tuple[Aggregate, TrustedEvidence]:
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
    return recomputed, evidence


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
            # One window definition everywhere: [start, end). The experiment's
            # period is already half-open and so is the window suitability
            # judges, so the end is passed exactly. Adding one timeframe here
            # asked for a bar beyond the window, which let a run be excluded as
            # "unusable" for want of the *next* window's first candle - the
            # persistence-side twin of the API bug in P5F-05 (P5A-05).
            window_end=experiment.period_end,
        )
        if judgement.judgement is not Suitability.UNUSABLE:
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE,
                f"experiment {experiment_id[:12]} was excluded as unusable, but "
                f"the record judges it {judgement.judgement.value}",
            )


def _require_hypothesis_relationship(
    specification: SpecificationRecord, hypothesis_id: str, hypothesis_version: int
) -> None:
    """The specification's stored relationship is the whole relationship.

    Checking ``hypothesis_id`` alone accepted a reference to the right
    hypothesis at the *wrong version* (P5F-08): specification v1 is derived
    from hypothesis v1, and once hypothesis v2 exists a caller could file a
    decision claiming v2's reasoning while citing v1's rule. The pair is
    stored on the specification row precisely so the relationship is a fact
    about the record, so both halves are compared against it.
    """
    if specification.hypothesis_id != hypothesis_id:
        raise TrustedEvidenceError(
            TrustReason.SPECIFICATION_MISMATCH,
            "the specification belongs to a different hypothesis",
        )
    if specification.hypothesis_version != hypothesis_version:
        raise TrustedEvidenceError(
            TrustReason.SPECIFICATION_MISMATCH,
            f"the specification is derived from hypothesis "
            f"v{specification.hypothesis_version}, not v{hypothesis_version}",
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
    _require_hypothesis_relationship(
        specification, candidate.hypothesis_id, candidate.hypothesis_version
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
    _require_hypothesis_relationship(specification, hypothesis_id, hypothesis_version)
    if specification.specification_hash != specification_hash:
        raise TrustedEvidenceError(
            TrustReason.SPECIFICATION_MISMATCH,
            "the specification hash does not match the stored row",
        )


# --------------------------------------------------------------------------
# The authoritative write boundary.
#
# Everything above verifies one object at a time, which left the shape P5F-01
# through P5F-08 all exploited: a report has several sections, and verifying
# some of them is not verifying the report. A caller could hand over genuine
# aggregates and a forged ranking, genuine citations and a hidden held-out
# evaluation, or a provenance chain that was complete when it was built and
# broken by the time it was stored.
#
# So the rule below is whole-artefact, not per-object: nothing is persisted
# that was not rebuilt here from persisted rows. The functions return trusted
# reconstructions; the write paths persist those and never their arguments.
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TrustedCitations:
    """The one canonical union of evidence ids a report rests on."""

    experiment_ids: frozenset[str]
    evaluation_ids: frozenset[str]
    #: The collection runs that stored the candles behind that evidence,
    #: derived from persisted lineage rather than from any caller list.
    collection_run_ids: frozenset[int] = frozenset()


@dataclass(frozen=True, slots=True)
class TrustedReport:
    """A report as the record says it is, rebuilt from persisted rows.

    ``citations`` are derived from the evidence every section actually used,
    so the indexed columns, the hashed payload and the rows can never tell
    three stories. ``latest_evidence_at`` comes from the loaded rows rather
    than from any value the payload carried, which is what makes the ``as_of``
    bound survive a payload edited after it was built (P5F-07).
    """

    aggregates: tuple[Aggregate, ...]
    ranking_body: dict[str, Any] | None
    citations: dict[str, list[str]]
    evidence: TrustedEvidence
    latest_evidence_at: datetime | None
    #: The whole canonical payload, reassembled from the trusted parts. A
    #: report may be persisted only when its own body equals this (P5A-04).
    body: dict[str, Any] | None = None
    #: The experiment and evaluation ids a provenance chain must cover: what
    #: the report's sections cite, not what reverse discovery later adds.
    provenance_scope: tuple[tuple[str, ...], tuple[str, ...]] = ((), ())


def canonical_typed_json(value: Any) -> str:
    """Canonical JSON, used only for *comparison* inside this module.

    ``report.canonical_json`` is the authority on the bytes a report hashes
    over; this is the same shape with the same flags, defined here so the
    trust boundary can compare typed values without importing the module that
    imports it.

    Its whole purpose is that ``json.dumps`` distinguishes what ``==`` does
    not. In Python ``True == 1`` and ``False == 0``, so a caller could flip a
    reconstructed integer counter to a boolean and a ``dict ==`` comparison
    would call the payload unchanged - while the stored canonical bytes said
    ``true`` where the record says ``1`` (P5B-03).
    """
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def _without_derived_stamp(body: Any) -> Any:
    """A report body without the two sections the system supplies itself.

    Both are *derived and substituted* rather than compared, because comparing
    a value the record replaces would turn a substitution into a refusal:

    * ``versions.code_version`` - the build that is actually running;
    * the whole ``citations`` block - all five lists are trusted *sets*,
      not caller-defined sequences. They legitimately contain rows a correctly
      built payload cannot list, because a builder cannot see what provenance
      chains reach or what reverse discovery finds (P5C-01, P5D-01), and their
      order carries no meaning (P5D-03). Membership is still checked, below.

    What is *not* relaxed: the payload may not cite anything the union does
    not contain. That check lives in ``persist_report`` and is what still
    refuses a citation naming another run.
    """
    if not isinstance(body, dict):
        return body
    trimmed = copy.deepcopy(body)
    versions = trimmed.get("versions")
    if isinstance(versions, dict):
        versions.pop("code_version", None)
    trimmed.pop("citations", None)
    return trimmed


def typed_equal(left: Any, right: Any) -> bool:
    """Do two structures agree as *JSON*, types included?"""
    return canonical_typed_json(_without_derived_stamp(left)) == canonical_typed_json(
        _without_derived_stamp(right)
    )


def _parse_instant(value: object, *, what: str) -> datetime:
    """Read a timestamp out of a payload, or refuse it."""
    if not isinstance(value, str):
        raise TrustedEvidenceError(
            TrustReason.METRICS_NOT_REPRODUCIBLE, f"{what} is not a timestamp"
        )
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise TrustedEvidenceError(
            TrustReason.METRICS_NOT_REPRODUCIBLE, f"{what} is not a timestamp"
        ) from error
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def trusted_collection_runs_for_evidence(
    session: Session, experiments: tuple[Experiment, ...]
) -> frozenset[int]:
    """The collection runs behind a set of trusted experiments.

    P5E-01: a ranking is evidence, and the candles behind that evidence were
    stored by collection runs the record can name - but the run ids only ever
    reached a report through its *provenance* section. A ranking-only report
    therefore cited no lineage at all, and a reader could not get from the
    ranking to the data collection that produced it without one.

    The ranking itself is enough to ask the question. The answer comes from
    the same window scope :mod:`app.tracking.provenance` resolves - the same
    series, the same half-open window - so a report and its provenance chain
    cannot disagree about which runs are involved.
    """
    from app.tracking.provenance import collection_runs_for_window

    found: set[int] = set()
    for row in experiments:
        found.update(
            collection_runs_for_window(
                session,
                exchange=row.exchange,
                symbol=row.symbol,
                timeframe=row.timeframe,
                period_start=row.period_start,
                period_end=row.period_end,
            )
        )
    return frozenset(found)


def discover_related_evidence(
    session: Session, experiment_ids: tuple[str, ...]
) -> TrustedEvidence:
    """The evaluations the *record* attaches to a set of experiments.

    P5F-01 was that role discovery started from the caller's citation list.
    Omit the reverse link - cite the experiment, not the held-out evaluation
    that judged it - and the write looked validation-only while spending the
    held-out window. The relationship is persisted, so it is read from the
    database: any evaluation whose ``experiment_id`` names a cited experiment
    is part of what this report rests on, whether or not it was cited.
    """
    if not experiment_ids:
        return TrustedEvidence(
            experiments=(),
            evaluations=(),
            roles=frozenset(),
            specification_hashes=frozenset(),
            latest_evidence_at=None,
        )
    rows = list(
        session.execute(
            select(HypothesisEvaluation).where(
                HypothesisEvaluation.experiment_id.in_(sorted(set(experiment_ids)))
            )
        ).scalars()
    )
    latest: datetime | None = None
    for row in rows:
        latest = _latest(latest, row.period_end)
    return TrustedEvidence(
        experiments=(),
        evaluations=tuple(rows),
        roles=frozenset(row.split_role for row in rows if row.split_role),
        specification_hashes=frozenset(
            row.specification_hash for row in rows if row.specification_hash
        ),
        latest_evidence_at=latest,
    )


class _Accumulator:
    """Collects the evidence every verified section rested on."""

    def __init__(self) -> None:
        self.experiments: dict[str, Experiment] = {}
        self.evaluations: dict[str, HypothesisEvaluation] = {}
        self.roles: set[str] = set()
        self.hashes: set[str] = set()
        self.latest: datetime | None = None

    def absorb(self, evidence: TrustedEvidence) -> None:
        for row in evidence.experiments:
            self.experiments[row.experiment_id] = row
        for row in evidence.evaluations:
            self.evaluations[row.evaluation_id] = row
        self.roles |= set(evidence.roles)
        self.hashes |= set(evidence.specification_hashes)
        self.latest = _latest(self.latest, evidence.latest_evidence_at)

    def as_evidence(self) -> TrustedEvidence:
        return TrustedEvidence(
            experiments=tuple(self.experiments[key] for key in sorted(self.experiments)),
            evaluations=tuple(self.evaluations[key] for key in sorted(self.evaluations)),
            roles=frozenset(self.roles),
            specification_hashes=frozenset(self.hashes),
            latest_evidence_at=self.latest,
        )


def _require_specification_owns_evidence(
    digest: str, sections: list[TrustedEvidence]
) -> None:
    """A rule may only be ranked on evidence that belongs to it.

    P5A-02: ``candidate_from_hash(other_hash, validation=these_metrics)``
    produced a candidate whose identity was a real, accepted specification and
    whose numbers were another rule's. Every check passed individually - the
    hash resolved, the metrics recomputed from their own cited rows - because
    nothing compared the two. The evaluation rows carry the specification hash
    they were filed under, so the comparison is against the record.
    """
    for evidence in sections:
        hashes = set(evidence.specification_hashes)
        if hashes and hashes != {digest}:
            raise TrustedEvidenceError(
                TrustReason.SPECIFICATION_MISMATCH,
                f"evidence filed under {', '.join(sorted(h[:12] for h in hashes))} "
                f"cannot be ranked as specification {digest[:12]}",
            )


def rebuild_ranking(session: Session, body: dict[str, Any]) -> tuple[Any, TrustedEvidence]:
    """Recompute a whole ranking section from persisted rows.

    Every number a ranking reports is derived: the criterion value is the
    validation aggregate's excess return, the order is the tie-break chain,
    ``candidates_compared`` is how many candidates there were, and
    ``selection_hash`` is a hash of all of it. So none of them is read from
    the payload - each candidate's aggregates are recomputed from the rows
    its own accounting cites, its identity is resolved from the
    specification record, and the ranking is then computed again from those
    trusted candidates (P5F-02).

    The caller still chooses the ``as_of`` and the ``criterion``, because
    those are the question being asked rather than an answer; both are
    validated by :func:`rank_candidates`, which refuses a criterion the
    evidence's roles do not permit and an ``as_of`` that precedes the
    evidence it ranks.
    """
    from app.evaluation.selection import candidate_from_hash, rank_candidates

    collected = _Accumulator()
    entries = list(body.get("ranked") or []) + list(body.get("unrankable") or [])
    if not entries:
        raise TrustedEvidenceError(
            TrustReason.NO_EVIDENCE, "the ranking section lists no candidates"
        )

    candidates = []
    key = None
    for entry in entries:
        if not isinstance(entry, dict):
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE, "a ranking entry is not a mapping"
            )
        rebuilt: dict[str, Aggregate | None] = {}
        entry_evidence: list[TrustedEvidence] = []
        for name, section in (
            ("validation", entry.get("validation")),
            ("development", entry.get("development_diagnostics")),
        ):
            if section is None:
                rebuilt[name] = None
                continue
            if not isinstance(section, dict):
                raise TrustedEvidenceError(
                    TrustReason.METRICS_NOT_REPRODUCIBLE,
                    f"a ranking entry's {name} evidence is not a mapping",
                )
            aggregate, evidence = rebuild_aggregate_payload(session, section)
            collected.absorb(evidence)
            rebuilt[name] = aggregate
            entry_evidence.append(evidence)
            if key is None:
                key = aggregate.comparability_key

        digest = entry.get("specification_hash")
        if not isinstance(digest, str) or not digest:
            raise TrustedEvidenceError(
                TrustReason.REFERENCE_ABSENT, "a ranking entry names no specification"
            )
        # A rule must own the metrics it is ranked on. The evidence's
        # specification hash is read off the persisted evaluation rows, so
        # pairing one rule's metrics with another rule's - genuine, accepted
        # hash included - is refused rather than recorded (P5A-02).
        _require_specification_owns_evidence(digest, entry_evidence)
        # Identity from the record, never from the entry: candidate_from_hash
        # resolves the specification and hypothesis versions and re-reads the
        # consultation ledger.
        candidates.append(
            candidate_from_hash(
                session,
                digest,
                validation=rebuilt["validation"],
                development=rebuilt["development"],
            )
        )

    if key is None:
        raise TrustedEvidenceError(
            TrustReason.NO_EVIDENCE,
            "the ranking cites no aggregate, so its comparability cannot be "
            "established from the record",
        )

    ranking = rank_candidates(
        candidates,
        as_of=_parse_instant(body.get("as_of"), what="the ranking's as_of"),
        comparability_key=key,
        criterion=str(body.get("criterion") or ""),
    )
    return ranking, collected.as_evidence()


def reconstruct_report(session: Session, body: dict[str, Any]) -> TrustedReport:
    """Rebuild every section of a report from persisted rows, or refuse.

    The single authoritative step the Phase 5 write paths were missing. In
    order: each aggregate is recomputed from the rows its accounting cites;
    the ranking section is recomputed from trusted candidates; the roles are
    widened by the evaluations the *record* attaches to the cited experiments
    (P5F-01); the citations are rebuilt from the evidence actually used
    (P5F-02); and the latest evidence instant is taken from those rows so the
    ``as_of`` bound rests on the record rather than on a cached value
    (P5F-07).
    """
    collected = _Accumulator()

    section = body.get("aggregates") or []
    if not isinstance(section, list):
        raise TrustedEvidenceError(
            TrustReason.METRICS_NOT_REPRODUCIBLE, "the aggregates section is not a list"
        )
    aggregates: list[Aggregate] = []
    for entry in section:
        if not isinstance(entry, dict):
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE, "an aggregate is not a mapping"
            )
        aggregate, evidence = rebuild_aggregate_payload(session, entry)
        collected.absorb(evidence)
        aggregates.append(aggregate)

    ranking_body = body.get("ranking")
    trusted_ranking_body: dict[str, Any] | None = None
    trusted_ranking: Any | None = None
    if ranking_body is not None:
        if not isinstance(ranking_body, dict):
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE, "the ranking section is not a mapping"
            )
        ranking, evidence = rebuild_ranking(session, ranking_body)
        collected.absorb(evidence)
        trusted_ranking = ranking
        trusted_ranking_body = ranking.as_dict()
        if trusted_ranking_body != ranking_body:
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE,
                "the ranking offered for persistence is not the ranking its "
                "cited rows produce",
            )

    # What a provenance chain must *explain* is what the report's own sections
    # rest on: the aggregates and the ranking. A chain covers its own subject
    # by construction, and a row the record attaches afterwards through
    # reverse discovery was never claimed by the caller at all - demanding a
    # chain for either would refuse an honest report. This is a coverage
    # scope, not a citation snapshot; the citations are frozen once, below.
    provenance_scope = (tuple(collected.experiments), tuple(collected.evaluations))

    # P5B-02: the provenance chains rest on persisted rows, so those rows are
    # evidence like any other - they count towards the budget, the
    # specification identity, the latest evidence instant and the citations.
    collected.absorb(provenance_sources(session, body))

    # P5D-01: **every discovery finishes before any citation is taken.**
    # Reverse discovery can add an evaluation the caller never named - an
    # aggregate may cite an experiment alone - so a snapshot taken before this
    # line disagreed with the union the body was built from, and the row's
    # indexed columns and its payload then named different evidence. There is
    # one discovery sequence and one snapshot, in that order.
    collected.absorb(discover_related_evidence(session, tuple(collected.experiments)))

    # The last discovery: the persisted candle lineage behind every trusted
    # experiment. It runs here, before the freeze, so the run ids are part of
    # the one union rather than a sixth list assembled later (P5E-01).
    lineage = trusted_collection_runs_for_evidence(
        session, tuple(collected.experiments[key] for key in sorted(collected.experiments))
    )

    # From here the union is frozen. The body, the indexed columns, the guards
    # and the hash all read this snapshot and nothing else.
    final = collected.as_evidence()
    trusted_body = rebuild_report_body(
        session,
        body,
        aggregates=tuple(aggregates),
        ranking=trusted_ranking,
        evidence=final,
        union=TrustedCitations(
            experiment_ids=frozenset(collected.experiments),
            evaluation_ids=frozenset(collected.evaluations),
            collection_run_ids=lineage,
        ),
    )
    stored = trusted_body.get("citations")
    citations = (
        {key: list(value) for key, value in stored.items()} if isinstance(stored, dict) else {}
    )
    return TrustedReport(
        aggregates=tuple(aggregates),
        ranking_body=trusted_ranking_body,
        citations=citations,
        evidence=final,
        latest_evidence_at=collected.latest,
        body=trusted_body,
        provenance_scope=provenance_scope,
    )


def provenance_sources(session: Session, body: dict[str, Any]) -> TrustedEvidence:
    """The persisted evidence a payload's provenance chains actually rest on.

    P5B-02 was that provenance was treated as descriptive JSON. A chain names
    an experiment and an evaluation, and its links carry that evaluation's
    split role, its specification hash and its period boundaries - every input
    the held-out budget, the specification identity and the ``as_of`` bound are
    computed from. A report whose *provenance* rests on held-out evidence is
    held-out-dependent, whatever its aggregates and its citation lists say.

    The ids are taken from the chain subjects and then **loaded from the
    database**, so the roles and hashes come from the rows rather than from the
    detail the chain happens to carry. Their reverse relationships are picked
    up by the single discovery pass in :func:`reconstruct_report`.
    """
    chains = body.get("provenance") or []
    if not isinstance(chains, list) or not chains:
        return TrustedEvidence(
            experiments=(),
            evaluations=(),
            roles=frozenset(),
            specification_hashes=frozenset(),
            latest_evidence_at=None,
        )

    experiment_ids: set[str] = set()
    evaluation_ids: set[str] = set()
    for chain in chains:
        if not isinstance(chain, dict):
            continue
        subject = chain.get("subject")
        if not isinstance(subject, dict):
            continue
        if subject.get("experiment_id"):
            experiment_ids.add(str(subject["experiment_id"]))
        if subject.get("evaluation_id"):
            evaluation_ids.add(str(subject["evaluation_id"]))
        for link in chain.get("links") or []:
            if not isinstance(link, dict):
                continue
            detail = link.get("detail")
            if not isinstance(detail, dict):
                continue
            if detail.get("experiment_id"):
                experiment_ids.add(str(detail["experiment_id"]))
            if detail.get("evaluation_id"):
                evaluation_ids.add(str(detail["evaluation_id"]))

    collected = _Accumulator()
    if experiment_ids or evaluation_ids:
        # Load without the ownership cross-check: a provenance chain legitimately
        # names an evaluation and the experiment it cites, and that pairing is
        # the chain's own subject rather than a citation list being audited.
        for experiment_id in sorted(experiment_ids):
            row = session.execute(
                select(Experiment).where(Experiment.experiment_id == experiment_id)
            ).scalar_one_or_none()
            if row is not None:
                collected.experiments[row.experiment_id] = row
                collected.latest = _latest(collected.latest, row.period_end)
        for evaluation_id in sorted(evaluation_ids):
            row = session.execute(
                select(HypothesisEvaluation).where(
                    HypothesisEvaluation.evaluation_id == evaluation_id
                )
            ).scalar_one_or_none()
            if row is not None:
                collected.evaluations[row.evaluation_id] = row
                collected.latest = _latest(collected.latest, row.period_end)
                if row.split_role:
                    collected.roles.add(row.split_role)
                if row.specification_hash:
                    collected.hashes.add(row.specification_hash)
    # Reverse discovery is *not* run here. ``reconstruct_report`` runs it once,
    # over every cited experiment including the ones these chains contribute,
    # so doing it again would be a second pass with the same result - and the
    # freeze boundary is easier to read, and to audit, when discovery happens
    # exactly once in exactly one place.
    return collected.as_evidence()


def provenance_gaps(
    session: Session,
    body: dict[str, Any],
    *,
    experiment_ids: tuple[str, ...],
    evaluation_ids: tuple[str, ...],
) -> tuple[str, ...]:
    """Re-resolve a payload's provenance against the database as it is now.

    A ``ProvenanceChain`` is a reading taken at a moment. P5F-04 was that the
    reading was trusted afterwards: a chain that resolved completely at build
    time was stored unchallenged even though the candle-to-collection-run link
    it rested on had since been dropped. So every chain the payload carries is
    resolved again here, from current rows, and every cited row must be
    covered by a chain that actually resolved - a complete chain for some
    other result proves nothing about this one.

    Returns the missing link names, empty when the provenance still holds.
    """
    from app.tracking.provenance import resolve_provenance

    chains = body.get("provenance") or []
    if not isinstance(chains, list) or not chains:
        return ()

    gaps: set[str] = set()
    covered_experiments: set[str] = set()
    covered_evaluations: set[str] = set()
    for chain in chains:
        if not isinstance(chain, dict):
            gaps.add("provenance_not_readable")
            continue
        subject = chain.get("subject") or {}
        if not isinstance(subject, dict):
            gaps.add("provenance_not_readable")
            continue
        experiment_id = subject.get("experiment_id")
        evaluation_id = subject.get("evaluation_id")
        if not experiment_id and not evaluation_id:
            gaps.add("provenance_subject_absent")
            continue
        resolved = resolve_provenance(
            session,
            experiment_id=str(experiment_id) if experiment_id else None,
            evaluation_id=str(evaluation_id) if evaluation_id else None,
        )
        if not resolved.complete:
            gaps.update(resolved.missing or ("unknown",))
            continue
        if resolved.subject.get("experiment_id"):
            covered_experiments.add(str(resolved.subject["experiment_id"]))
        if resolved.subject.get("evaluation_id"):
            covered_evaluations.add(str(resolved.subject["evaluation_id"]))

    if set(experiment_ids) - covered_experiments or set(evaluation_ids) - covered_evaluations:
        gaps.add("cited_evidence_not_covered")
    return tuple(sorted(gaps))


def _without_ledger_reading_candidate(body: dict[str, Any]) -> dict[str, Any]:
    """A candidate body without its consultation count, for the same reason."""
    trimmed = copy.deepcopy(body)
    trimmed.pop("test_consultations", None)
    return trimmed


def _without_ledger_reading(body: dict[str, Any]) -> dict[str, Any]:
    """A ranking body without its candidates' consultation counts.

    ``test_consultations`` is the one value in a candidate that is a *reading*
    rather than a derivation: it is how many times the held-out window had
    been consulted when the candidate was built, and the ledger legitimately
    advances between building a ranking and filing a decision from it. P5-01
    settled what happens then - the count stored is re-read inside the write
    transaction - so a transport object carrying the older reading is honest,
    not forged, and refusing it would contradict that rule.

    Every other field is compared, and the decision is written from the
    reconstruction, so nothing here is taken on trust; only this field is
    allowed to have moved.
    """
    trimmed = copy.deepcopy(body)
    for section in ("ranked", "unrankable"):
        for entry in trimmed.get(section) or []:
            if isinstance(entry, dict):
                entry.pop("test_consultations", None)
    return trimmed


@dataclass(frozen=True, slots=True)
class TrustedDecision:
    """The values a decision may be written from, all recomputed."""

    candidate: Any
    ranking: Any
    evidence: TrustedEvidence
    test_consultations: int


def _experiment_ids_of(candidate: Any) -> tuple[str, ...]:
    """Every experiment a candidate references, in either slot.

    P5A-01: role discovery on the decision path started from the evaluation
    ids a caller cited, so a held-out experiment placed in the development
    slot with its evaluation handle removed carried no role at all. The
    experiments are the handles that cannot be omitted - an aggregate that
    reports a run has to name it - so discovery starts from them and the
    evaluations come from the record.
    """
    found: set[str] = set()
    for aggregate in (candidate.validation, candidate.development):
        if aggregate is None:
            continue
        found.update(aggregate.included_experiment_ids)
        found.update(aggregate.excluded_experiment_ids)
    return tuple(sorted(found))


def reconstruct_decision(
    session: Session,
    *,
    ranking: Any,
    candidate: Any,
    settings: Settings | None = None,
) -> TrustedDecision:
    """Rebuild a decision's candidate and ranking from persisted rows.

    The decision path now discovers evidence exactly as the report path does,
    and selects the *rebuilt* ranked candidate rather than anything the caller
    handed in. In order:

    1. rebuild the ranking from trusted candidates, which recomputes every
       aggregate in it from the rows its own accounting cites and requires each
       rule to own the evidence it is ranked on (P5F-03, P5A-02);
    2. **discover** the evaluations the record attaches to every experiment the
       candidate or the ranking references, whether or not the caller cited
       them, and take the roles and specification hashes from those rows
       (P5A-01);
    3. enforce the held-out budget on that discovered evidence, re-reading the
       ledger now - before any row is written, whatever the budget is;
    4. find the ranked candidate the caller claims to be selecting and require
       the transport candidate to *be* it, field for field, rather than merely
       to share its specification hash (P5A-03);
    5. require the trusted ranked candidate's evidence to be validation-role;
    6. hand back the trusted candidate and ranking, which is what the row is
       written from.

    The budget comes before the role check, and the order is load-bearing.
    Held-out evidence offered as validation evidence is a *budget* breach
    first: P5-01 settled that this raises ``TestBudgetExceeded``, and putting
    the role check first shadowed it with a ``role_mismatch``, which is a
    different refusal class than the accepted contract promises.
    """
    from app.evaluation.selection import SelectionError, SelectionReason

    # 1. The ranking, recomputed from the record.
    rebuilt, ranking_evidence = rebuild_ranking(session, ranking.as_dict())
    if _without_ledger_reading(rebuilt.as_dict()) != _without_ledger_reading(
        ranking.as_dict()
    ):
        raise TrustedEvidenceError(
            TrustReason.METRICS_NOT_REPRODUCIBLE,
            "the ranking offered for the decision is not the ranking its cited "
            "rows produce",
        )

    # 2. Discovery, from the experiments rather than from the citations.
    collected = _Accumulator()
    collected.absorb(ranking_evidence)
    collected.absorb(verify_candidate(session, candidate))
    referenced: set[str] = set(_experiment_ids_of(candidate))
    for entry in rebuilt.ranked + rebuilt.unrankable:
        referenced.update(_experiment_ids_of(entry.candidate))
    collected.absorb(discover_related_evidence(session, tuple(sorted(referenced))))

    # 3. The budget, on what the record says the evidence is.
    enforce_held_out_budget(
        session,
        collected.as_evidence(),
        settings=settings,
        specification_hash=candidate.specification_hash,
        purpose="selection_decision",
    )

    # 4. The selected candidate is the rebuilt ranked one, and the transport
    #    object has to match it. Sharing a specification hash is not being the
    #    same candidate: a hash names a rule, not an evidence set (P5A-03).
    entries = [
        entry
        for entry in rebuilt.ranked + rebuilt.unrankable
        if entry.candidate.specification_hash == candidate.specification_hash
    ]
    if not entries:
        raise SelectionError(
            SelectionReason.NO_QUALIFYING_EVIDENCE,
            "the chosen candidate is not part of the ranking it cites",
        )
    if len(entries) > 1:
        raise TrustedEvidenceError(
            TrustReason.METRICS_NOT_REPRODUCIBLE,
            "the ranking lists one specification more than once, so the "
            "selected candidate is ambiguous",
        )
    trusted_candidate = entries[0].candidate
    if _without_ledger_reading_candidate(
        trusted_candidate.as_dict()
    ) != _without_ledger_reading_candidate(candidate.as_dict()):
        raise TrustedEvidenceError(
            TrustReason.METRICS_NOT_REPRODUCIBLE,
            "the candidate offered for the decision is not the ranked candidate "
            "it claims to be",
        )

    # 5. The ranked candidate must rest on genuine validation-role evidence.
    require_validation_evidence(session, trusted_candidate)

    return TrustedDecision(
        candidate=trusted_candidate,
        ranking=rebuilt,
        evidence=collected.as_evidence(),
        test_consultations=trusted_candidate.test_consultations,
    )


def _text(value: datetime | None) -> str:
    return "unbounded" if value is None else value.isoformat()


def _authoritative_windows(
    evidence: TrustedEvidence, series: tuple[str, str, str]
) -> set[tuple[datetime, datetime]]:
    """The windows the record has for one series, from the cited experiments."""
    windows: set[tuple[datetime, datetime]] = set()
    for row in evidence.experiments:
        if (row.exchange, row.symbol, row.timeframe) != series:
            continue
        if row.period_start is None or row.period_end is None:
            continue
        windows.add((row.period_start, row.period_end))
    return windows


def _windows_misdescribed(
    authoritative: set[tuple[datetime, datetime]],
    start: datetime | None,
    end: datetime | None,
) -> set[tuple[datetime, datetime]]:
    """Which cited experiments does a claimed window fail to describe exactly?

    The rule: **a suitability claim attached to a cited experiment must use
    that experiment's own persisted window - the exact bounds, not a narrower,
    wider or shifted one.**

    Narrower was the original defect (P5B-01): drop the run's bad first bar
    and the verdict flatters. Wider was allowed for one round on the argument
    that widening cannot flatter, and that argument was wrong in a way worth
    recording. It is true that widening cannot *hide* a defect - suitability
    fires on what is present in a window - but a wider window **misattributes**
    one: a REJECTED issue an hour outside the run becomes part of the verdict
    attached to metrics that were produced without it. A claim that is right
    about the series and wrong about the run is still wrong about the run.

    So the comparison is equality. A claim that overlaps no cited experiment
    is a different question about the same series and is left alone - that is
    the free-standing suitability query ``judge_suitability`` and the
    read-only API exist to serve, and it may use any window at all.
    """
    off: set[tuple[datetime, datetime]] = set()
    for begin, finish in authoritative:
        overlaps = (start is None or start < finish) and (end is None or end > begin)
        if overlaps and (start, end) != (begin, finish):
            off.add((begin, finish))
    return off


def _rejudge_suitability(
    session: Session, body: dict[str, Any], evidence: TrustedEvidence
) -> list[Any]:
    """Re-judge every suitability claim from Phase 2 evidence.

    A suitability verdict is a claim *about the record* - "Phase 2 says this
    window is usable" - so it is derived, never carried. P5A-04 was that a
    payload could state ``unusable`` for a window the record calls usable, and
    the report still hashed correctly over the false claim.

    The window and the series are read from the entry, because they say which
    question was asked; the answer comes from the database.
    """
    from app.evaluation.suitability import judge_suitability

    section = body.get("suitability") or []
    if not isinstance(section, list):
        raise TrustedEvidenceError(
            TrustReason.METRICS_NOT_REPRODUCIBLE, "the suitability section is not a list"
        )
    rebuilt = []
    for entry in section:
        if not isinstance(entry, dict):
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE, "a suitability entry is not a mapping"
            )
        series = entry.get("series")
        if not isinstance(series, dict):
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE,
                "a suitability entry names no series, so it cannot be re-judged",
            )
        scope = (
            str(series.get("exchange") or ""),
            str(series.get("symbol") or ""),
            str(series.get("timeframe") or ""),
        )
        start = entry.get("window_start")
        end = entry.get("window_end")
        window_start = (
            None if start is None else _parse_instant(start, what="a suitability window_start")
        )
        window_end = (
            None if end is None else _parse_instant(end, what="a suitability window_end")
        )

        # P5B-01: when the report cites an experiment on this series, the
        # window is not the caller's to choose. A judgement attached to that
        # experiment must be the judgement of *its* window; narrowing or
        # shifting the window to drop a bad first bar describes a different
        # question while still claiming to describe the cited run. A
        # free-standing suitability query - one whose series no cited
        # experiment covers - keeps its own window, which is what the
        # read-only API endpoint is for.
        misdescribed = _windows_misdescribed(
            _authoritative_windows(evidence, scope), window_start, window_end
        )
        if misdescribed:
            exact = ", ".join(
                f"[{_text(begin)}, {_text(finish)})"
                for begin, finish in sorted(misdescribed)
            )
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE,
                "a suitability judgement attached to a cited experiment must use "
                f"that experiment's own persisted window; the record has {exact}",
            )

        rebuilt.append(
            judge_suitability(
                session,
                exchange=scope[0],
                symbol=scope[1],
                timeframe=scope[2],
                window_start=window_start,
                window_end=window_end,
            )
        )
    return rebuilt


def _reresolve_provenance(session: Session, body: dict[str, Any]) -> list[Any]:
    """Resolve every provenance chain again, from current rows.

    The chains a payload carries are a reading taken at build time; the links,
    their details and the fingerprints inside them are all facts about rows
    this system can walk to now. P5A-04 was that the *detail* inside a
    resolved link - a dataset fingerprint, say - was never compared with what
    the walk produces.
    """
    from app.tracking.provenance import resolve_provenance

    section = body.get("provenance") or []
    if not isinstance(section, list):
        raise TrustedEvidenceError(
            TrustReason.METRICS_NOT_REPRODUCIBLE, "the provenance section is not a list"
        )
    rebuilt = []
    for chain in section:
        if not isinstance(chain, dict):
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE, "a provenance chain is not a mapping"
            )
        subject = chain.get("subject")
        if not isinstance(subject, dict):
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE, "a provenance chain names no subject"
            )
        experiment_id = subject.get("experiment_id")
        evaluation_id = subject.get("evaluation_id")
        if not experiment_id and not evaluation_id:
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE,
                "a provenance chain names neither an experiment nor an evaluation",
            )
        rebuilt.append(
            resolve_provenance(
                session,
                experiment_id=str(experiment_id) if experiment_id else None,
                evaluation_id=str(evaluation_id) if evaluation_id else None,
                metric=subject.get("metric") if isinstance(subject.get("metric"), str) else None,
            )
        )
    return rebuilt


#: The only values in a report payload this module does not derive, and why.
#: Each states what was *asked*, not what the record says, so there is nothing
#: in the database to compare it with. Everything else is rebuilt - including
#: ``versions.code_version``, which used to be listed here and is not caller
#: metadata at all but a provenance claim, now supplied by the system.
CALLER_OWNED_REPORT_FIELDS = {
    "filters": "the query the report answers; a question, not a claim about rows",
    "report_kind": "which kind of report was requested",
    "as_of": "the instant the report commits to, bounded below by the evidence",
}


#: The only values in a decision row this module does not derive, and why.
#: Each records a *judgement or an act*, which no query can reproduce: what
#: was decided, why, by whom, when it was approved, and which report it cites.
#: ``report_id`` is verified to exist before the write; the rest are inert
#: metadata. Every evidence-bearing field - the evidence dict, the comparison
#: count, the criterion, the as_of, the selection hash and the consultation
#: count - comes from :func:`reconstruct_decision`.
CALLER_OWNED_DECISION_FIELDS = {
    "decision": "which decision a human or the system reached",
    "reason_code": "the stable code for why",
    "reason_note": "free text accompanying the reason, never parsed",
    "decided_by": "system or human",
    "approver_id": "who approved it",
    "approved_at": "when it was approved",
    "report_id": "the report cited; verified to exist, not derivable",
    "uses_test_evidence": "an explicit declaration of spend, honoured as well as derived",
}


def rebuild_report_body(
    session: Session,
    body: dict[str, Any],
    *,
    aggregates: tuple[Aggregate, ...],
    ranking: Any | None,
    evidence: TrustedEvidence,
    union: TrustedCitations,
) -> dict[str, Any]:
    """Reassemble the canonical payload from trusted parts, and return it.

    Every evidence-bearing section is rebuilt: the aggregates and the ranking
    by their own reconstructions, the suitability verdicts by re-judging, the
    provenance by walking the chains again, and the comparability key, the
    config-hash, dataset-fingerprint and collection-run citations by
    :func:`build_payload` deriving them from those trusted parts - which is
    exactly how a genuine report is assembled, so agreement is the test.

    The four values in :data:`CALLER_OWNED_REPORT_FIELDS` are carried through
    from the payload because nothing in the record can produce them; each is
    validated elsewhere (``as_of`` against the evidence, ``report_kind``
    against the enum) or is inert (``filters``, ``code_version``).
    """
    from app.database.models import ReportKind
    from app.evaluation.report import build_payload

    versions = body.get("versions")
    code_version = None
    if isinstance(versions, dict) and isinstance(versions.get("code_version"), str):
        code_version = versions["code_version"]

    filters = body.get("filters")
    if not isinstance(filters, dict):
        raise TrustedEvidenceError(
            TrustReason.METRICS_NOT_REPRODUCIBLE, "the report states no filters"
        )

    rebuilt = build_payload(
        kind=ReportKind(str(body.get("report_kind"))),
        as_of=_parse_instant(body.get("as_of"), what="the report's as_of"),
        filters=filters,
        aggregates=list(aggregates),
        ranking=ranking,
        suitability=_rejudge_suitability(session, body, evidence),
        provenance=_reresolve_provenance(session, body),
        require_complete_provenance=bool(body.get("provenance")),
        code_version=code_version,
    )

    # P5C-01: the builder derives citations from the sections it was handed,
    # which is everything a caller can see - and it cannot see the rows a
    # provenance chain reaches. The reconstruction can, so the two id lists
    # are replaced here by the one canonical union, the same accumulator the
    # budget, the specification identity and ``latest_evidence_at`` are
    # computed from. One evidence set, one set of citations; there is no
    # second path where a guard sees rows the citations do not.
    #
    # The other three lists - config hashes, dataset fingerprints and
    # collection run ids - are already derived by ``build_payload`` from these
    # same trusted parts (the rebuilt aggregates, the rebuilt ranking, the
    # re-judged suitability and the re-resolved provenance), so they need no
    # second derivation.
    #
    # Sorted, de-duplicated and content-based: the accumulator keys by id, so
    # the same evidence in any input order - duplicated chains included -
    # produces the same lists and therefore the same report hash.
    trusted_body = rebuilt.body
    citations = trusted_body.get("citations")
    if isinstance(citations, dict):
        citations["experiment_ids"] = sorted(union.experiment_ids)
        citations["evaluation_ids"] = sorted(union.evaluation_ids)

        # P5D-02: a ranked candidate is evidence, and its experiment rows carry
        # the configuration and the dataset that produced the numbers. A
        # ranking-only report has no aggregates section for the builder to
        # walk, so those identities would simply be missing - the report would
        # rank a rule without naming the configuration it ran under. They come
        # from the trusted rows instead, which is where they were all along.
        citations["config_hashes"] = sorted(
            set(citations.get("config_hashes") or [])
            | {row.config_hash for row in evidence.experiments if row.config_hash}
        )
        citations["dataset_fingerprints"] = sorted(
            set(citations.get("dataset_fingerprints") or [])
            | {
                row.dataset_fingerprint
                for row in evidence.experiments
                if row.dataset_fingerprint
            }
        )
        # All five are sets: deduplicated, sorted, and typed as the record
        # holds them (run ids stay integers). The lineage the evidence's own
        # candles carry joins whatever the sections already cited, so a
        # ranking-only report names its collection runs too (P5E-01).
        citations["collection_run_ids"] = sorted(
            {int(value) for value in citations.get("collection_run_ids") or []}
            | {int(value) for value in union.collection_run_ids}
        )
    return trusted_body
