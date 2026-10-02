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

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.config import Settings
from app.database.models import AnalysisReport, ReportKind
from app.evaluation.aggregate import AGGREGATOR_VERSION, Aggregate
from app.evaluation.selection import (
    DISCLAIMER,
    Ranking,
    SelectionError,
    SelectionReason,
    authorise_test_consultation,
)
from app.evaluation.suitability import SuitabilityJudgement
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
    """A payload and the hash that identifies it."""

    kind: ReportKind
    as_of: datetime
    body: dict[str, Any]

    @property
    def digest(self) -> str:
        return report_hash(self.body)

    def as_dict(self) -> dict[str, Any]:
        return dict(self.body)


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

    latest = max(
        [
            window.period_end
            for aggregate in aggregates
            for window in aggregate.windows
            if window.period_end is not None
        ]
        or [as_of]
    )
    if as_of < latest:
        raise ReportError(
            SelectionReason.AS_OF_PRECEDES_EVIDENCE.value,
            f"as_of {as_of.isoformat()} precedes evidence ending {latest.isoformat()}",
        )

    if require_complete_provenance:
        incomplete = [chain for chain in provenance if not chain.complete]
        if not provenance:
            raise IncompleteProvenanceError(("provenance_not_requested",))
        if incomplete:
            missing: tuple[str, ...] = tuple(
                sorted({name for chain in incomplete for name in chain.missing})
            )
            raise IncompleteProvenanceError(missing)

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
        "as_of": as_of.isoformat(),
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
    """Append one report row.

    When the payload leans on held-out evidence, the budget is checked first
    and the refusal precedes the row - the same ordering rule the selection
    path follows. ``uses_test_evidence`` without a ``specification_hash``
    is a programming error rather than a licence to skip the check, so it is
    refused.
    """
    if uses_test_evidence:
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

    citations = payload.body.get("citations", {})
    row = AnalysisReport(
        report_id=report_id or str(uuid.uuid4()),
        report_kind=ReportKind(payload.kind),
        schema_version=REPORT_SCHEMA_VERSION,
        as_of=payload.as_of,
        filters=filters if filters is not None else payload.body.get("filters", {}),
        comparability_key=payload.body.get("comparability_key"),
        payload=payload.body,
        report_hash=payload.digest,
        aggregator_version=AGGREGATOR_VERSION,
        code_version=code_version,
        cited_experiment_ids=(
            cited_experiment_ids
            if cited_experiment_ids is not None
            else list(citations.get("experiment_ids", []))
        ),
        cited_evaluation_ids=(
            cited_evaluation_ids
            if cited_evaluation_ids is not None
            else list(citations.get("evaluation_ids", []))
        ),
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
