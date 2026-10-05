"""The manual research consumer (Phase 7 step 5B2).

``POST /actions/research-runs`` records a request and executes nothing. This
module, run only inside the scheduler process, executes recorded requests -
one per invocation - through the accepted ``run_research_job`` and its runner.
Nothing else: no report, no delivery, no retry, and no write to
``research_run_requests``, whose status stays derived from the job tables.

**One consumer at a time, everywhere.** Each invocation takes a dedicated
advisory lock, :data:`MANUAL_CONSUMER_LOCK`, *before* it selects anything and
holds it until the runner has returned. Two scheduler processes therefore
never select the same request. That matters beyond the backtest running once:
without it, a consumer arriving after the winner closed its attempt would find
the per-job lock free and the claim already made, and the runner would record
an attempt 2. Lock order is always this consumer lock, then the runner's
per-job lock - never the reverse.

The lock is a ``job_lock`` keyed by a fixed name. ``job_lock`` hashes the name
it is given; logical job keys are 64-character hex strings and this name is
not one, and the API's submission lock hashes a different literal - so the
three key spaces cannot coincide by construction.

**Selection.** The oldest request no ``scheduled_jobs`` row carries yet::

    WHERE NOT EXISTS (SELECT 1 FROM scheduled_jobs s
                      WHERE s.logical_job_key = research_run_requests.logical_job_key)
    ORDER BY requested_at ASC, id ASC LIMIT 1

Once the runner has claimed a request's key, the request is never selected
again - whatever happens to its attempt. A failure derives ``failed``; a
process death leaves a ``RUNNING`` attempt for the accepted reconciliation to
close. A new run is a new request.

**Identity.** The row is turned into a :class:`ManualResearchJob`, which
recomputes the manual identity from the row's fields and requires the stored
key. A mismatch runs nothing - no job, no attempt - and is logged by
``run_request_id`` only. The row is not repaired, so it stays queued and is
selected again on the next tick: fail closed, with an operator looking.

**Not the submission flag.** ``RESEARCH_RUN_REQUESTS_ENABLED`` gates *new*
submissions in the API process. A request it already accepted is durable and
is drained regardless; this module never reads that setting.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import Engine, exists, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.base import utcnow
from app.database.models import ResearchRunRequest, ScheduledJob
from app.observability import get_logger
from app.scheduler.locks import job_lock
from app.scheduler.policy import HeldOutPolicy
from app.scheduler.research_jobs import (
    ManualIdentityMismatch,
    ManualResearchJob,
    run_research_job,
)
from app.scheduler.runner import RunReport

logger = get_logger(__name__)

#: The consumer's lock name. ``job_lock`` derives the PostgreSQL key from it.
MANUAL_CONSUMER_LOCK = "atlas.scheduler.manual-research-consumer.v1"


class ConsumerOutcome(StrEnum):
    """What one invocation did. Fixed names, safe to log."""

    LOCK_BUSY = "lock_busy"
    NO_REQUEST = "no_request"
    IDENTITY_MISMATCH = "identity_mismatch"
    RAN = "ran"


@dataclass(frozen=True)
class ConsumerTick:
    outcome: ConsumerOutcome
    run_request_id: str | None = None
    report: RunReport | None = None


@dataclass(frozen=True)
class QueuedRequest:
    """The columns of one queued request, read once, detached from any session."""

    id: int
    run_request_id: str
    specification_id: str
    specification_version: int
    split_role: str
    requested_at: datetime
    logical_job_key: str


def oldest_unclaimed_request(session: Session) -> QueuedRequest | None:
    """The oldest request no scheduled job carries yet. One read; writes nothing."""
    claimed = exists().where(ScheduledJob.logical_job_key == ResearchRunRequest.logical_job_key)
    row = session.execute(
        select(
            ResearchRunRequest.id,
            ResearchRunRequest.run_request_id,
            ResearchRunRequest.specification_id,
            ResearchRunRequest.specification_version,
            ResearchRunRequest.split_role,
            ResearchRunRequest.requested_at,
            ResearchRunRequest.logical_job_key,
        )
        .where(~claimed)
        .order_by(ResearchRunRequest.requested_at.asc(), ResearchRunRequest.id.asc())
        .limit(1)
    ).one_or_none()
    return None if row is None else QueuedRequest(**row._asdict())


def consume_one_manual_request(
    *,
    engine: Engine,
    session_factory: Callable[[], Session],
    settings: Settings,
    policy: HeldOutPolicy | None = None,
    now: Callable[[], datetime] = utcnow,
    run: Callable[..., RunReport] = run_research_job,
) -> ConsumerTick:
    """Execute at most one queued manual request, under the consumer lock.

    ``run`` is the accepted ``run_research_job``; tests may observe the call.
    The lock is held across selection, verification and the whole run.
    """
    with job_lock(engine, MANUAL_CONSUMER_LOCK) as lock:
        if lock is None:
            logger.info("scheduler.manual_research", component="scheduler",
                        outcome=ConsumerOutcome.LOCK_BUSY.value)
            return ConsumerTick(ConsumerOutcome.LOCK_BUSY)

        # A short read, closed before anything runs: no transaction spans the work.
        with session_factory() as session:
            queued = oldest_unclaimed_request(session)
            session.rollback()
        if queued is None:
            logger.debug("scheduler.manual_research", component="scheduler",
                         outcome=ConsumerOutcome.NO_REQUEST.value)
            return ConsumerTick(ConsumerOutcome.NO_REQUEST)

        try:
            job = ManualResearchJob.from_request(queued)
        except ManualIdentityMismatch:
            logger.error("scheduler.manual_research", component="scheduler",
                         outcome=ConsumerOutcome.IDENTITY_MISMATCH.value,
                         run_request_id=queued.run_request_id)
            return ConsumerTick(ConsumerOutcome.IDENTITY_MISMATCH, queued.run_request_id)

        report = run(
            engine=engine,
            session_factory=session_factory,
            scheduled_for=job.scheduled_for,
            job=job,
            settings=settings,
            policy=policy,
            now=now,
        )
        logger.info("scheduler.manual_research", component="scheduler",
                    outcome=ConsumerOutcome.RAN.value, run_request_id=job.run_request_id,
                    status=report.outcome.value, error_class=report.error_class)
        return ConsumerTick(ConsumerOutcome.RAN, job.run_request_id, report)
