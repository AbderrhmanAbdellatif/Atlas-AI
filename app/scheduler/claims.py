"""Claiming a logical job, and allocating the attempt that will run it.

Two operations, and nothing else. This module creates the `scheduled_jobs`
row that says *this unit of work exists* and the `job_attempts` row that says
*an execution of it has begun*. It does not execute anything, classify an
error, decide a retry, reconcile a stale run or touch a delivery - those are
later steps, and keeping them out is what makes these two testable on their
own.

**The claim is the INSERT, not a check before it.** A `SELECT` followed by an
`INSERT` is not a claim; it is a guess with a race in the middle, and under
two concurrent runners it produces either a duplicate row or an unexplained
integrity error. The duplicate guard is the unique constraint on
`logical_job_key`, and the operation that consults it is a single
`INSERT ... ON CONFLICT DO NOTHING`. Whether this process won is then read
from how many rows that statement inserted - not from a subsequent lookup.

**Identity is derived here, never accepted.** A caller supplies what the job
*is* - its type, its fire time, its configuration - and this module computes
the canonical `config_identity` and `logical_job_key` with the Step 2 identity
functions. Accepting a caller-supplied key would mean two callers who disagree
about canonicalisation could each claim "the same" job under different keys,
and the constraint would never notice.

**The lock is the caller's.** See :func:`claim_scheduled_job` for why, and for
what is required as evidence of it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.database.identity import (
    canonical_config_identity,
    canonical_utc,
)
from app.database.identity import (
    logical_job_key as derive_logical_job_key,
)
from app.database.models import JobAttempt, JobAttemptStatus, JobType, ScheduledJob
from app.observability import get_logger
from app.scheduler.locks import LockHandle

logger = get_logger(__name__)


class ClaimError(RuntimeError):
    """Base class for the ways a claim refuses to proceed."""


class LockNotHeldError(ClaimError):
    """A claim was attempted without evidence that the job lock is held.

    Not a defensive nicety. Without the lock two runners can both reach the
    attempt allocator for one job, and `MAX(attempt) + 1` is only correct when
    something serialises it.
    """


class ClaimIdentityMismatch(ClaimError):
    """A stored row has our ``logical_job_key`` but describes a different job.

    This should be impossible, which is exactly why it is checked. The key is
    SHA-256 over the canonical identity, so a row bearing it should agree with
    that identity in every field; if it does not, the row is either corrupt or
    the product of a SHA-256 collision, and in both cases treating it as "the
    same job" would silently attach this execution to someone else's work.

    Distinct from the 64-bit advisory *lock* key, which is a truncation of this
    hash and may collide at the ordinary 64-bit rate. A lock-key collision only
    costs two unrelated jobs some serialisation. ``logical_job_key`` remains
    the authoritative identity, and a collision *there* is what this refuses.
    """


class ClaimOutcome(StrEnum):
    """What happened when this process tried to claim the job."""

    #: This process inserted the row. It is the first to reach this job.
    CREATED = "created"
    #: The row already existed. Another process claimed it earlier - which is
    #: normal, and for a retry it is the expected outcome.
    ALREADY_EXISTS = "already_exists"
    #: The job lock was not held, so nothing was read or written at all.
    LOCK_NOT_ACQUIRED = "lock_not_acquired"


@dataclass(frozen=True)
class ClaimResult:
    """The outcome, and the row it refers to.

    ``scheduled_job`` is ``None`` only for :attr:`ClaimOutcome.LOCK_NOT_ACQUIRED`,
    where by definition nothing was touched.
    """

    outcome: ClaimOutcome
    scheduled_job: ScheduledJob | None
    logical_job_key: str | None = None
    config_identity: str | None = None

    @property
    def claimed(self) -> bool:
        """True when a row exists for this job, whoever created it."""
        return self.scheduled_job is not None


def _insert_ignoring_conflict(session: Session, values: dict[str, Any]) -> bool:
    """``INSERT ... ON CONFLICT (logical_job_key) DO NOTHING``. Did we insert?

    The dialect-specific constructor is unavoidable: ``ON CONFLICT`` is not
    standard SQL and SQLAlchemy exposes it per dialect. Both supported engines
    have it, and the conflict target is named explicitly so that a future
    second unique constraint on this table cannot quietly start absorbing
    conflicts this statement was never meant to swallow.

    The answer comes from ``RETURNING``, not from ``rowcount``. That was the
    first implementation and it is wrong on the engine that matters: psycopg3
    reports ``rowcount == -1`` for this statement, so "did we insert?" read as
    ``rowcount == 1`` is *always false* on PostgreSQL. Every claim would have
    reported ``ALREADY_EXISTS``, including the one that created the row - the
    row itself would be correct and the outcome a lie, which is the kind of
    defect that survives a green unit suite on SQLite. ``RETURNING`` yields one
    row when the insert happened and none when the conflict clause swallowed
    it, on both engines and without ambiguity.
    """
    table = ScheduledJob.__table__
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        statement = postgresql.insert(table).values(**values)
    elif dialect == "sqlite":
        statement = sqlite.insert(table).values(**values)
    else:  # pragma: no cover - the project supports two engines
        raise ClaimError(f"no ON CONFLICT support for dialect {dialect!r}")
    statement = statement.on_conflict_do_nothing(
        index_elements=["logical_job_key"]
    ).returning(table.c.id)
    return session.execute(statement).first() is not None


def claim_scheduled_job(
    session: Session,
    *,
    job_type: JobType | str,
    scheduled_for: datetime,
    config: dict[str, Any],
    lock: LockHandle | None,
) -> ClaimResult:
    """Ensure exactly one ``scheduled_jobs`` row exists for this logical job.

    Returns :attr:`~ClaimOutcome.CREATED` if this process inserted it and
    :attr:`~ClaimOutcome.ALREADY_EXISTS` if it was already there. Both are
    successful outcomes; which one occurred is what a caller needs to decide
    whether this is a first run or a further attempt, and it is answered by
    the database rather than inferred.

    **Lock ownership: the caller holds it, and must pass the handle.** The
    alternative - acquiring internally - cannot work here. The lock has to
    outlive this function: it protects the *execution* that follows the commit,
    not just the row insert, and Step 3's helper releases on exit. Acquiring it
    here would also mean the runner could not hold it around the claim without
    a nested acquisition, which Step 3 refuses outright.

    Passing the handle rather than a boolean makes the evidence checkable: the
    handle names the logical job it was taken for, and this function derives
    the key independently and compares. Locking job A and claiming job B is
    therefore not expressible, which is a mistake that would otherwise produce
    perfectly valid-looking rows.

    ``lock=None`` means the lock was contended. Nothing is read or written and
    :attr:`~ClaimOutcome.LOCK_NOT_ACQUIRED` comes back: no row, no attempt, not
    even a ``SKIPPED`` one, because no execution was attempted. What a runner
    does with that is Step 5's business.

    Nothing here commits. The caller owns the transaction, so that the claim
    and the attempt that follows land together or not at all (S8).
    """
    resolved_type = JobType(job_type).value
    config_identity = canonical_config_identity(config)
    key = derive_logical_job_key(
        job_type=resolved_type,
        scheduled_for=scheduled_for,
        config_identity=config_identity,
    )

    if lock is None:
        logger.debug(
            "claim.lock_not_acquired",
            logical_job_key=key,
            job_type=resolved_type,
        )
        return ClaimResult(
            outcome=ClaimOutcome.LOCK_NOT_ACQUIRED,
            scheduled_job=None,
            logical_job_key=key,
            config_identity=config_identity,
        )

    if lock.logical_job_key != key:
        raise LockNotHeldError(
            "the supplied lock is for a different logical job: held "
            f"{lock.logical_job_key!r}, claiming {key!r}"
        )

    created = _insert_ignoring_conflict(
        session,
        {
            "scheduled_job_id": str(uuid.uuid4()),
            "logical_job_key": key,
            "job_type": resolved_type,
            "scheduled_for": scheduled_for,
            "config_identity": config_identity,
            "created_at": canonical_now(),
        },
    )

    stored = session.execute(
        select(ScheduledJob).where(ScheduledJob.logical_job_key == key)
    ).scalar_one()
    _require_matching_identity(stored, resolved_type, scheduled_for, config_identity)

    outcome = ClaimOutcome.CREATED if created else ClaimOutcome.ALREADY_EXISTS
    logger.debug(
        "claim.scheduled_job",
        logical_job_key=key,
        scheduled_job_id=stored.scheduled_job_id,
        job_type=resolved_type,
        claim_outcome=outcome.value,
    )
    return ClaimResult(
        outcome=outcome,
        scheduled_job=stored,
        logical_job_key=key,
        config_identity=config_identity,
    )


def canonical_now() -> datetime:
    """The insert timestamp. Separated so tests can see it is not identity."""
    from app.database.base import utcnow

    return utcnow()


def _require_matching_identity(
    stored: ScheduledJob,
    job_type: str,
    scheduled_for: datetime,
    config_identity: str,
) -> None:
    """The stored row must describe the job whose key it carries."""
    differences: list[str] = []
    if str(stored.job_type) != job_type:
        differences.append(f"job_type {stored.job_type!r} != {job_type!r}")
    if canonical_utc(stored.scheduled_for) != canonical_utc(scheduled_for):
        differences.append(
            f"scheduled_for {canonical_utc(stored.scheduled_for)} "
            f"!= {canonical_utc(scheduled_for)}"
        )
    if stored.config_identity != config_identity:
        # The text itself is not logged: it is the job's configuration, and
        # S17 keeps configuration out of diagnostics. Its length and hash
        # prefix are enough to tell two rows apart in an incident.
        differences.append("config_identity differs")
    if differences:
        raise ClaimIdentityMismatch(
            f"scheduled_jobs row {stored.scheduled_job_id} carries logical_job_key "
            f"{stored.logical_job_key} but describes a different job: "
            + "; ".join(differences)
        )


def create_next_attempt(
    session: Session,
    scheduled_job: ScheduledJob,
    *,
    correlation_id: str,
    started_at: datetime,
    lock: LockHandle,
) -> JobAttempt:
    """Insert the next ``RUNNING`` attempt for this job and return it.

    The number is allocated here, never chosen by the caller. An attempt number
    is a position in this job's history, and a caller that could pick one could
    overwrite history or leave a hole in it; there is no legitimate reason to
    want a particular value.

    **Allocation is `MAX(attempt) + 1` under the caller's job lock.** That is
    only correct because something serialises it, which is precisely what the
    lock is for - the same lock this job's claim was made under, checked here
    against this job's key. The unique constraint on
    ``(scheduled_job_fk, attempt)`` is the backstop: if two allocators ever do
    run concurrently, the second fails loudly with an integrity error rather
    than silently producing a duplicate. It is a backstop and not the
    mechanism, and it is deliberately not caught and retried here - a
    concurrent allocation means the lock discipline was broken, and quietly
    papering over that would hide the real defect.

    The row is always inserted ``RUNNING`` with no ``finished_at`` and no
    ``error_class``; Step 2's ORM guard and PostgreSQL trigger both refuse
    anything else, so a terminal state is reached by closing this row, never by
    creating one.

    **Numbering**: 1-based, increasing per parent, unique per parent, and not
    globally unique. A rolled-back allocation commits nothing, so it leaves no
    gap; but this contract does **not** promise a mathematically gapless
    history, because nothing in the schema enforces one and a future path that
    commits an attempt and later excludes it would create a real gap.

    Nothing here commits.
    """
    if lock is None or lock.logical_job_key != scheduled_job.logical_job_key:
        raise LockNotHeldError(
            "allocating an attempt requires the lock for this job: job "
            f"{scheduled_job.logical_job_key!r}, lock "
            f"{None if lock is None else lock.logical_job_key!r}"
        )

    highest = session.execute(
        select(func.coalesce(func.max(JobAttempt.attempt), 0)).where(
            JobAttempt.scheduled_job_fk == scheduled_job.id
        )
    ).scalar_one()
    attempt = int(highest) + 1

    row = JobAttempt(
        job_attempt_id=str(uuid.uuid4()),
        scheduled_job_fk=scheduled_job.id,
        attempt=attempt,
        status=JobAttemptStatus.RUNNING,
        correlation_id=correlation_id,
        started_at=started_at,
    )
    session.add(row)
    session.flush()

    logger.debug(
        "claim.attempt_started",
        logical_job_key=scheduled_job.logical_job_key,
        scheduled_job_id=scheduled_job.scheduled_job_id,
        attempt=attempt,
        correlation_id=correlation_id,
    )
    return row
