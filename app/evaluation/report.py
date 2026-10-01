"""Deterministic report payloads: the same rows must produce the same bytes.

The contract, and the whole reason this module is separate from the ones that
compute numbers:

> same persisted rows + same query + same explicit ``as_of``
> ⇒ byte-identical canonical payload ⇒ identical ``report_hash``

What that forbids is more interesting than what it requires. No wall clock
inside the hashed payload (``generated_at`` is stored beside it, never in
it). No float. No ``dict`` insertion order - keys are sorted. No locale. No
dependence on the caller's ambient decimal context, and no mutation of it:
Phase 3 spent three QA rounds (P3R-01..03, P3A-01) establishing that
``canonical_decimal_text`` and ``DETERMINISTIC_CONTEXT`` are what make a
number's *spelling* as reproducible as its value, and a report is just a
larger number.

A report is immutable once written. A changed input produces a new report; a
regenerated identical report has the same hash and a new ``generated_at``,
so the audit shows both what a figure was and when it was produced. There is
no retention or pruning in Phase 5 - deciding when evidence may be deleted
is a policy question this phase does not answer.
"""

from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import uuid
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any

from sqlalchemy.orm import Session

from app.backtest.config import canonical_utc_text
from app.config import Settings
from app.database.models import AnalysisReport, ReportKind
from app.evaluation.aggregate import AGGREGATOR_VERSION, Aggregate, AggregationError, aggregate_runs
from app.evaluation.selection import (
    DISCLAIMER,
    HELD_OUT_ROLE,
    Ranking,
    SelectionError,
    SelectionReason,
    authorise_test_consultation,
)
from app.evaluation.suitability import SuitabilityJudgement, judge_suitability
from app.evaluation.trusted import (
    TrustedEvidenceError,
    TrustReason,
    enforce_held_out_budget,
    provenance_gaps,
    reconstruct_report,
    typed_equal,
)
from app.observability import get_logger
from app.tracking import repository as tracking_repository
from app.tracking.provenance import ProvenanceChain

logger = get_logger(__name__)

#: Payload schema version. A reader that understands "1.0" can rely on the
#: key set; a change that moves a key changes this.
REPORT_SCHEMA_VERSION = "1.0"


class ReportError(ValueError):
    """A report was refused. Nothing was written."""

    def __init__(self, reason: str, detail: str) -> None:
        self.reason = reason
        super().__init__(f"{reason}: {detail}")


class IncompleteProvenanceError(ReportError):
    """Provenance was required and could not be completed.

    Refused rather than presented: a number whose origin this system cannot
    establish is not evidence, and publishing it with a footnote would make
    the footnote the only thing standing between a reader and a false claim.
    """

    def __init__(self, missing: tuple[str, ...]) -> None:
        self.missing = missing
        super().__init__(
            "incomplete_provenance",
            f"unresolved link(s): {', '.join(missing) if missing else 'unknown'}",
        )


@lru_cache(maxsize=1)
def _checked_out_revision() -> str | None:
    """The git revision of this working tree, or ``None`` - never a guess.

    Cached because a checkout does not move under a running process, and
    deliberately separate from the Phase 3 helper's memo so that an
    environment stamp appearing or disappearing cannot poison it.
    """
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - environment dependent
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()[:64] or None


def trusted_code_version() -> str | None:
    """The build that is producing this report, as the system knows it.

    ``code_version`` is a **provenance claim**: it says which code turned
    these rows into these numbers, and a reader uses it to decide whether two
    reports are comparable and which build to go and read. A caller-supplied
    provenance claim is not provenance, so this is derived exactly where the
    Phase 3 experiment record derives it - ``ATLAS_CODE_VERSION`` if a build
    stamped one, else the git revision of the working tree, else ``None``.

    ``None`` is the honest answer when neither is available. A made-up
    version would make two different builds look identical, which is worse
    than an admitted gap - the same reasoning Phase 3 recorded.
    """
    import os

    # The environment is read on every call, and the fallback never goes
    # through ``app.backtest.repository.code_version``. That helper memoises,
    # which is right for an experiment recorded once per process and wrong
    # here twice over: a build that stamps ATLAS_CODE_VERSION after import
    # would be ignored, and - the subtler one - a stamp that is *removed*
    # would leave the memo holding it, so the fallback would return a build
    # that is no longer claimed rather than the revision actually checked out.
    stamped = os.getenv("ATLAS_CODE_VERSION")
    if stamped:
        return stamped[:64]
    return _checked_out_revision()


def utc_text(value: datetime) -> str:
    """One spelling per instant: RFC 3339 in UTC, always ``+00:00``.

    P5-09 was that ``isoformat()`` preserves whatever offset it is handed, so
    the same instant written ``+03:00`` produced different bytes and
    therefore a different identity. An instant is an instant; the offset is
    presentation, and presentation must not enter a hash.
    """
    return canonical_utc_text(value)


def canonical_json(payload: dict[str, Any]) -> str:
    """The exact bytes a report hashes over.

    ``sort_keys`` removes insertion order from identity; the tight separators
    remove whitespace; ``ensure_ascii=False`` keeps one encoding of a
    non-ASCII symbol rather than two. Decimals never reach this function as
    ``Decimal`` - every producer has already spelled them with
    ``canonical_decimal_text`` - and a stray float would be a bug, so it is
    rejected rather than serialised.
    """
    def reject_float(value: Any) -> Any:
        raise ReportError(
            "metric_not_exact",
            f"{type(value).__name__} cannot appear in a report payload",
        )

    # ``default`` is only consulted for types json does *not* know, and it
    # knows ``float`` - so a float slips past it silently. The structure is
    # therefore walked explicitly here, at the last gate before bytes, which
    # is what P5-09 needed: validation at build time proves nothing about a
    # dictionary that was edited afterwards.
    if _contains_float(payload):
        raise ReportError("metric_not_exact", "a float reached the report payload")

    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
        default=reject_float,
    )


def report_hash(payload: dict[str, Any]) -> str:
    """SHA-256 over the canonical JSON of the payload."""
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _canonical_text(value: Any) -> str:
    """Stable text for ordering a section by its content."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _deduplicate_by_content(entries: list[Any]) -> list[Any]:
    """Sort by content and drop exact repeats.

    A chain passed twice says nothing a chain passed once does not, and it
    must not change the report's bytes.
    """
    seen: dict[str, Any] = {}
    for entry in entries:
        seen.setdefault(_canonical_text(entry.as_dict()), entry)
    return [seen[key] for key in sorted(seen)]


def _latest_evidence(
    *, aggregates: list[Aggregate], ranking: Ranking | None = None
) -> datetime | None:
    """The last instant any evidence in any section of the report covers."""
    latest: datetime | None = None

    def walk(aggregate: Aggregate) -> None:
        nonlocal latest
        for window in aggregate.windows:
            if window.period_end is not None and (
                latest is None or window.period_end > latest
            ):
                latest = window.period_end

    for aggregate in aggregates:
        walk(aggregate)
    if ranking is not None:
        for entry in ranking.ranked + ranking.unrankable:
            for aggregate in (entry.candidate.validation, entry.candidate.development):
                if aggregate is not None:
                    walk(aggregate)
    return latest


def _contains_float(value: Any) -> bool:
    if isinstance(value, float):
        return True
    if isinstance(value, dict):
        return any(_contains_float(item) for item in value.values())
    if isinstance(value, list | tuple):
        return any(_contains_float(item) for item in value)
    return False


@dataclass(frozen=True, slots=True)
class ReportPayload:
    """A payload and the hash that identifies it.

    ``frozen=True`` protects the *reference*, not the dictionary behind it: a
    caller can still mutate ``body`` in place, and P5-09 was exactly that - a
    float written into the body after validation was stored unchecked. So
    ``digest`` recomputes from the body as it stands, and
    :func:`persist_report` revalidates the body it is about to write rather
    than trusting that it is the body that was built.
    """

    kind: ReportKind
    as_of: datetime
    body: dict[str, Any]

    @property
    def digest(self) -> str:
        return report_hash(self.body)

    def as_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self.body)


def build_payload(
    *,
    kind: ReportKind,
    as_of: datetime,
    filters: dict[str, Any],
    aggregates: list[Aggregate] | None = None,
    ranking: Ranking | None = None,
    suitability: list[SuitabilityJudgement] | None = None,
    provenance: list[ProvenanceChain] | None = None,
    require_complete_provenance: bool = False,
    code_version: str | None = None,
) -> ReportPayload:
    """Assemble a canonical payload, or refuse.

    ``as_of`` is the instant the report commits to and is supplied by the
    caller; it must not precede the evidence it cites, because a report
    "as of" a time before its own windows would be claiming knowledge it
    could not have had. That is the data-revision leak, in miniature.
    """
    aggregates = aggregates or []
    suitability = suitability or []
    provenance = provenance or []

    # Evidence sections are ordered by their own content, not by the order a
    # caller happened to pass them in, and identical provenance chains
    # collapse. A report's identity is what it rests on; two callers holding
    # the same evidence must produce the same bytes and the same hash, and a
    # list built by appending would make the hash depend on iteration order -
    # the same identity leak Phase 3 removed from decimal spellings.
    #
    # ``ranking.ranked`` is deliberately untouched: that order *is* the
    # ranking, and it is already derived by the tie-break chain.
    def _by_content(entries: list[Any]) -> list[Any]:
        return sorted(entries, key=lambda entry: _canonical_text(entry.as_dict()))

    aggregates = _by_content(aggregates)
    suitability = _by_content(suitability)
    provenance = _deduplicate_by_content(provenance)

    # Every section that carries evidence, not just the aggregates argument.
    # P5-10 was a ranking-only report: its evidence arrived through the
    # candidates, the gate looked at an empty aggregates list, and the report
    # was free to claim an as_of a day before the windows it ranked.
    latest = _latest_evidence(aggregates=aggregates, ranking=ranking)
    if latest is not None and as_of < latest:
        raise ReportError(
            SelectionReason.AS_OF_PRECEDES_EVIDENCE.value,
            f"as_of {utc_text(as_of)} precedes evidence ending {utc_text(latest)}",
        )

    if require_complete_provenance:
        if not provenance:
            raise IncompleteProvenanceError(("provenance_not_requested",))
        incomplete = [chain for chain in provenance if not chain.complete]
        if incomplete:
            missing: tuple[str, ...] = tuple(
                sorted({name for chain in incomplete for name in chain.missing})
            )
            raise IncompleteProvenanceError(missing)
        # A complete chain for *some other* result proves nothing about this
        # one (P5-06). Every experiment and evaluation the report includes
        # must be covered by a chain that actually resolved.
        covered_experiments: set[str] = set()
        covered_evaluations: set[str] = set()
        for chain in provenance:
            if chain.subject.get("experiment_id"):
                covered_experiments.add(str(chain.subject["experiment_id"]))
            if chain.subject.get("evaluation_id"):
                covered_evaluations.add(str(chain.subject["evaluation_id"]))
        # Every section that carries evidence, not just the aggregates
        # argument. A ranking-only report's evidence arrives through its
        # candidates, so a chain covering some other result satisfied a gate
        # that was looking at an empty list (P5F-04).
        cited_experiments = {
            value
            for aggregate in aggregates
            for value in aggregate.included_experiment_ids
        }
        cited_evaluations = {
            value
            for aggregate in aggregates
            for value in aggregate.included_evaluation_ids
        }
        if ranking is not None:
            cited_experiments.update(ranking.cited_experiment_ids)
            cited_evaluations.update(ranking.cited_evaluation_ids)
        # Either kind of uncovered citation is a gap. ``and`` here meant a
        # report escaped the check whenever one of the two sets happened to be
        # fully covered, which for a ranking-only report was always.
        if (cited_experiments - covered_experiments) or (
            cited_evaluations - covered_evaluations
        ):
            raise IncompleteProvenanceError(("cited_evidence_not_covered",))

    cited_experiments: set[str] = set()
    cited_evaluations: set[str] = set()
    cited_config_hashes: set[str] = set()
    cited_fingerprints: set[str] = set()
    cited_runs: set[int] = set()

    for aggregate in aggregates:
        cited_experiments.update(aggregate.included_experiment_ids)
        cited_experiments.update(aggregate.excluded_experiment_ids)
        cited_evaluations.update(aggregate.included_evaluation_ids)
        cited_evaluations.update(aggregate.excluded_evaluation_ids)
        cited_config_hashes.add(aggregate.comparability_key.config_hash)
        if aggregate.comparability_key.dataset_lineage:
            cited_fingerprints.add(aggregate.comparability_key.dataset_lineage)
    if ranking is not None:
        cited_experiments.update(ranking.cited_experiment_ids)
        cited_evaluations.update(ranking.cited_evaluation_ids)
    for judgement in suitability:
        cited_runs.update(judgement.cited_collection_run_ids)
    for chain in provenance:
        for link in chain.links:
            detail = link.detail or {}
            for run_id in detail.get("run_ids", []) or []:
                cited_runs.add(int(run_id))
            fingerprint = detail.get("dataset_fingerprint")
            if fingerprint:
                cited_fingerprints.add(str(fingerprint))
            config = detail.get("config_hash")
            if config:
                cited_config_hashes.add(str(config))

    body: dict[str, Any] = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "report_kind": kind.value,
        "as_of": utc_text(as_of),
        "filters": filters,
        "comparability_key": (
            aggregates[0].comparability_key.as_dict() if aggregates else None
        ),
        "aggregates": [aggregate.as_dict() for aggregate in aggregates],
        "ranking": None if ranking is None else ranking.as_dict(),
        "suitability": [judgement.as_dict() for judgement in suitability],
        "provenance": [chain.as_dict() for chain in provenance],
        "citations": {
            "experiment_ids": sorted(cited_experiments),
            "evaluation_ids": sorted(cited_evaluations),
            "config_hashes": sorted(cited_config_hashes),
            "dataset_fingerprints": sorted(cited_fingerprints),
            "collection_run_ids": sorted(cited_runs),
        },
        "versions": {
            "aggregator_version": AGGREGATOR_VERSION,
            "schema_version": REPORT_SCHEMA_VERSION,
            # Not the argument: the build the system is actually running. The
            # parameter is kept for call compatibility and is deliberately
            # ignored, because a caller-supplied provenance claim is not
            # provenance.
            "code_version": trusted_code_version(),
        },
        "disclaimer": DISCLAIMER,
    }

    if _contains_float(body):
        raise ReportError("metric_not_exact", "a float reached the report payload")
    # Canonicalising here rather than at write time means a payload that
    # cannot be serialised deterministically never becomes a row.
    canonical_json(body)
    return ReportPayload(kind=kind, as_of=as_of, body=body)


def persist_report(
    session: Session,
    payload: ReportPayload,
    *,
    filters: dict[str, Any] | None = None,
    cited_experiment_ids: list[str] | None = None,
    cited_evaluation_ids: list[str] | None = None,
    code_version: str | None = None,
    report_id: str | None = None,
    uses_test_evidence: bool = False,
    specification_hash: str | None = None,
    settings: Settings | None = None,
) -> AnalysisReport:
    """Append one report row, rebuilt from the record rather than trusted.

    This is the authoritative write boundary for reports. In order:

    1. **revalidate the body** (P5-09) - the dictionary may have been mutated
       since it was built, so the float check and the canonical encoding run
       again here, on the bytes about to be stored, and the hash is recomputed
       from them rather than taken on trust;
    2. **rebuild the whole report** from persisted rows (:func:`trusted.reconstruct_report`) -
       every aggregate is recomputed from the rows its own accounting cites,
       the ranking section is recomputed from trusted candidates so its
       criterion value, order, ``candidates_compared`` and ``selection_hash``
       are derived rather than read, and the evidence's roles are widened by
       the evaluations the record attaches to the cited experiments, whether
       or not they were cited (P5F-01, P5F-02);
    3. **rebuild the citations** from the evidence the sections actually used
       and refuse any disagreement, so the payload cannot cite one set of rows
       while resting on another (P5F-02);
    4. **revalidate ``as_of``** against the latest instant those rows cover,
       because the bound checked when the payload was built says nothing about
       the dictionary being written now (P5F-07);
    5. **re-resolve provenance** against the database as it is, and require
       every cited row to be covered by a chain that still resolves - a
       reading taken at build time is not a fact at write time (P5F-04);
    6. **enforce the held-out budget** on the derived roles, re-reading the
       ledger inside this transaction (P5-01);
    7. **require the citation columns to agree** with the canonical payload, so
       the indexed columns and the hashed content cannot tell two stories.

    What is stored is the caller's body only because every section of it was
    required to *equal* the reconstruction. Where they disagree the write is
    refused rather than silently corrected: a report is a claim, and quietly
    rewriting a claim would hide that it was ever made.

    ``uses_test_evidence`` survives as an explicit declaration - an explicit
    spend is still a spend - but it is no longer how the check is triggered.
    """
    # 1. The body as it stands now, not as it was when it was built.
    body = copy.deepcopy(payload.body)
    canonical_json(body)  # raises on a float, anywhere in the structure

    # The payload's own citation block, kept only to check membership against
    # the trusted union below. It never becomes the persisted authority.
    citations = body.get("citations", {})

    # 2. Rebuild the whole report from persisted rows: every aggregate, the
    #    ranking section, the suitability verdicts, the provenance, the
    #    citations and the evidence's roles. Verifying one section and trusting
    #    the next is what P5F-01, P5F-02 and P5A-04 were.
    trusted = reconstruct_report(session, body)
    trusted_roles = set(trusted.evidence.roles)

    # 3. The budget follows the evidence - all of it, including the rows the
    #    provenance chains rest on (P5B-02). This is checked before the
    #    payload comparisons below because a budget breach is a budget breach
    #    whatever else is also wrong with the payload, and the accepted
    #    contract promises TestBudgetExceeded for it.
    # The guard reads the frozen union itself, not a copy of two of its
    # fields. The budget decision is the same either way - it turns on the
    # roles and the specification hashes - but "the body, the columns, the
    # guards and the hash all read one snapshot" has to be true of the object
    # as well as of its contents, or the claim is only approximately true and
    # the next change to it has nowhere to fail loudly.
    enforce_held_out_budget(
        session,
        trusted.evidence,
        settings=settings,
        specification_hash=specification_hash,
        purpose="report_generation",
    )
    if uses_test_evidence and HELD_OUT_ROLE not in trusted_roles:
        if not specification_hash:
            raise ReportError(
                "test_budget_unverifiable",
                "a test-dependent report must name the specification whose "
                "held-out budget it is spending",
            )
        authorise_test_consultation(
            session,
            specification_hash,
            settings=settings,
            purpose="report_generation",
        )

    # 4. The as_of bound, from the rows themselves - again including the
    #    provenance sources, whose periods bound the report exactly as an
    #    aggregate's windows do (P5F-07, P5B-02).
    if trusted.latest_evidence_at is not None and payload.as_of < trusted.latest_evidence_at:
        raise ReportError(
            SelectionReason.AS_OF_PRECEDES_EVIDENCE.value,
            f"as_of {utc_text(payload.as_of)} precedes evidence ending "
            f"{utc_text(trusted.latest_evidence_at)}",
        )
    stated_as_of = body.get("as_of")
    if stated_as_of != utc_text(payload.as_of):
        raise ReportError(
            "as_of_disagrees",
            "the payload's as_of is not the instant the report is filed under",
        )

    # 5. Every source claim in the payload must be the claim the record makes,
    #    compared as *typed JSON* rather than with Python equality. ``True ==
    #    1`` in Python, so a caller could flip a reconstructed counter to a
    #    boolean and a dict comparison would call the payload unchanged while
    #    the stored bytes said ``true`` where the record says ``1`` (P5B-03).
    if trusted.body is not None and not typed_equal(trusted.body, body):
        raise TrustedEvidenceError(
            TrustReason.METRICS_NOT_REPRODUCIBLE,
            "the report offered for persistence is not the report its cited "
            "rows produce",
        )

    # 6. Provenance, resolved again from the database as it is now. A chain
    #    that was complete when it was read may not be complete now (P5F-04).
    scope_experiments, scope_evaluations = trusted.provenance_scope
    gaps = provenance_gaps(
        session,
        body,
        experiment_ids=scope_experiments,
        evaluation_ids=scope_evaluations,
    )
    if gaps:
        raise IncompleteProvenanceError(gaps)

    # 7. A report may not cite anything its verified evidence does not
    #    contain. It may cite *less*: a builder derives citations from the
    #    sections it was handed and cannot see the rows a provenance chain
    #    reaches, so a correctly built payload is legitimately a subset of the
    #    union (P5C-01). The union is what gets written, below, so citing less
    #    is not a way to hide anything - the stored report names every row.
    #    All five lists are checked the same way, by membership rather than by
    #    sequence: they are sets, and a caller's ordering of a set carries no
    #    meaning (P5D-03).
    for name in (
        "experiment_ids",
        "evaluation_ids",
        "config_hashes",
        "dataset_fingerprints",
        "collection_run_ids",
    ):
        claimed = set(citations.get(name) or [])
        union = set(trusted.citations.get(name) or [])
        unsupported = claimed - union
        if unsupported:
            shown = ", ".join(sorted(str(value)[:12] for value in unsupported))
            raise TrustedEvidenceError(
                TrustReason.CITATIONS_DISAGREE,
                f"the payload cites {name} its verified evidence does not rest "
                f"on: {shown}",
            )

    # 8. What gets written is the reconstruction, not the argument. The two are
    #    already required to be equal as typed JSON; persisting the rebuilt
    #    body rather than the caller's removes the whole class of defect where
    #    a value that compares equal is not the value the record produced
    #    (P5B-03, and the architecture the review asked for).
    if trusted.body is not None:
        body = trusted.body
    digest = report_hash(body)

    # 9. The indexed columns must say what the hashed payload says.
    union_experiments = tuple(trusted.citations.get("experiment_ids") or ())
    union_evaluations = tuple(trusted.citations.get("evaluation_ids") or ())
    for name, override, actual in (
        ("cited_experiment_ids", cited_experiment_ids, union_experiments),
        ("cited_evaluation_ids", cited_evaluation_ids, union_evaluations),
    ):
        if override is not None and sorted(override) != sorted(actual):
            raise TrustedEvidenceError(
                TrustReason.CITATIONS_DISAGREE,
                f"{name} does not match the trusted citation union",
            )
    row = AnalysisReport(
        report_id=report_id or str(uuid.uuid4()),
        report_kind=ReportKind(payload.kind),
        schema_version=REPORT_SCHEMA_VERSION,
        as_of=payload.as_of,
        filters=filters if filters is not None else body.get("filters", {}),
        comparability_key=body.get("comparability_key"),
        payload=body,
        report_hash=digest,
        aggregator_version=AGGREGATOR_VERSION,
        # Derived, never the caller's: the column and the hashed payload
        # must make the same provenance claim, and it must be the true one.
        code_version=trusted_code_version(),
        # Always the payload's own citations: the columns index the
        # content, they are never a second opinion about it.
        # One union, one set of citations: the columns index the trusted
        # reconstruction's citations, which are the same rows the budget and
        # the as_of bound were computed over (P5C-01).
        cited_experiment_ids=list(union_experiments),
        cited_evaluation_ids=list(union_evaluations),
        simulated=True,
    )
    session.add(row)
    session.flush()
    logger.info(
        "analysis_report_recorded",
        component="evaluation",
        event_type="analysis_report_recorded",
        report_kind=row.report_kind,
        report_hash=row.report_hash,
    )
    return row


def verify_report(row: AnalysisReport) -> bool:
    """Does a stored row still hash to its stored payload?

    The cheap integrity check a reviewer can run over the whole table: if a
    payload were ever edited in place - which the append-only guard and the
    PostgreSQL trigger both forbid - this would notice.
    """
    return report_hash(dict(row.payload)) == row.report_hash


def report_by_id(session: Session, report_id: str) -> AnalysisReport | None:
    from sqlalchemy import select

    if not report_id:
        return None
    return session.execute(
        select(AnalysisReport).where(AnalysisReport.report_id == report_id)
    ).scalar_one_or_none()


# --- the public report-construction façade (docs/phase-6.md S6.1) ------------

#: What a :class:`ReportBuild` can be.
REPORT_CREATED = "created"
REPORT_REUSED = "reused"
REPORT_REFUSED = "refused"

#: Refusal categories, chosen here by exception type so a caller never needs
#: to import the Phase 5 modules that raise them.
REFUSAL_NO_EVIDENCE = "no_evidence"
REFUSAL_BUDGET = "budget"
REFUSAL_EVIDENCE = "evidence"
REFUSAL_OTHER = "other"


@dataclass(frozen=True, slots=True)
class ReportBuild:
    """The outcome of :func:`build_evaluation_report`. Codes only, never text."""

    status: str
    report_id: str | None = None
    report_hash: str | None = None
    reason: str | None = None
    category: str | None = None

    @classmethod
    def refused(cls, reason: object, category: str) -> ReportBuild:
        code = getattr(reason, "value", reason)
        return cls(status=REPORT_REFUSED, reason=str(code)[:64], category=category)


def _refusal(error: Exception) -> ReportBuild:
    """Map a Phase 5 refusal onto a safe code and category. Message text is dropped."""
    reason = getattr(error, "reason", None) or type(error).__name__
    if isinstance(error, SelectionError) and (
        getattr(reason, "value", reason) == SelectionReason.TEST_BUDGET_EXCEEDED.value
    ):
        return ReportBuild.refused(reason, REFUSAL_BUDGET)
    if isinstance(error, AggregationError):
        return ReportBuild.refused(reason, REFUSAL_NO_EVIDENCE)
    if isinstance(error, TrustedEvidenceError | IncompleteProvenanceError):
        return ReportBuild.refused(reason, REFUSAL_EVIDENCE)
    as_of_refusal = SelectionReason.AS_OF_PRECEDES_EVIDENCE.value
    if isinstance(error, ReportError) and error.reason == as_of_refusal:
        return ReportBuild.refused(reason, REFUSAL_EVIDENCE)
    return ReportBuild.refused(reason, REFUSAL_OTHER)


def build_evaluation_report(
    session: Session,
    *,
    specification_hash: str,
    split_role: str,
    as_of: datetime,
    exchange: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    report_id: str | None = None,
    reuse_identical: bool = False,
    settings: Settings | None = None,
) -> ReportBuild:
    """Build and persist one walk-forward summary report from persisted rows.

    Thin orchestration over accepted Phase 5 functions, in the order the
    ``/research`` route and the evaluation smoke script already use them:
    ``tracking.evaluations`` -> ``judge_suitability`` -> ``aggregate_runs`` ->
    :func:`build_payload` -> :func:`persist_report`. Nothing here computes a
    number. The caller supplies only the query and ``as_of`` - never a
    metric, an aggregate, a citation or evidence - and :func:`persist_report`
    still rebuilds, verifies and budget-checks the report it writes.

    Refusals are returned, not raised, as a :class:`ReportBuild` with a
    code-chosen reason and a category, and nothing is written for them. With
    ``reuse_identical`` a report whose verified hash equals an existing row's
    is that row - Phase 5's own identity rule - and the new row is rolled back
    inside a savepoint. Without it, Phase 5's default stands: an identical
    report regenerated later is appended and audited.

    The caller owns the transaction: nothing here commits.
    """
    evaluations = tracking_repository.evaluations(
        session,
        tracking_repository.EvaluationFilter(
            specification_hash=specification_hash, split_role=split_role
        ),
    )
    # Exactly the accepted /research selection: an evaluation whose experiment
    # is missing is passed through as an accounted exclusion, and a window
    # Phase 2 records as unusable is marked, never silently dropped.
    pairs: list[tuple[Any, Any]] = []
    unusable: set[str] = set()
    for evaluation in evaluations:
        experiment = (
            tracking_repository.experiment_by_id(session, evaluation.experiment_id)
            if evaluation.experiment_id
            else None
        )
        if experiment is not None:
            if exchange is not None and experiment.exchange != exchange:
                continue
            if symbol is not None and experiment.symbol != symbol:
                continue
            if timeframe is not None and experiment.timeframe != timeframe:
                continue
            if experiment.period_start is not None and experiment.period_end is not None:
                judgement = judge_suitability(
                    session,
                    exchange=experiment.exchange,
                    symbol=experiment.symbol,
                    timeframe=experiment.timeframe,
                    window_start=experiment.period_start,
                    window_end=experiment.period_end,
                )
                if judgement.blocks_analysis:
                    unusable.add(experiment.experiment_id)
        pairs.append((experiment, evaluation))
    if not pairs:
        return ReportBuild.refused("no_evaluations", REFUSAL_NO_EVIDENCE)

    filters: dict[str, Any] = {"specification_hash": specification_hash, "split_role": split_role}
    for name, value in (("exchange", exchange), ("symbol", symbol), ("timeframe", timeframe)):
        if value is not None:
            filters[name] = value
    try:
        aggregate = aggregate_runs(pairs, unusable_experiment_ids=frozenset(unusable))
        payload = build_payload(
            kind=ReportKind.WALK_FORWARD_SUMMARY,
            as_of=as_of,
            filters=filters,
            aggregates=[aggregate],
        )
    except (AggregationError, ReportError) as error:
        return _refusal(error)

    savepoint = session.begin_nested()
    try:
        row = persist_report(
            session,
            payload,
            report_id=report_id,
            specification_hash=specification_hash,
            settings=settings,
        )
    except (ReportError, SelectionError, TrustedEvidenceError) as error:
        savepoint.rollback()
        return _refusal(error)
    except BaseException:
        # Not a refusal: nothing is classified, and nothing half-written stays.
        savepoint.rollback()
        raise
    if reuse_identical:
        from sqlalchemy import select

        existing = session.execute(
            select(AnalysisReport)
            .where(
                AnalysisReport.report_hash == row.report_hash,
                AnalysisReport.report_kind == row.report_kind,
                AnalysisReport.id != row.id,
            )
            .order_by(AnalysisReport.id)
        ).scalars().first()
        if existing is not None and verify_report(existing):
            reused = ReportBuild(
                status=REPORT_REUSED, report_id=existing.report_id,
                report_hash=existing.report_hash,
            )
            savepoint.rollback()
            return reused
    savepoint.commit()
    return ReportBuild(status=REPORT_CREATED, report_id=row.report_id, report_hash=row.report_hash)


__all__ = [
    "REFUSAL_BUDGET",
    "REFUSAL_EVIDENCE",
    "REFUSAL_NO_EVIDENCE",
    "REFUSAL_OTHER",
    "REPORT_CREATED",
    "REPORT_REFUSED",
    "REPORT_REUSED",
    "REPORT_SCHEMA_VERSION",
    "IncompleteProvenanceError",
    "ReportBuild",
    "ReportError",
    "ReportPayload",
    "SelectionError",
    "build_evaluation_report",
    "build_payload",
    "canonical_json",
    "persist_report",
    "report_by_id",
    "report_hash",
    "verify_report",
]
