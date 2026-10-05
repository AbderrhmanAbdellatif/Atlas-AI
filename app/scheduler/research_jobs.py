"""The research job and the report job (docs/phase-6.md S5.1, S6.1, S22 step 12).

Both compose accepted authorities with the accepted Step 5 runner and add no
lifecycle of their own - the runner owns locks, claims, attempts and every
transaction on the job tables. Phase 4 and Phase 5 remain the authorities:

* the **research job** re-evaluates one accepted specification on a
  DEVELOPMENT or VALIDATION window through Phase 4's ``evaluate_specification``;
* the **report job** asks Phase 5 for a walk-forward summary through the public
  façade ``app.evaluation.report.build_evaluation_report`` (S6.1) and checks the
  result with the Step 10 formatter.

This module imports nothing from ``app.evaluation.aggregate``, ``selection``,
``suitability`` or ``trusted`` (S6). It is separate from ``jobs.py`` so the
accepted Step 8 collection job keeps its own, narrower import boundary.

There is no schedule, trigger, timer or service here (step 13), no delivery
(the delivery trigger is step 13, S14.5), and no retry: a repeat of the same
fire time is attempt n+1 through the runner.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.base import utcnow
from app.database.identity import (
    IdentityError,
    ManualResearchIdentity,
    manual_research_config,
    manual_research_identity,
)
from app.database.models import (
    AnalysisReport,
    HypothesisEvaluation,
    JobAttempt,
    JobAttemptStatus,
    JobErrorClass,
    JobType,
    ResearchVerdict,
    ScheduledJob,
)
from app.evaluation import report as phase5_report
from app.reporting.formatter import format_report
from app.research import repository as research_repository
from app.research.hypothesis import HypothesisDraft, HypothesisStatus
from app.research.service import (
    LifecycleError,
    PeriodGuardError,
    ResearchBoundaryError,
    SpecificationIdentityError,
    evaluate_specification,
)
from app.scheduler.policy import HeldOutPolicy
from app.scheduler.runner import (
    JobContext,
    JobFailure,
    JobResult,
    RunReport,
    run_scheduled_job,
)

# --- step 12: the research job and the report job ------------------------------------

#: S4 #2: scheduled research runs DEVELOPMENT and VALIDATION only. The held-out
#: TEST window is never a research-job role, whatever a setting says.
RESEARCH_ROLES = ("development", "validation")
#: S2.1: DEV/VALIDATION research never initiates a TEST consultation. Fixed by
#: trusted code; nothing a caller passes can change it.
RESEARCH_REQUIRES_NEW_TEST_CONSULTATION = False
#: The research role a report may summarise. ``test`` is allowed here only
#: because Phase 5 and the S2 gate both judge it (see ``ReportJob``).
REPORT_ROLES = ("development", "validation", "test")
HELD_OUT_ROLE = "test"


class ScheduledJobDefinitionError(RuntimeError):
    """A research or report job was defined in a way its contract forbids."""


def _identifier(name: str, value: object, *, limit: int = 64) -> str:
    if type(value) is not str or not value or len(value) > limit:
        raise ScheduledJobDefinitionError(f"{name} must be a non-empty string of <= {limit}")
    return value


def _positive(name: str, value: object) -> int:
    if type(value) is not int or value <= 0:
        raise ScheduledJobDefinitionError(f"{name} must be a positive integer")
    return value


def _aware(scheduled_for: object) -> datetime:
    if not isinstance(scheduled_for, datetime) or scheduled_for.utcoffset() is None:
        raise ScheduledJobDefinitionError("scheduled_for must be a timezone-aware fire time")
    return scheduled_for


def _policy(settings: Settings, policy: HeldOutPolicy | None) -> HeldOutPolicy:
    gate = HeldOutPolicy.from_settings(settings) if policy is None else policy
    if not isinstance(gate, HeldOutPolicy):
        raise ScheduledJobDefinitionError("policy must be a HeldOutPolicy")
    return gate


def _earlier_attempts(session: Session, context: JobContext) -> list[JobAttempt]:
    """This logical job's earlier terminal attempts, newest first. Read only."""
    return list(
        session.execute(
            select(JobAttempt)
            .join(ScheduledJob, ScheduledJob.id == JobAttempt.scheduled_job_fk)
            .where(
                ScheduledJob.scheduled_job_id == context.scheduled_job_id,
                JobAttempt.attempt < context.attempt,
                JobAttempt.status.in_(
                    (JobAttemptStatus.SUCCEEDED.value, JobAttemptStatus.SKIPPED.value)
                ),
            )
            .order_by(JobAttempt.attempt.desc())
        ).scalars()
    )


@dataclass(frozen=True)
class ResearchJob:
    """What one research job *is*: re-evaluate one accepted specification.

    Built by trusted code, never from ``JobContext.config`` or a payload. It
    names a stored specification version and a DEV/VALIDATION role; the
    rules, the hypothesis and its declared window all come from the stored
    records. There is no hypothesis generation here - that is phase-5.md
    S17's out-of-scope automated loop.
    """

    specification_id: str
    specification_version: int
    split_role: str
    cadence_seconds: int

    def __post_init__(self) -> None:
        _identifier("specification_id", self.specification_id, limit=36)
        _positive("specification_version", self.specification_version)
        _positive("cadence_seconds", self.cadence_seconds)
        if self.split_role not in RESEARCH_ROLES:
            raise ScheduledJobDefinitionError(
                "a scheduled research job runs on development or validation only"
            )

    def config(self) -> dict[str, Any]:
        return {
            "cadence_seconds": self.cadence_seconds,
            "specification_id": self.specification_id,
            "specification_version": self.specification_version,
            "split_role": self.split_role,
        }


class ManualIdentityMismatch(ScheduledJobDefinitionError):
    """A stored manual request whose job key is not the one its fields derive.

    Raised before anything runs. The request row is never repaired: it is
    append-only, and a key that does not recompute is evidence, not a typo.
    """


@dataclass(frozen=True)
class ManualResearchJob:
    """One manual research run: a stored ``research_run_requests`` row, verified.

    Built only by :meth:`from_request` from a persisted row (Phase 7 step 5B2),
    never from a payload. Its identity is the one the API recorded:
    ``manual_research_identity`` recomputes the key from the row's own fields
    and it must equal the stored ``logical_job_key``, or construction fails
    and nothing runs. There is no cadence - a manual run has none, and a fake
    one would change nothing but the identity.
    """

    run_request_id: str
    specification_id: str
    specification_version: int
    split_role: str
    requested_at: datetime
    logical_job_key: str

    def __post_init__(self) -> None:
        _identifier("run_request_id", self.run_request_id, limit=36)
        _identifier("specification_id", self.specification_id, limit=36)
        _positive("specification_version", self.specification_version)
        _aware(self.requested_at)
        if self.split_role not in RESEARCH_ROLES:
            raise ScheduledJobDefinitionError(
                "a manual research job runs on development or validation only"
            )
        if self._identity().logical_job_key != self.logical_job_key:
            raise ManualIdentityMismatch("the stored job key does not match the request")

    @classmethod
    def from_request(cls, row: Any) -> ManualResearchJob:
        """From a persisted request row (or a snapshot of its columns)."""
        return cls(
            run_request_id=row.run_request_id,
            specification_id=row.specification_id,
            specification_version=row.specification_version,
            split_role=row.split_role,
            requested_at=row.requested_at,
            logical_job_key=row.logical_job_key,
        )

    def _identity(self) -> ManualResearchIdentity:
        try:
            return manual_research_identity(
                run_request_id=self.run_request_id,
                specification_id=self.specification_id,
                specification_version=self.specification_version,
                split_role=self.split_role,
                requested_at=self.requested_at,
            )
        except IdentityError as error:
            raise ManualIdentityMismatch("the request cannot form a manual identity") from error

    @property
    def scheduled_for(self) -> datetime:
        """The manual job's canonical fire time: the recorded request instant, UTC."""
        return self._identity().scheduled_for

    def config(self) -> dict[str, Any]:
        return manual_research_config(
            run_request_id=self.run_request_id,
            specification_id=self.specification_id,
            specification_version=self.specification_version,
            split_role=self.split_role,
        )


def research_result(evaluation: HypothesisEvaluation) -> JobResult:
    """S10.3: a recorded evaluation is SUCCEEDED; one that could not judge is SKIPPED."""
    detail = {"evaluation_id": evaluation.evaluation_id}
    if evaluation.experiment_id:
        detail["experiment_id"] = evaluation.experiment_id
    if evaluation.verdict == ResearchVerdict.INVALID_DATA.value:
        return JobResult.skipped(JobErrorClass.NO_QUALIFYING_EVIDENCE, detail=detail)
    return JobResult.succeeded(detail=detail)


def _handles(session: Session, job: ResearchJob | ManualResearchJob):
    """The stored handles evaluate_specification checks, read from the rows."""
    specification = research_repository.require_specification_version(
        session, job.specification_id, job.specification_version
    )
    hypothesis = research_repository.latest_hypothesis(session, specification.hypothesis_id)
    if hypothesis is None:
        raise JobFailure(JobErrorClass.RESEARCH_REFUSED)
    # The draft is the stored canonical document, re-validated by the Phase 4
    # model and required to hash to the record: the same document, not a copy.
    draft = HypothesisDraft.model_validate(dict(hypothesis.content))
    if draft.content_hash != hypothesis.content_hash:
        raise JobFailure(JobErrorClass.RESEARCH_REFUSED)
    stored_hypothesis = research_repository.StoredHypothesis(
        row_id=hypothesis.id, hypothesis_id=hypothesis.hypothesis_id,
        version=hypothesis.version, status=HypothesisStatus(hypothesis.status),
        content_hash=hypothesis.content_hash,
    )
    stored_specification = research_repository.StoredSpecification(
        row_id=specification.id, specification_id=specification.specification_id,
        version=specification.version, specification_hash=specification.specification_hash,
        accepted=specification.status == "accepted",
    )
    return draft, stored_hypothesis, stored_specification


def run_research_job(
    *,
    engine: Engine,
    session_factory: Callable[[], Session],
    scheduled_for: datetime,
    job: ResearchJob | ManualResearchJob,
    settings: Settings,
    policy: HeldOutPolicy | None = None,
    correlation_id: str | None = None,
    now: Callable[[], datetime] = utcnow,
) -> RunReport:
    """Run one research job for one canonical fire time, through the runner.

    ``job`` is a scheduled :class:`ResearchJob` or a verified
    :class:`ManualResearchJob` - both trusted types, both DEVELOPMENT or
    VALIDATION only. A manual job's fire time is its own recorded request
    instant; any other ``scheduled_for`` would be a different identity, and
    is refused.

    Lifecycle unchanged: lock -> claim + RUNNING -> held-out gate -> Phase 4
    ``evaluate_specification`` -> terminal close -> release.

    **Idempotent per logical job.** An earlier terminal attempt of this same
    logical job that recorded an evaluation is that job's answer: attempt
    n+1 returns it, with no new experiment and no new evaluation.
    """
    _aware(scheduled_for)
    if not isinstance(job, (ResearchJob, ManualResearchJob)):
        raise ScheduledJobDefinitionError("job must be a ResearchJob or a ManualResearchJob")
    if isinstance(job, ManualResearchJob) and scheduled_for != job.scheduled_for:
        raise ScheduledJobDefinitionError("a manual research job runs at its recorded instant")
    gate = _policy(settings, policy)

    def research(context: JobContext) -> JobResult:
        with session_factory() as session:
            for earlier in _earlier_attempts(session, context):
                evaluation_id = (earlier.detail or {}).get("evaluation_id")
                if not evaluation_id:
                    continue
                recorded = session.execute(
                    select(HypothesisEvaluation).where(
                        HypothesisEvaluation.evaluation_id == evaluation_id
                    )
                ).scalar_one_or_none()
                if recorded is not None:
                    return research_result(recorded)
            try:
                draft, stored_hypothesis, stored_specification = _handles(session, job)
                result = evaluate_specification(
                    session, draft=draft, stored_hypothesis=stored_hypothesis,
                    stored_specification=stored_specification, split_role=job.split_role,
                    now=now(), settings=settings,
                )
            except (LifecycleError, PeriodGuardError, SpecificationIdentityError,
                    ResearchBoundaryError, research_repository.OrphanReferenceError,
                    research_repository.ResearchTransitionError) as error:
                session.rollback()
                raise JobFailure(JobErrorClass.RESEARCH_REFUSED) from error
            session.commit()
            recorded = session.execute(
                select(HypothesisEvaluation).where(
                    HypothesisEvaluation.evaluation_id == result.evaluation_id
                )
            ).scalar_one()
            return research_result(recorded)

    return run_scheduled_job(
        engine=engine,
        session_factory=session_factory,
        job_type=JobType.RUN_RESEARCH,
        scheduled_for=scheduled_for,
        config=job.config(),
        work=gate.guard(
            research, requires_new_test_consultation=RESEARCH_REQUIRES_NEW_TEST_CONSULTATION
        ),
        correlation_id=correlation_id,
        now=now,
    )


@dataclass(frozen=True)
class ReportJob:
    """What one report job *is*: a Phase 5 walk-forward summary of one rule and role.

    Built by trusted code. Its ``as_of`` is the job's canonical fire time, so
    the same logical job always asks Phase 5 the same question. A ``test``
    role makes the report TEST-dependent: rebuilding it is a new held-out
    consultation (policy.py), so it needs both the S2 gate and Phase 5's own
    budget. That classification comes from this definition, never a payload.
    """

    specification_hash: str
    split_role: str
    cadence_seconds: int

    def __post_init__(self) -> None:
        _identifier("specification_hash", self.specification_hash, limit=64)
        _positive("cadence_seconds", self.cadence_seconds)
        if self.split_role not in REPORT_ROLES:
            raise ScheduledJobDefinitionError("unknown report research role")

    @property
    def requires_new_test_consultation(self) -> bool:
        return self.split_role == HELD_OUT_ROLE

    def config(self) -> dict[str, Any]:
        return {
            "cadence_seconds": self.cadence_seconds,
            "report_kind": "walk_forward_summary",
            "specification_hash": self.specification_hash,
            "split_role": self.split_role,
        }


#: S10.4: how each Phase 5 refusal category ends the attempt.
_REFUSAL_OUTCOMES = {
    phase5_report.REFUSAL_NO_EVIDENCE: JobErrorClass.NO_QUALIFYING_EVIDENCE,
    phase5_report.REFUSAL_BUDGET: JobErrorClass.TEST_BUDGET_EXHAUSTED,
    phase5_report.REFUSAL_EVIDENCE: JobErrorClass.REPORT_EVIDENCE_REFUSED,
}


def _deliverable(row: AnalysisReport | None) -> bool:
    """The accepted Step 10 formatter renders it and its hash verifies."""
    return row is not None and phase5_report.verify_report(row) and \
        format_report(row).integrity_verified


def run_report_job(
    *,
    engine: Engine,
    session_factory: Callable[[], Session],
    scheduled_for: datetime,
    job: ReportJob,
    settings: Settings,
    policy: HeldOutPolicy | None = None,
    correlation_id: str | None = None,
    now: Callable[[], datetime] = utcnow,
) -> RunReport:
    """Run one report job for one canonical fire time, through the runner.

    Lifecycle unchanged: lock -> claim + RUNNING -> [persisted reuse] ->
    held-out gate -> Phase 5 ``build_evaluation_report`` -> formatter check ->
    terminal close -> release. Phase 5 builds, verifies and budget-checks; this
    job only asks, classifies (S10.4) and records the ``report_id``.

    * **Reuse, no consultation.** An earlier terminal attempt of this logical
      job that recorded a report still verifying is this job's answer - the
      report is retrieved, not rebuilt, so a TEST-dependent report is not
      consulted again. A rebuild whose verified hash equals an existing row
      reuses that row (Phase 5's identity rule), so a repeat writes nothing.
    * **Delivery is not here.** Delivery state is neither read nor written;
      the delivery trigger is step 13 (S14.5), and a report's delivery outcome
      never changes this attempt.
    """
    _aware(scheduled_for)
    if not isinstance(job, ReportJob):
        raise ScheduledJobDefinitionError("job must be a ReportJob")
    gate = _policy(settings, policy)
    as_of = scheduled_for

    def build(context: JobContext) -> JobResult:
        with session_factory() as session:
            for earlier in _earlier_attempts(session, context):
                if earlier.report_id and _deliverable(
                    phase5_report.report_by_id(session, earlier.report_id)
                ):
                    return _report_result(session, earlier.report_id)
            refused = gate.check(
                requires_new_test_consultation=job.requires_new_test_consultation
            )
            if refused is not None:
                return refused
            built = phase5_report.build_evaluation_report(
                session, specification_hash=job.specification_hash,
                split_role=job.split_role, as_of=as_of, reuse_identical=True,
                settings=settings,
            )
            if built.status == phase5_report.REPORT_REFUSED:
                session.rollback()
                outcome = _REFUSAL_OUTCOMES.get(built.category)
                if outcome is None:
                    raise JobFailure(JobErrorClass.REPORT_REFUSED)
                return JobResult.skipped(outcome)
            if not _deliverable(phase5_report.report_by_id(session, built.report_id)):
                session.rollback()
                raise JobFailure(JobErrorClass.REPORT_REFUSED)
            session.commit()
            return _report_result(session, built.report_id)

    return run_scheduled_job(
        engine=engine,
        session_factory=session_factory,
        job_type=JobType.BUILD_REPORT,
        scheduled_for=scheduled_for,
        config=job.config(),
        # The gate is applied inside the callback, after persisted reuse:
        # retrieving an already-persisted report is not a new consultation.
        work=build,
        correlation_id=correlation_id,
        now=now,
    )


def _report_result(session: Session, report_id: str) -> JobResult:
    row = phase5_report.report_by_id(session, report_id)
    return JobResult.succeeded(
        report_id=report_id,
        detail={"report_id": report_id, "report_hash": row.report_hash,
                "report_kind": str(row.report_kind)},
    )
