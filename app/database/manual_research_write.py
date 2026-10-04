"""Recording a manual research run request (Phase 7 step 5B1b).

The one write behind ``POST /actions/research-runs``. It records a request and
nothing else: it executes no research, creates no job or attempt, and imports
nothing from ``app.scheduler``, ``app.reporting`` or the research services.
The scheduler process will execute recorded requests (step 5B2).

**One short transaction, serialised.** On PostgreSQL every submission first
takes one *global* transaction-scoped advisory lock, :data:`SUBMIT_LOCK_KEY`.
Global because the active cap spans every subject: a per-subject lock would
let two different subjects both pass the cap check. Transaction-scoped
because the critical section is a handful of reads and one insert - the
objection Phase 6 raised against ``xact`` locks was about holding them across
long work, which never happens here. ``lock_timeout`` and
``statement_timeout`` bound the wait, so a stuck submission fails instead of
hanging. SQLite (tests only) has no advisory locks; its single writer is the
serialisation there.

**Order, after the lock** (docs/phase-7.md Step 5B1b):

1. the idempotency key - an existing key is replayed (same body) or refused
   (different body) *before* the submission flag is consulted, so turning
   submissions off never strands a client retrying an accepted request;
2. the flag, for a new key only;
3. the specification exists and is accepted;
4. no active request for the same subject;
5. the active cap;
6. the server-owned identity, the insert, the commit.

**Active** is defined once, in SQL, by :func:`active_request_condition` - the
twin of :func:`app.database.manual_research_read.run_request_status` (a test
holds the two together): no job yet, a job without an attempt, or a latest
attempt still ``RUNNING``.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.database.base import utcnow
from app.database.identity import canonical_config_identity, manual_research_identity
from app.database.manual_research_read import (
    STATUS_QUEUED,
    RunRequestRow,
    jobs_by_key,
    run_request_status,
)
from app.database.models import (
    JobAttempt,
    JobAttemptStatus,
    ResearchRunRequest,
    ScheduledJob,
    SpecificationRecord,
)

#: The global submission lock: a signed 64-bit key in its own namespace, so it
#: cannot coincide with a logical job's lock key (those hash job identities).
SUBMIT_LOCK_KEY = int.from_bytes(
    hashlib.sha256(b"atlas.research-run-requests.submit.v1").digest()[:8],
    byteorder="big",
    signed=True,
)
#: How long a submission may wait for the lock, and run, before it gives up.
SUBMIT_LOCK_TIMEOUT_MS = 5000
SUBMIT_STATEMENT_TIMEOUT_MS = 5000

ACCEPTED_SPECIFICATION = "accepted"

#: Refusal reasons this module can decide. The route adds the request-shape ones.
REASON_DISABLED = "actions_disabled"
REASON_UNKNOWN_SPECIFICATION = "unknown_specification"
REASON_NOT_RUNNABLE = "specification_not_runnable"
REASON_KEY_REUSED = "idempotency_key_reused"
REASON_PENDING = "run_already_pending"
REASON_QUEUE_FULL = "queue_full"

OUTCOME_ACCEPTED = "accepted"
OUTCOME_REPLAYED = "replayed"


class SubmissionRefused(Exception):
    """A submission this module refuses. ``reason`` is a stable code.

    ``run_request_id`` is set only for ``run_already_pending``, where naming
    the request that is still active is what lets a client recover.
    """

    def __init__(self, reason: str, *, run_request_id: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.run_request_id = run_request_id


@dataclass(frozen=True)
class Submission:
    """The outcome of an accepted or replayed submission."""

    outcome: str
    request: RunRequestRow


def request_fingerprint(
    *, specification_id: str, specification_version: int, split_role: str
) -> str:
    """SHA-256 of the canonical request body - the subject, and nothing else.

    The idempotency key is deliberately not part of it: the fingerprint
    answers "is this the same body", and the key is what it is compared under.
    """
    body = canonical_config_identity({
        "specification_id": specification_id,
        "specification_version": specification_version,
        "split_role": split_role,
    })
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def active_request_condition() -> Any:
    """SQL for "this request is queued or running", over ``research_run_requests``.

    The twin of ``run_request_status``: active when no ``scheduled_jobs`` row
    carries the request's key, when that job has no attempt, or when its
    highest-numbered attempt is ``RUNNING``. Correlated on the outer
    ``ResearchRunRequest``; reads only indexed unique keys.
    """
    job = aliased(ScheduledJob)
    attempt = aliased(JobAttempt)
    latest = aliased(JobAttempt)
    claimed = select(job.id).where(job.logical_job_key == ResearchRunRequest.logical_job_key)
    latest_number = (
        select(func.max(latest.attempt))
        .where(latest.scheduled_job_fk == job.id)
        .scalar_subquery()
    )
    finished = (
        select(attempt.id)
        .join(job, job.id == attempt.scheduled_job_fk)
        .where(
            job.logical_job_key == ResearchRunRequest.logical_job_key,
            attempt.attempt == latest_number,
            attempt.status != JobAttemptStatus.RUNNING.value,
        )
    )
    # Not claimed, or claimed but its latest attempt is not terminal (which
    # covers both "no attempt" and "latest RUNNING").
    return or_(~claimed.exists(), ~finished.exists())


def _begin(session: Session) -> None:
    """Open the submission transaction: bounded, and holding the global lock."""
    if session.get_bind().dialect.name != "postgresql":
        return
    session.execute(text(f"SET LOCAL lock_timeout = {SUBMIT_LOCK_TIMEOUT_MS}"))
    session.execute(text(f"SET LOCAL statement_timeout = {SUBMIT_STATEMENT_TIMEOUT_MS}"))
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": SUBMIT_LOCK_KEY})


def _row_view(session: Session, row: Any) -> RunRequestRow:
    """A stored request as the read model shows it - the same status rule."""
    job = jobs_by_key(session, [row.logical_job_key]).get(row.logical_job_key)
    return RunRequestRow(
        run_request_id=row.run_request_id,
        requested_at=row.requested_at,
        specification_id=row.specification_id,
        specification_version=row.specification_version,
        split_role=row.split_role,
        status=run_request_status(
            job_exists=job is not None, latest_attempt_status=job[0] if job else None
        ),
        job_attempt_id=job[1] if job else None,
    )


_REQUEST_COLUMNS = (
    ResearchRunRequest.run_request_id,
    ResearchRunRequest.request_fingerprint,
    ResearchRunRequest.requested_at,
    ResearchRunRequest.specification_id,
    ResearchRunRequest.specification_version,
    ResearchRunRequest.split_role,
    ResearchRunRequest.logical_job_key,
)


def _replay(session: Session, idempotency_key: str, fingerprint: str) -> Submission | None:
    """The stored request under this key, if any; refused if its body differs."""
    stored = session.execute(
        select(*_REQUEST_COLUMNS).where(ResearchRunRequest.idempotency_key == idempotency_key)
    ).one_or_none()
    if stored is None:
        return None
    if stored.request_fingerprint != fingerprint:
        raise SubmissionRefused(REASON_KEY_REUSED)
    return Submission(outcome=OUTCOME_REPLAYED, request=_row_view(session, stored))


def submit_research_run(
    session: Session,
    *,
    idempotency_key: str,
    specification_id: str,
    specification_version: int,
    split_role: str,
    submissions_enabled: bool,
    max_active: int,
    now: Callable[[], datetime] = utcnow,
) -> Submission:
    """Record one manual research run request, or replay / refuse. Commits or rolls back.

    The caller has already validated the request's shape. Everything that
    identifies the run - ``run_request_id``, ``requested_at``, the manual
    job's key - is generated here.
    """
    fingerprint = request_fingerprint(
        specification_id=specification_id,
        specification_version=specification_version,
        split_role=split_role,
    )
    try:
        _begin(session)
        replayed = _replay(session, idempotency_key, fingerprint)
        if replayed is not None:
            session.rollback()
            return replayed
        if not submissions_enabled:
            raise SubmissionRefused(REASON_DISABLED)

        status = session.execute(
            select(SpecificationRecord.status).where(
                SpecificationRecord.specification_id == specification_id,
                SpecificationRecord.version == specification_version,
            )
        ).scalar_one_or_none()
        if status is None:
            raise SubmissionRefused(REASON_UNKNOWN_SPECIFICATION)
        if status != ACCEPTED_SPECIFICATION:
            raise SubmissionRefused(REASON_NOT_RUNNABLE)

        pending = session.execute(
            select(ResearchRunRequest.run_request_id)
            .where(
                ResearchRunRequest.specification_id == specification_id,
                ResearchRunRequest.specification_version == specification_version,
                ResearchRunRequest.split_role == split_role,
                active_request_condition(),
            )
            .order_by(ResearchRunRequest.requested_at, ResearchRunRequest.id)
            .limit(1)
        ).scalar_one_or_none()
        if pending is not None:
            raise SubmissionRefused(REASON_PENDING, run_request_id=pending)

        active = session.execute(
            select(func.count()).select_from(ResearchRunRequest).where(active_request_condition())
        ).scalar_one()
        if active >= max_active:
            raise SubmissionRefused(REASON_QUEUE_FULL)

        run_request_id = str(uuid.uuid4())
        requested_at = now()
        identity = manual_research_identity(
            run_request_id=run_request_id,
            specification_id=specification_id,
            specification_version=specification_version,
            split_role=split_role,
            requested_at=requested_at,
        )
        session.add(ResearchRunRequest(
            run_request_id=run_request_id,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            specification_id=specification_id,
            specification_version=specification_version,
            split_role=split_role,
            requested_at=identity.scheduled_for,
            logical_job_key=identity.logical_job_key,
        ))
        session.flush()
        session.commit()
    except SubmissionRefused:
        session.rollback()
        raise
    except IntegrityError:
        # Only reachable without the lock (SQLite) or by a writer outside this
        # path: the key was taken between the lookup and the insert. Answer
        # from what was stored, in a fresh transaction.
        session.rollback()
        _begin(session)
        replayed = _replay(session, idempotency_key, fingerprint)
        session.rollback()
        if replayed is None:
            raise
        return replayed
    except BaseException:
        session.rollback()
        raise

    return Submission(
        outcome=OUTCOME_ACCEPTED,
        request=RunRequestRow(
            run_request_id=run_request_id,
            requested_at=identity.scheduled_for,
            specification_id=specification_id,
            specification_version=specification_version,
            split_role=split_role,
            status=STATUS_QUEUED,
            job_attempt_id=None,
        ),
    )
