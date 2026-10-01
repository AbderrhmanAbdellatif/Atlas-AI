"""One scheduled fire, in order: collection -> research -> reports -> delivery (S9.9).

Step 13 orchestration only. Every stage is an accepted job callable through the
accepted Step 5 runner, so each stage is its own logical job with its own
lock, claim and attempts:

* collection - Step 8 ``run_collection_job``;
* research   - Step 12 ``run_research_job``, one per trusted definition;
* reports    - Step 12 ``run_report_job``, one per trusted definition;
* delivery   - a ``deliver_report`` logical job per (report definition,
  allowlisted recipient), whose callback calls the accepted Step 11
  ``deliver_report`` and nothing else.

**Ordering is by persisted state, not by time.** Delivery delivers only the
report that *this fire's* report job recorded on a ``SUCCEEDED`` attempt -
read from ``job_attempts``, never assumed because the report stage ran.
Without one the delivery job is ``SKIPPED`` / ``no_qualifying_evidence``.

**Fail safe.** One stage raising (an infrastructure fault - the runner's own
``AttemptNotClosed``, a lost database) is logged by exception *type* and the
next stage still runs; later stages judge persisted state, so nothing is
invented. ``KeyboardInterrupt``/``SystemExit`` propagate.

Nothing here owns a lock, a claim, a transaction on the job tables, a retry,
an exchange client or a Telegram request.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.collectors import PublicExchange
from app.config import Settings
from app.database.base import utcnow
from app.database.identity import canonical_config_identity, logical_job_key
from app.database.models import JobAttempt, JobAttemptStatus, JobErrorClass, JobType, ScheduledJob
from app.observability import get_logger
from app.reporting.delivery import DeliveryConfig, DeliveryOutcome, deliver_report
from app.scheduler.jobs import run_collection_job
from app.scheduler.policy import HeldOutPolicy
from app.scheduler.research_jobs import ReportJob, ResearchJob, run_report_job, run_research_job
from app.scheduler.runner import JobContext, JobFailure, JobResult, RunReport, run_scheduled_job

logger = get_logger(__name__)

#: S2.1: delivering an already-persisted report is never a new TEST consultation.
DELIVERY_REQUIRES_NEW_TEST_CONSULTATION = False


class PipelineError(RuntimeError):
    """A pipeline was defined in a way its contract forbids."""


def canonical_fire(scheduled_for: datetime) -> datetime:
    """The trigger's fire time as canonical UTC (S9.1). A naive value is refused."""
    if not isinstance(scheduled_for, datetime) or scheduled_for.utcoffset() is None:
        raise PipelineError("a fire time must be timezone-aware")
    return scheduled_for.astimezone(UTC)


@dataclass(frozen=True)
class DeliveryJob:
    """Deliver one report definition's report for one fire to one allowlist name."""

    report: ReportJob
    recipient: str

    def __post_init__(self) -> None:
        if not isinstance(self.report, ReportJob):
            raise PipelineError("a delivery job delivers a ReportJob's report")
        if type(self.recipient) is not str or not self.recipient or len(self.recipient) > 64:
            raise PipelineError("a delivery recipient is a non-empty allowlist name")

    def config(self) -> dict[str, Any]:
        return {"cadence_seconds": self.report.cadence_seconds, "recipient": self.recipient,
                "report": self.report.config()}


@dataclass(frozen=True)
class PipelinePlan:
    """Everything one fire runs, built by trusted code from Settings (S9.9)."""

    cadence_seconds: int
    collection: bool = True
    research: tuple[ResearchJob, ...] = ()
    reports: tuple[ReportJob, ...] = ()
    recipients: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if type(self.cadence_seconds) is not int or self.cadence_seconds <= 0:
            raise PipelineError("cadence_seconds must be a positive integer")
        if not all(isinstance(job, ResearchJob) for job in self.research):
            raise PipelineError("research entries must be ResearchJob")
        if not all(isinstance(job, ReportJob) for job in self.reports):
            raise PipelineError("report entries must be ReportJob")
        if len(set(self.recipients)) != len(self.recipients):
            raise PipelineError("a delivery recipient is named twice")

    def deliveries(self) -> tuple[DeliveryJob, ...]:
        return tuple(DeliveryJob(report, name) for report in self.reports
                     for name in self.recipients)


@dataclass(frozen=True)
class PipelineRun:
    """What one fire did: each stage's ``RunReport``, or the type that stopped it."""

    scheduled_for: datetime
    stages: tuple[tuple[str, RunReport | str], ...] = field(default_factory=tuple)


def _fired_report_id(session: Session, report: ReportJob, scheduled_for: datetime) -> str | None:
    """The report this fire's report job recorded on a SUCCEEDED attempt, if any."""
    key = logical_job_key(job_type=JobType.BUILD_REPORT.value, scheduled_for=scheduled_for,
                          config_identity=canonical_config_identity(report.config()))
    return session.execute(
        select(JobAttempt.report_id)
        .join(ScheduledJob, ScheduledJob.id == JobAttempt.scheduled_job_fk)
        .where(ScheduledJob.logical_job_key == key,
               JobAttempt.status == JobAttemptStatus.SUCCEEDED.value,
               JobAttempt.report_id.is_not(None))
        .order_by(JobAttempt.attempt.desc())
    ).scalars().first()


#: How the Step 11 outcome ends the delivery job's attempt. ``already_delivered``
#: is a success because the report *was* confirmed earlier; nothing is resent.
_SKIP = {DeliveryOutcome.UNKNOWN: JobErrorClass.DELIVERY_UNCONFIRMED,
         DeliveryOutcome.UNKNOWN_NOT_RESENT: JobErrorClass.DELIVERY_UNCONFIRMED,
         DeliveryOutcome.ATTEMPTS_EXHAUSTED: JobErrorClass.DELIVERY_FAILED,
         DeliveryOutcome.NOT_RUN: JobErrorClass.LOCK_NOT_ACQUIRED}


def delivery_result(outcome: DeliveryOutcome, report_id: str) -> JobResult:
    if outcome in (DeliveryOutcome.CONFIRMED_SUCCESS, DeliveryOutcome.ALREADY_DELIVERED):
        return JobResult.succeeded(report_id=report_id, detail={"report_id": report_id})
    if outcome in _SKIP:
        return JobResult.skipped(_SKIP[outcome], detail={"report_id": report_id})
    if outcome is DeliveryOutcome.REPORT_NOT_FOUND:
        raise JobFailure(JobErrorClass.REPORT_REFUSED)
    raise JobFailure(JobErrorClass.DELIVERY_FAILED)


def run_delivery_job(
    *,
    engine: Engine,
    session_factory: Callable[[], Session],
    scheduled_for: datetime,
    job: DeliveryJob,
    delivery_config: DeliveryConfig,
    correlation_id: str | None = None,
    now: Callable[[], datetime] = utcnow,
) -> RunReport:
    """One delivery job for one fire, through the runner and the Step 11 API only."""
    fire = canonical_fire(scheduled_for)
    if not isinstance(job, DeliveryJob):
        raise PipelineError("job must be a DeliveryJob")
    if not isinstance(delivery_config, DeliveryConfig):
        raise PipelineError("delivery needs the Step 11 DeliveryConfig")

    def deliver(context: JobContext) -> JobResult:
        with session_factory() as session:
            report_id = _fired_report_id(session, job.report, fire)
        if report_id is None:
            return JobResult.skipped(JobErrorClass.NO_QUALIFYING_EVIDENCE)
        outcome = deliver_report(engine=engine, session_factory=session_factory,
                                 report_id=report_id, recipient=job.recipient,
                                 config=delivery_config, correlation_id=context.correlation_id,
                                 now=now)
        return delivery_result(outcome.outcome, report_id)

    gate = HeldOutPolicy()  # delivery never consults TEST; the classification is constant
    return run_scheduled_job(
        engine=engine, session_factory=session_factory, job_type=JobType.DELIVER_REPORT,
        scheduled_for=fire, config=job.config(),
        work=gate.guard(deliver,
                        requires_new_test_consultation=DELIVERY_REQUIRES_NEW_TEST_CONSULTATION),
        correlation_id=correlation_id, now=now,
    )


ExchangeFactory = Callable[[Settings], PublicExchange]


def run_pipeline(
    *,
    engine: Engine,
    session_factory: Callable[[], Session],
    settings: Settings,
    plan: PipelinePlan,
    scheduled_for: datetime,
    exchange_factory: ExchangeFactory = PublicExchange.create,
    delivery_config: DeliveryConfig | None = None,
    policy: HeldOutPolicy | None = None,
    now: Callable[[], datetime] = utcnow,
) -> PipelineRun:
    """Run every stage of one fire, in order, each through its accepted job."""
    fire = canonical_fire(scheduled_for)
    if not isinstance(plan, PipelinePlan):
        raise PipelineError("plan must be a PipelinePlan")
    gate = HeldOutPolicy.from_settings(settings) if policy is None else policy
    common = dict(engine=engine, session_factory=session_factory, scheduled_for=fire, now=now)
    stages: list[tuple[str, Callable[[], RunReport]]] = []
    if plan.collection:
        stages.append(("collection", lambda: run_collection_job(
            **common, settings=settings, exchange_factory=exchange_factory, policy=gate)))
    for job in plan.research:
        stages.append((f"research:{job.split_role}", lambda job=job: run_research_job(
            **common, job=job, settings=settings, policy=gate)))
    for job in plan.reports:
        stages.append((f"report:{job.split_role}", lambda job=job: run_report_job(
            **common, job=job, settings=settings, policy=gate)))
    if delivery_config is not None:
        for delivery in plan.deliveries():
            stages.append(("delivery", lambda delivery=delivery: run_delivery_job(
                **common, job=delivery, delivery_config=delivery_config)))

    results: list[tuple[str, RunReport | str]] = []
    for name, stage in stages:
        try:
            outcome = stage()
        except Exception as error:  # an infrastructure fault; later stages judge state
            logger.error("pipeline.stage_failed", component="scheduler", stage=name,
                         error_type=type(error).__name__)
            results.append((name, type(error).__name__))
            continue
        results.append((name, outcome))
    logger.info("pipeline.fire_completed", component="scheduler",
                scheduled_for=fire.isoformat(), stages=len(results))
    return PipelineRun(scheduled_for=fire, stages=tuple(results))
