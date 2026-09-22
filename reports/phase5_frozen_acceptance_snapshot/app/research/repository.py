"""Persistence for the research layer. Insert-only, versioned, auditable.

There is no ``update_*`` function here and there will not be one: the ORM
guard raises on any UPDATE or DELETE of these rows, and PostgreSQL raises
again from a trigger. A status change writes a new hypothesis *version*; a
changed rule writes a new specification version with a new hash. The history
of what was believed, and of what was refused, is the record.

Rejected model output is stored too. "The model produced something invalid"
is a research finding, and discarding the payload would leave it
unreviewable - so the document is kept as received, marked ``rejected``,
with the validator's structured issues beside it. It is data under review,
never something to execute.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.models import (
    EvidenceRecord,
    Experiment,
    ExperimentStatus,
    HypothesisEvaluation,
    HypothesisRecord,
    SpecificationRecord,
)
from app.observability import get_logger
from app.research.hypothesis import (
    ALLOWED_TRANSITIONS,
    AuthorType,
    HypothesisDraft,
    HypothesisStatus,
)
from app.strategies.spec import StrategySpecification
from app.strategies.validator import ValidationReport

logger = get_logger(__name__)

#: What a log field says instead of an unvalidated value. A fixed marker, so
#: a refusal is still greppable without echoing what was refused (P4-01).
_UNVALIDATED = "unvalidated"


class ResearchTransitionError(ValueError):
    """An illegal lifecycle move, refused before anything is written."""


class OrphanReferenceError(IntegrityError):
    """A record cited a hypothesis or specification version that does not exist.

    It is an :class:`~sqlalchemy.exc.IntegrityError` because that is what it
    is - a referential-integrity failure - and because PostgreSQL raises the
    same class for the same mistake through the composite foreign keys added
    in migration ``c4d1e5f60a72``. The check here runs first so the refusal
    is identical on SQLite, whose foreign keys are not enforced by default;
    docs/phase-4.md records that asymmetry rather than implying parity.

    Nothing is written before the check, so the caller's transaction is
    untouched and a rollback is still the correct response.
    """

    def __init__(self, detail: str) -> None:
        super().__init__(detail, None, Exception(detail))


@dataclass(frozen=True, slots=True)
class StoredHypothesis:
    """What the caller gets back after writing a hypothesis version."""

    row_id: int
    hypothesis_id: str
    version: int
    status: HypothesisStatus
    content_hash: str


@dataclass(frozen=True, slots=True)
class StoredSpecification:
    row_id: int
    specification_id: str
    version: int
    specification_hash: str
    accepted: bool


def _symbol_list(symbols: tuple[str, ...]) -> str:
    return ",".join(symbols)


def require_hypothesis_version(
    session: Session, hypothesis_id: str, version: int
) -> HypothesisRecord:
    """The hypothesis version a record is about to cite, or a refusal."""
    record = session.execute(
        select(HypothesisRecord).where(
            HypothesisRecord.hypothesis_id == hypothesis_id,
            HypothesisRecord.version == version,
        )
    ).scalar_one_or_none()
    if record is None:
        raise OrphanReferenceError(
            f"hypothesis {hypothesis_id} version {version} does not exist; a "
            "specification or evaluation may not cite a hypothesis version "
            "that was never written"
        )
    return record


def require_specification_version(
    session: Session, specification_id: str, version: int
) -> SpecificationRecord:
    """The specification version an evaluation is about to cite."""
    record = session.execute(
        select(SpecificationRecord).where(
            SpecificationRecord.specification_id == specification_id,
            SpecificationRecord.version == version,
        )
    ).scalar_one_or_none()
    if record is None:
        raise OrphanReferenceError(
            f"specification {specification_id} version {version} does not exist"
        )
    return record


def record_hypothesis(
    session: Session,
    draft: HypothesisDraft,
    *,
    hypothesis_id: str | None = None,
    status: HypothesisStatus = HypothesisStatus.DRAFT,
    reason: str = "created",
) -> StoredHypothesis:
    """Write version 1 of a hypothesis, with its evidence."""
    identifier = hypothesis_id or str(uuid.uuid4())
    record = HypothesisRecord(
        hypothesis_id=identifier,
        version=1,
        content_hash=draft.content_hash,
        title=draft.title,
        statement=draft.statement,
        rationale=draft.rationale,
        content=draft.canonical(),
        symbol_list=_symbol_list(draft.symbols),
        timeframe=draft.timeframe,
        status=status.value,
        author_type=draft.author_type.value,
        provenance=draft.provenance.model_dump(mode="json") if draft.provenance else None,
        transition_reason=reason,
    )
    session.add(record)
    session.flush()

    for sequence, evidence in enumerate(draft.evidence, start=1):
        session.add(
            EvidenceRecord(
                hypothesis_row_id=record.id,
                hypothesis_id=identifier,
                hypothesis_version=1,
                sequence=sequence,
                kind=evidence.kind.value,
                reference_type=evidence.reference_type.value,
                locator=evidence.locator,
                summary=evidence.summary,
                evidence_metadata=dict(evidence.metadata) or None,
            )
        )
    session.flush()

    logger.info(
        "hypothesis_recorded",
        component="research",
        event_type="hypothesis_recorded",
        status=status.value,
        symbol=draft.symbols[0],
        timeframe=draft.timeframe,
    )
    return StoredHypothesis(
        row_id=record.id,
        hypothesis_id=identifier,
        version=1,
        status=status,
        content_hash=draft.content_hash,
    )


def latest_hypothesis(session: Session, hypothesis_id: str) -> HypothesisRecord | None:
    return session.execute(
        select(HypothesisRecord)
        .where(HypothesisRecord.hypothesis_id == hypothesis_id)
        .order_by(HypothesisRecord.version.desc())
        .limit(1)
    ).scalar_one_or_none()


def hypothesis_version(
    session: Session, hypothesis_id: str, version: int
) -> HypothesisRecord | None:
    """One exact version, or None. The read behind the ownership check."""
    return session.execute(
        select(HypothesisRecord).where(
            HypothesisRecord.hypothesis_id == hypothesis_id,
            HypothesisRecord.version == version,
        )
    ).scalar_one_or_none()


def hypothesis_versions(session: Session, hypothesis_id: str) -> list[HypothesisRecord]:
    return list(
        session.execute(
            select(HypothesisRecord)
            .where(HypothesisRecord.hypothesis_id == hypothesis_id)
            .order_by(HypothesisRecord.version)
        ).scalars()
    )


def transition_hypothesis(
    session: Session,
    hypothesis_id: str,
    *,
    to: HypothesisStatus,
    reason: str,
) -> StoredHypothesis:
    """Move a hypothesis's status by **appending** a version.

    The previous version is left exactly as it was - that is what makes the
    lifecycle auditable - and an illegal move (TESTED back to DRAFT, anything
    out of ARCHIVED) is refused before a row is written.
    """
    current = latest_hypothesis(session, hypothesis_id)
    if current is None:
        raise ResearchTransitionError(f"unknown hypothesis {hypothesis_id}")

    from_status = HypothesisStatus(current.status)
    if to not in ALLOWED_TRANSITIONS[from_status]:
        raise ResearchTransitionError(
            f"{from_status.value} -> {to.value} is not an allowed transition; "
            f"allowed: {sorted(status.value for status in ALLOWED_TRANSITIONS[from_status])}"
        )

    record = HypothesisRecord(
        hypothesis_id=hypothesis_id,
        version=current.version + 1,
        content_hash=current.content_hash,
        title=current.title,
        statement=current.statement,
        rationale=current.rationale,
        content=current.content,
        symbol_list=current.symbol_list,
        timeframe=current.timeframe,
        status=to.value,
        author_type=current.author_type,
        provenance=current.provenance,
        transition_reason=reason[:200],
    )
    session.add(record)
    session.flush()

    logger.info(
        "hypothesis_transitioned",
        component="research",
        event_type="hypothesis_transitioned",
        status=to.value,
        reason=to.value,
    )
    return StoredHypothesis(
        row_id=record.id,
        hypothesis_id=hypothesis_id,
        version=record.version,
        status=to,
        content_hash=record.content_hash,
    )


def record_specification(
    session: Session,
    *,
    hypothesis_id: str,
    hypothesis_version: int,
    report: ValidationReport,
    payload: dict[str, Any],
    author_type: AuthorType,
    provenance: dict[str, Any] | None = None,
    compiler_version: str | None = None,
    specification_id: str | None = None,
) -> StoredSpecification:
    """Write a specification version - accepted **or** rejected.

    A rejected document keeps its payload and the validator's issues. The
    identity of an accepted one is its hash; of a rejected one, the fact
    that it was refused and why.
    """
    # Checked before anything is written, so an orphan reference cannot
    # even reach the database (P4-05).
    require_hypothesis_version(session, hypothesis_id, hypothesis_version)

    accepted = report.valid and report.specification is not None
    specification: StrategySpecification | None = report.specification
    identifier = specification_id or str(uuid.uuid4())

    previous = session.execute(
        select(SpecificationRecord)
        .where(SpecificationRecord.specification_id == identifier)
        .order_by(SpecificationRecord.version.desc())
        .limit(1)
    ).scalar_one_or_none()
    version = (previous.version + 1) if previous is not None else 1

    document = specification.canonical() if specification is not None else dict(payload)
    record = SpecificationRecord(
        specification_id=identifier,
        version=version,
        specification_hash=(
            specification.specification_hash if specification is not None else ""
        ),
        hypothesis_id=hypothesis_id,
        hypothesis_version=hypothesis_version,
        name=specification.name if specification is not None else str(payload.get("name", ""))[:64],
        declared_version=(
            specification.version
            if specification is not None
            else str(payload.get("version", ""))[:32]
        ),
        schema_version=(
            specification.schema_version
            if specification is not None
            else str(payload.get("schema_version", ""))[:16]
        ),
        timeframe=(
            specification.timeframe
            if specification is not None
            else str(payload.get("timeframe", ""))[:16]
        ),
        symbol_list=(
            _symbol_list(specification.symbols)
            if specification is not None
            else str(payload.get("symbols", ""))[:256]
        ),
        document=document,
        status="accepted" if accepted else "rejected",
        validator_version=report.validator_version,
        compiler_version=compiler_version,
        validation_issues=(
            {"issues": [issue.as_dict() for issue in report.issues]} if report.issues else None
        ),
        required_lookback=report.required_lookback,
        effective_warmup=report.effective_warmup,
        author_type=author_type.value,
        provenance=provenance,
    )
    session.add(record)
    session.flush()

    # Only a validated value may be logged. A rejected document's fields are
    # attacker-controlled: logging ``record.timeframe`` from a refused payload
    # put the payload's own text into the JSON logs (defect P4-01). The
    # rejected document is kept in the audit column, which is the one place
    # the contract allows it, and the log carries a fixed marker instead.
    logger.info(
        "specification_recorded",
        component="research",
        event_type="specification_recorded",
        status=record.status,
        timeframe=(
            specification.timeframe if specification is not None else _UNVALIDATED
        ),
    )
    return StoredSpecification(
        row_id=record.id,
        specification_id=identifier,
        version=version,
        specification_hash=record.specification_hash,
        accepted=accepted,
    )


def latest_specification(
    session: Session, specification_id: str
) -> SpecificationRecord | None:
    return session.execute(
        select(SpecificationRecord)
        .where(SpecificationRecord.specification_id == specification_id)
        .order_by(SpecificationRecord.version.desc())
        .limit(1)
    ).scalar_one_or_none()


def specifications_of(session: Session, hypothesis_id: str) -> list[SpecificationRecord]:
    return list(
        session.execute(
            select(SpecificationRecord)
            .where(SpecificationRecord.hypothesis_id == hypothesis_id)
            .order_by(SpecificationRecord.version)
        ).scalars()
    )


def specification_by_hash(session: Session, digest: str) -> list[SpecificationRecord]:
    return list(
        session.execute(
            select(SpecificationRecord)
            .where(SpecificationRecord.specification_hash == digest)
            .order_by(SpecificationRecord.id)
        ).scalars()
    )


def record_evaluation(
    session: Session,
    *,
    evaluation_id: str | None = None,
    hypothesis_id: str,
    hypothesis_version: int,
    specification_id: str,
    specification_version: int,
    specification_hash: str,
    validator_version: str,
    compiler_version: str,
    split_role: str,
    verdict: str,
    data_quality_verdict: str,
    validation_status: str,
    experiment_id: str | None = None,
    experiment_row_id: int | None = None,
    config_hash: str | None = None,
    dataset_fingerprint: str | None = None,
    period_start: datetime | None = None,
    period_end: datetime | None = None,
    metrics: dict[str, Any] | None = None,
    numbers: dict[str, Any] | None = None,
    trades: int = 0,
) -> HypothesisEvaluation:
    """Write one evaluation record. Append-only, like everything here."""
    require_hypothesis_version(session, hypothesis_id, hypothesis_version)
    require_specification_version(session, specification_id, specification_version)

    record = HypothesisEvaluation(
        evaluation_id=evaluation_id or str(uuid.uuid4()),
        hypothesis_id=hypothesis_id,
        hypothesis_version=hypothesis_version,
        specification_id=specification_id,
        specification_version=specification_version,
        specification_hash=specification_hash,
        validator_version=validator_version,
        compiler_version=compiler_version,
        experiment_id=experiment_id,
        experiment_row_id=experiment_row_id,
        config_hash=config_hash,
        dataset_fingerprint=dataset_fingerprint,
        split_role=split_role,
        period_start=period_start,
        period_end=period_end,
        verdict=verdict,
        data_quality_verdict=data_quality_verdict,
        validation_status=validation_status,
        metrics=metrics,
        trades=trades,
        simulated=True,
        **(numbers or {}),
    )
    session.add(record)
    session.flush()

    logger.info(
        "evaluation_recorded",
        component="research",
        event_type="evaluation_recorded",
        status=verdict,
        trades=trades,
    )
    return record


def evaluations_of(
    session: Session, hypothesis_id: str, *, split_role: str | None = None
) -> list[HypothesisEvaluation]:
    statement = (
        select(HypothesisEvaluation)
        .where(HypothesisEvaluation.hypothesis_id == hypothesis_id)
        .order_by(HypothesisEvaluation.id)
    )
    if split_role is not None:
        statement = statement.where(HypothesisEvaluation.split_role == split_role)
    return list(session.execute(statement).scalars())


def evaluations_by_specification_hash(
    session: Session, specification_hash: str
) -> list[HypothesisEvaluation]:
    """Every evaluation of one exact rule, whatever hypothesis version ran it.

    Used by the test-window lifecycle guard: "has this rule already been
    examined out of sample?" is a question about the *rule*, so it is asked
    by hash rather than by row id.
    """
    if not specification_hash:
        return []
    return list(
        session.execute(
            select(HypothesisEvaluation)
            .where(HypothesisEvaluation.specification_hash == specification_hash)
            .order_by(HypothesisEvaluation.id)
        ).scalars()
    )


def qualifying_evaluations(
    session: Session,
    specification_hash: str,
    *,
    roles: frozenset[str],
    verdicts: frozenset[str],
    validation_status: str = "accepted",
) -> list[HypothesisEvaluation]:
    """Evaluations that *prove* this exact rule was really examined.

    :func:`evaluations_by_specification_hash` answers "is there a row?".
    That is not the same question, and treating it as one was defect P4F-02:
    a row saying ``validation_status='rejected'`` with no experiment at all
    was accepted as evidence of a prior in-sample examination.

    A row qualifies only when every part of the claim is present and agrees:

    * the caller's roles - the in-sample windows, never ``test`` itself;
    * ``validation_status`` is accepted, so a refused row proves nothing;
    * the verdict is one the caller counts as *evaluated* (the policy lives
      in the service layer; profitability is deliberately not part of it);
    * ``experiment_id`` **and** ``experiment_row_id`` are both set, and the
      joined experiment's own ``experiment_id`` is the same one - a dangling
      or mismatched citation is not an experiment;
    * that experiment completed; and
    * that experiment actually ran **this** specification hash, which is
      checked against the parameters the engine stored, not against the
      research row that is being trusted.

    The last check is the reason this is a function rather than a filter on
    the existing query: it compares two independently written records, so a
    row cannot vouch for itself.
    """
    if not specification_hash or not roles or not verdicts:
        return []
    statement = (
        select(HypothesisEvaluation, Experiment)
        .join(Experiment, Experiment.id == HypothesisEvaluation.experiment_row_id)
        .where(
            HypothesisEvaluation.specification_hash == specification_hash,
            HypothesisEvaluation.split_role.in_(sorted(roles)),
            HypothesisEvaluation.validation_status == validation_status,
            HypothesisEvaluation.verdict.in_(sorted(verdicts)),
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


def evidence_of(
    session: Session, hypothesis_id: str, *, version: int | None = None
) -> list[EvidenceRecord]:
    statement = (
        select(EvidenceRecord)
        .where(EvidenceRecord.hypothesis_id == hypothesis_id)
        .order_by(EvidenceRecord.sequence)
    )
    if version is not None:
        statement = statement.where(EvidenceRecord.hypothesis_version == version)
    return list(session.execute(statement).scalars())
