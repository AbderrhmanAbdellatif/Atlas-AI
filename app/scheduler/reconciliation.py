"""Close abandoned attempts, never execute or retry their work (Step 7).

Age nominates a candidate; it is not proof of abandonment. A fresh Step 3
job_lock must be available, and PostgreSQL must confirm ownership on the same
session that performs the short closing transaction. Session death therefore
cannot leave a separate persistence session free to close without ownership.

There is no boot hook or service here. A future orchestrator calls this API.
SQLite discovery is useful, but automatic closure requires PostgreSQL: the
explicit SQLite lock fallback proves no liveness, even within one process.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import Connection, Engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.base import utcnow
from app.database.models import JobAttempt, JobAttemptStatus, JobErrorClass, ScheduledJob
from app.observability import get_logger
from app.scheduler.locks import BACKEND_POSTGRESQL, LockHandle, UnsupportedLockBackend, job_lock
from app.scheduler.runner import JobContext, _cleanup_terminal_session, close_attempt

logger = get_logger(__name__)


@dataclass(frozen=True)
class AttemptLease:
    """Operator configuration, not a production duration chosen in code."""

    seconds: int
    longest_expected_job_seconds: int

    def __post_init__(self) -> None:
        if any(type(v) is not int or v <= 0 for v in (
            self.seconds, self.longest_expected_job_seconds,
        )):
            raise ValueError("lease and expected duration must be positive integer seconds")
        if self.seconds <= self.longest_expected_job_seconds:
            raise ValueError("attempt lease must exceed the longest expected job")
        try:
            timedelta(seconds=self.seconds)
        except OverflowError:
            raise ValueError("attempt lease exceeds the supported duration") from None

    @classmethod
    def from_settings(cls, settings: Settings) -> AttemptLease:
        return cls(settings.scheduler_attempt_lease_seconds,
                   settings.scheduler_longest_expected_job_seconds)

    def cutoff(self, as_of: datetime) -> datetime:
        try:
            return _instant(as_of) - timedelta(seconds=self.seconds)
        except OverflowError:
            raise ValueError("attempt lease extends before the supported calendar") from None


def _instant(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("reconciliation requires an aware timestamp")
    return value.astimezone(UTC)


def _positive_id(value: int, *, zero: bool = False) -> None:
    if type(value) is not int or value < (0 if zero else 1):
        raise ValueError("reconciliation identifiers and limits must be positive integers")


class ReconciliationOutcome(StrEnum):
    RECONCILED = "reconciled"
    LOCK_NOT_ACQUIRED = "lock_not_acquired"
    ALREADY_TERMINAL = "already_terminal"
    NOT_ELIGIBLE = "not_eligible"
    NOT_FOUND = "not_found"
    ROW_BUSY = "row_busy"


class ReconciliationFailed(RuntimeError):
    """No success is claimed. Read the durable row to resolve a commit ambiguity."""


class ReconciliationOwnershipLost(ReconciliationFailed):
    """The server did not confirm the lock on the closing session."""


@dataclass(frozen=True)
class ReconciliationCandidate:
    attempt_id: int
    job_attempt_id: str
    logical_job_key: str
    scheduled_job_id: str
    job_type: str
    scheduled_for: datetime
    attempt: int
    correlation_id: str
    started_at: datetime
    status: str

    def context(self) -> JobContext:
        # No config, detail or payload is loaded into a candidate or diagnostic.
        return JobContext(self.job_type, self.scheduled_for, self.logical_job_key,
                          self.scheduled_job_id, self.attempt, self.correlation_id)


@dataclass(frozen=True)
class ReconciliationResult:
    attempt_id: int
    outcome: ReconciliationOutcome


def _candidate_query():
    return select(
        JobAttempt.id.label("attempt_id"), JobAttempt.job_attempt_id,
        ScheduledJob.logical_job_key, ScheduledJob.scheduled_job_id,
        ScheduledJob.job_type, ScheduledJob.scheduled_for, JobAttempt.attempt,
        JobAttempt.correlation_id, JobAttempt.started_at, JobAttempt.status,
    ).join(ScheduledJob, ScheduledJob.id == JobAttempt.scheduled_job_fk)


def _read(engine: Engine, statement, as_of: datetime) -> tuple[ReconciliationCandidate, ...]:
    session = Session(engine)
    connection = None
    context = JobContext("reconciliation", as_of, "", "", 0, "")
    try:
        connection = session.connection()
        return tuple(ReconciliationCandidate(**row)
                     for row in session.execute(statement).mappings())
    finally:
        _cleanup_terminal_session(session, connection, context, abort=True)


def discover_candidates(
    *, engine: Engine, lease: AttemptLease, as_of: datetime,
    after_id: int = 0, limit: int = 100,
) -> tuple[ReconciliationCandidate, ...]:
    """One read-only page; age is strictly greater than the configured lease.

    Ascending id and after_id permit progress past active old attempts. Pass
    the last returned id for the next page; an empty page ends a sweep. The
    caller holds no session or transaction after this function returns.
    """
    _positive_id(after_id, zero=True)
    _positive_id(limit)
    cutoff = lease.cutoff(as_of)
    statement = _candidate_query().where(
        JobAttempt.status == JobAttemptStatus.RUNNING,
        JobAttempt.started_at < cutoff, JobAttempt.id > after_id,
    ).order_by(JobAttempt.id).limit(limit)
    return _read(engine, statement, _instant(as_of))


def _eligibility(status: str, started_at: datetime, cutoff: datetime):
    if status != JobAttemptStatus.RUNNING:
        return ReconciliationOutcome.ALREADY_TERMINAL
    if started_at >= cutoff:
        return ReconciliationOutcome.NOT_ELIGIBLE
    return None


def _require_ownership(handle: LockHandle, connection: Connection) -> None:
    if (handle.backend != BACKEND_POSTGRESQL or not handle.exclusion_guaranteed
            or handle.connection is not connection or connection.closed or connection.invalidated):
        raise ReconciliationOwnershipLost("a live PostgreSQL job lock is required")
    # Read ownership; never acquire/release a second lock or trust cached handle state.
    key = handle.lock_key & ((1 << 64) - 1)
    held = connection.scalar(text(
        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory' "
        "AND pid=pg_backend_pid() AND granted AND objsubid=1 "
        "AND database=(SELECT oid FROM pg_database WHERE datname=current_database()) "
        "AND classid=:high AND objid=:low)"
    ), {"high": key >> 32, "low": key & 0xFFFFFFFF})
    if not held:
        raise ReconciliationOwnershipLost("PostgreSQL no longer confirms job-lock ownership")


def _close_under_lock(
    handle: LockHandle, candidate: ReconciliationCandidate, cutoff: datetime, as_of: datetime,
    session_factory: Callable[[Connection], Session],
) -> ReconciliationOutcome:
    connection = handle.connection
    if connection is None or connection.closed or connection.invalidated:
        raise ReconciliationOwnershipLost("the job-lock session is unavailable")
    session = None
    body_error = None
    try:
        # End SQLAlchemy's AUTOCOMMIT bookkeeping, not the session-level lock.
        connection.rollback()
        connection.execution_options(isolation_level="READ COMMITTED")
        session = session_factory(connection)
        if session.get_bind(mapper=JobAttempt) is not connection:
            raise ReconciliationFailed("reconciliation session must use the lock connection")
        _require_ownership(handle, session.connection(bind_arguments={"mapper": JobAttempt}))
        row = session.scalar(select(JobAttempt).where(
            JobAttempt.id == candidate.attempt_id,
        ).with_for_update(nowait=True))
        if row is None:
            return ReconciliationOutcome.NOT_FOUND
        outcome = _eligibility(row.status, row.started_at, cutoff)
        if outcome is not None:
            return outcome
        close_attempt(session, row, status=JobAttemptStatus.FAILED, finished_at=as_of,
                      error_class=JobErrorClass.INTERRUPTED, detail=None)
        session.commit()
        return ReconciliationOutcome.RECONCILED
    except DBAPIError as error:
        body_error = error
        if getattr(error.orig, "sqlstate", None) == "55P03":
            return ReconciliationOutcome.ROW_BUSY
        raise ReconciliationFailed(
            "reconciliation transaction failed; inspect durable state") from error
    except BaseException as error:
        body_error = error
        if isinstance(error, (ReconciliationFailed, KeyboardInterrupt, SystemExit)):
            raise
        raise ReconciliationFailed("reconciliation did not confirm a close") from error
    finally:
        if session is not None:
            _cleanup_terminal_session(session, connection, candidate.context(),
                                      abort=True, keep_connection=True)
        # Step 3 owns release and pool return. Restore its connection mode only
        # when cleanup actually left a usable, transaction-free connection.
        if not connection.closed and not connection.invalidated:
            try:
                connection.rollback()
                connection.execution_options(isolation_level="AUTOCOMMIT")
            except BaseException as error:
                connection.invalidate()
                if body_error is None:
                    raise
                body_error.add_note("reconciliation: connection reset also failed ("
                                    + type(error).__name__ + ")")


def reconcile_attempt(
    *, engine: Engine, attempt_id: int, lease: AttemptLease, as_of: datetime | None = None,
    session_factory: Callable[[Connection], Session] = Session,
) -> ReconciliationResult:
    """Inspect -> fresh job lock -> re-read/close/commit -> release, once.

    session_factory is a trusted composition/test hook; it must bind the supplied
    Connection. No work callable, existing LockHandle, payload or detail is accepted.
    A failed/ambiguous commit raises; it never claims a close or allocates a retry.
    """
    _positive_id(attempt_id)
    when = _instant(utcnow() if as_of is None else as_of)
    cutoff = lease.cutoff(when)
    if engine.dialect.name != BACKEND_POSTGRESQL:
        raise UnsupportedLockBackend("reconciliation needs PostgreSQL ownership evidence")
    rows = _read(engine, _candidate_query().where(JobAttempt.id == attempt_id), when)
    if not rows:
        return ReconciliationResult(attempt_id, ReconciliationOutcome.NOT_FOUND)
    candidate = rows[0]
    outcome = _eligibility(candidate.status, candidate.started_at, cutoff)
    if outcome is None:
        with job_lock(engine, candidate.logical_job_key) as handle:
            if handle is None:
                outcome = ReconciliationOutcome.LOCK_NOT_ACQUIRED
            else:
                outcome = _close_under_lock(handle, candidate, cutoff, when, session_factory)
    logger.info("reconciliation.attempt", logical_job_key=candidate.logical_job_key,
                correlation_id=candidate.correlation_id, status=outcome.value)
    return ReconciliationResult(attempt_id, outcome)


def reconcile_stale_attempts(
    *, engine: Engine, lease: AttemptLease, as_of: datetime | None = None,
    after_id: int = 0, limit: int = 100,
) -> tuple[ReconciliationResult, ...]:
    """One bounded page, no timer/retry loop. Continue after the last result id."""
    if engine.dialect.name != BACKEND_POSTGRESQL:
        raise UnsupportedLockBackend("reconciliation needs PostgreSQL ownership evidence")
    when = _instant(utcnow() if as_of is None else as_of)
    candidates = discover_candidates(engine=engine, lease=lease, as_of=when,
                                     after_id=after_id, limit=limit)
    return tuple(reconcile_attempt(engine=engine, attempt_id=c.attempt_id,
                                  lease=lease, as_of=when) for c in candidates)
