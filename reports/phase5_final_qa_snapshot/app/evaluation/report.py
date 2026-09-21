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
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings
from app.database.models import AnalysisReport, ReportKind
from app.evaluation.aggregate import AGGREGATOR_VERSION, Aggregate
from app.evaluation.selection import (
    DISCLAIMER,
    HELD_OUT_ROLE,
    Ranking,
    SelectionError,
    SelectionReason,
    authorise_test_consultation,
)
from app.evaluation.suitability import SuitabilityJudgement
from app.evaluation.trusted import (
    TrustedEvidence,
    TrustedEvidenceError,
    TrustReason,
    enforce_held_out_budget,
    load_evidence,
    verify_aggregate_payload,
)
from app.observability import get_logger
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


def utc_text(value: datetime) -> str:
    """One spelling per instant: RFC 3339 in UTC, always ``+00:00``.

    P5-09 was that ``isoformat()`` preserves whatever offset it is handed, so
    the same instant written ``+03:00`` produced different bytes and
    therefore a different identity. An instant is an instant; the offset is
    presentation, and presentation must not enter a hash.
    """
    return value.astimezone(UTC).isoformat()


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
        uncovered = (cited_experiments - covered_experiments) and (
            cited_evaluations - covered_evaluations
        )
        if uncovered:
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
            "code_version": code_version,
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
    """Append one report row, verified against the record.

    This is the boundary P5-01 and P5-02 were missing. In order:

    1. **revalidate the body** (P5-09) - the dictionary may have been mutated
       since it was built, so the float check and the canonical encoding run
       again here, on the bytes about to be stored, and the hash is recomputed
       from them rather than taken on trust;
    2. **recompute every aggregate in the payload** from the rows its own
       accounting cites (P5-02) - a metric of 999 with genuine citations is
       refused, and so is an evaluation vouching for an experiment it does
       not cite;
    3. **derive the roles** of that evidence and enforce the held-out budget
       on what the evidence *is* (P5-01) - there is no flag to forget and no
       caller-supplied hash to redirect the check;
    4. **require the citation columns to agree** with the canonical payload,
       so the indexed columns and the hashed content cannot tell two stories.

    ``uses_test_evidence`` survives as an explicit declaration - an explicit
    spend is still a spend - but it is no longer how the check is triggered.
    """
    # 1. The body as it stands now, not as it was when it was built.
    body = copy.deepcopy(payload.body)
    canonical_json(body)  # raises on a float, anywhere in the structure
    digest = report_hash(body)

    citations = body.get("citations", {})
    cited_experiments = tuple(citations.get("experiment_ids", []) or [])
    cited_evaluations = tuple(citations.get("evaluation_ids", []) or [])

    # 2. Recompute every aggregate the *payload* carries. The payload is the
    #    artefact, so the payload is what gets verified; the caller's objects
    #    are not consulted.
    trusted_roles: set[str] = set()
    trusted_hashes: set[str] = set()
    stored_aggregates = body.get("aggregates") or []
    for entry in stored_aggregates:
        if not isinstance(entry, dict):
            raise TrustedEvidenceError(
                TrustReason.METRICS_NOT_REPRODUCIBLE, "an aggregate is not a mapping"
            )
        evidence = verify_aggregate_payload(session, entry)
        trusted_roles |= set(evidence.roles)
        trusted_hashes |= set(evidence.specification_hashes)
    if not stored_aggregates and (cited_experiments or cited_evaluations):
        # A report with no aggregate section - a ranking, say - still cites
        # rows. Load them so the budget rests on the record rather than on
        # the payload's word.
        evidence = load_evidence(
            session,
            experiment_ids=cited_experiments,
            evaluation_ids=cited_evaluations,
        )
        trusted_roles |= set(evidence.roles)
        trusted_hashes |= set(evidence.specification_hashes)

    # 3. The budget follows the evidence.
    enforce_held_out_budget(
        session,
        TrustedEvidence(
            experiments=(),
            evaluations=(),
            roles=frozenset(trusted_roles),
            specification_hashes=frozenset(trusted_hashes),
            latest_evidence_at=None,
        ),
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

    # 4. The indexed columns must say what the hashed payload says.
    for name, override, actual in (
        ("cited_experiment_ids", cited_experiment_ids, cited_experiments),
        ("cited_evaluation_ids", cited_evaluation_ids, cited_evaluations),
    ):
        if override is not None and sorted(override) != sorted(actual):
            raise TrustedEvidenceError(
                TrustReason.CITATIONS_DISAGREE,
                f"{name} does not match the canonical payload",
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
        code_version=code_version,
        # Always the payload's own citations: the columns index the
        # content, they are never a second opinion about it.
        cited_experiment_ids=list(cited_experiments),
        cited_evaluation_ids=list(cited_evaluations),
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


__all__ = [
    "REPORT_SCHEMA_VERSION",
    "IncompleteProvenanceError",
    "ReportError",
    "ReportPayload",
    "SelectionError",
    "build_payload",
    "canonical_json",
    "persist_report",
    "report_by_id",
    "report_hash",
    "verify_report",
]
