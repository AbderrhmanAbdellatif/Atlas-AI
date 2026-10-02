"""The runner lifecycle (Phase 6, step 5).

One function that orders the primitives the earlier steps built, and a narrow
helper that closes an attempt. It runs no real job: the work is supplied as a
callable, so the lifecycle can be proved before any collection, research or
report job exists.

The shape is docs/phase-6.md S9.3, and the reason for it is the transaction
boundary:

```
acquire lock  (dedicated connection, held for the whole lifecycle)
  |- BEGIN  claim + allocate RUNNING  COMMIT      <- short
  |- run the work                                 <- NO transaction open
  |- BEGIN  close the attempt once    COMMIT      <- short
  |- release
```

**The claim is committed before the work starts.** That ordering is the whole
point: a crash during the work then leaves a durable `RUNNING` row saying the
work began, rather than leaving no trace of it. Step 5 does not reconcile that
row - closing a stale `RUNNING` attempt is step 7 - so it is deliberately left
visible.

**No transaction spans the work.** The claim session is committed and closed
before the callback is invoked, and a second session is opened afterwards to
close the attempt. Work can take minutes; a transaction held across it pins a
connection and blocks vacuum, which is the same objection S9.2 raised against
transaction-scoped locks.

**The lock is held across all of it**, including the work, because it is what
stops a second runner executing the same job. The runner owns it here (unlike
the claim layer, which requires the caller to hold it) because the runner *is*
the caller: it acquires once, passes the handle down, and releases on the way
out.

Nothing in this module places an order, authenticates to an exchange, or
touches money. It starts a callable and records what happened.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol

from sqlalchemy import Connection, Engine
from sqlalchemy.orm import Session

from app.database.base import utcnow
from app.database.identity import canonical_config_identity
from app.database.identity import logical_job_key as derive_logical_job_key
from app.database.models import JobAttempt, JobAttemptStatus, JobErrorClass, JobType
from app.observability import get_logger
from app.redaction import redact_value, to_safe_json_value
from app.scheduler.claims import ClaimOutcome, claim_scheduled_job, create_next_attempt
from app.scheduler.locks import job_lock

logger = get_logger(__name__)

class RunnerError(RuntimeError):
    """Base class for the ways the runner refuses to proceed."""


class AttemptNotClosed(RunnerError):
    """The attempt could not be recorded as finished.

    Raised rather than reported, because a caller told "this failed" when the
    failure was never written would act on a record that does not exist. If a
    callback error caused it, that error is preserved as ``__cause__``.
    """


class DurableDetailError(RunnerError):
    """A callback asked to store something the durable detail schema forbids.

    Internal validation signal: the sanitizing writer drops the field and
    emits only safe diagnostics, preserving the actual work outcome.
    """


class ResultContractError(RunnerError):
    """A result reached persistence in a state the contract does not define."""


#: The **complete** set of fields an attempt's ``detail`` may carry, with the
#: exact type each must be.
#:
#: An allow-list, not a deny-list, and that distinction is the whole point.
#: Generic redaction asks "does this key *look* sensitive?", which a field
#: named ``report_payload`` or ``config`` passes effortlessly - they are not
#: credentials, they are simply things that must not be in an append-only
#: audit table. A key-count cap does not help either: one key is enough to
#: carry a whole report body.
#:
#: So the question is inverted. Nothing is stored unless it is named here, and
#: every name here is a small, bounded, diagnostic fact - a count, a duration,
#: a flag, or an identifier pointing at a row that holds the real data
#: somewhere it can be corrected and deleted. `job_attempts` cannot be
#: corrected or deleted, which is precisely why so little belongs in it.
DURABLE_DETAIL_FIELDS: dict[str, type | tuple[type, ...]] = {
    # What happened
    "error_type": str,        # an exception class name, written by the runner
    "partial": bool,          # S10.2 - a gap stays a gap, and says so
    "attempted": int,
    # How much, and how long
    "rows": int,
    "candles": int,
    "markets": int,
    "duration_ms": int,
    # Pointers at rows that hold the actual data
    "collection_run_id": str,
    "experiment_id": str,
    "evaluation_id": str,
    "report_id": str,
    "report_hash": str,
    "report_kind": str,
    # The window the work covered, as canonical text
    "window_start": str,
    "window_end": str,
    "timeframe": str,
    "symbols": list,
}

#: A stored string is an identifier or a short code, never prose and never a
#: body. 128 characters is longer than any identifier this project mints and
#: far shorter than anything worth exfiltrating.
MAX_DETAIL_TEXT = 128
#: `symbols` is the one list, and it is a market list, not a payload.
MAX_DETAIL_ITEMS = 32
#: Counts are counts. A negative one is a bug, and an enormous one is a smell.
MAX_DETAIL_INT = 2**53

# A field name is untrusted content too. Never stringify an unknown key.
_SAFE_DETAIL_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}", re.ASCII)
_UNSAFE_DETAIL_NAME = "<unsafe-field>"


def _check_scalar(name: str, value: Any, expected: type) -> Any:
    if expected is bool:
        # Before int: bool is a subclass of int, so `isinstance(True, int)` is
        # True and a lenient check would let a flag through as a count.
        if not isinstance(value, bool):
            raise DurableDetailError(f"detail[{name!r}] must be a bool")
        return value
    if expected is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise DurableDetailError(f"detail[{name!r}] must be an int")
        if value < 0 or value > MAX_DETAIL_INT:
            raise DurableDetailError(
                f"detail[{name!r}] must be a non-negative count below {MAX_DETAIL_INT}"
            )
        return value
    if expected is str:
        if not isinstance(value, str):
            raise DurableDetailError(f"detail[{name!r}] must be a string")
        if len(value) > MAX_DETAIL_TEXT:
            raise DurableDetailError(
                f"detail[{name!r}] is {len(value)} characters; at most "
                f"{MAX_DETAIL_TEXT} are stored, because this field holds an "
                "identifier or a code and never a body"
            )
        return value
    raise DurableDetailError(f"detail[{name!r}] has no validator")  # pragma: no cover


def sanitize_durable_detail(
    detail: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Keep only what the schema names and accepts. Return what was dropped.

    **Dropped, not rejected.** Both were permitted; dropping is the one that
    cannot make a schema mistake worse than the mistake. Rejecting would turn a
    caller's bad diagnostic into a failed - or worse, an unclosable - attempt,
    so a job that actually succeeded would be recorded as having failed because
    its *logging* was wrong. The work's outcome is the important fact; the
    diagnostic is the optional one, and the optional one gives way.

    Diagnostics contain only bounded ASCII identifiers. Unsafe names become
    a fixed placeholder, counted rather than emitted by ``safe_detail``.

    Order is the specified one. **Allow-list first**, then type and shape.
    Redacting first would mean deciding whether a forbidden field's contents
    *look* dangerous, when the answer is that the field should not be there at
    all - which is exactly how a field called ``report_payload`` used to pass
    every check, because it is not a credential.

    Nested structures are never kept. A schema that permitted nesting would
    have to decide how deep is too deep, and every such limit is one a payload
    can be shaped to fit.
    """
    if detail is None:
        return None, []
    if not isinstance(detail, dict):
        return None, [f"<{type(detail).__name__}>"]

    cleaned: dict[str, Any] = {}
    dropped: list[str] = []
    for name, value in detail.items():
        if type(name) is not str or _SAFE_DETAIL_NAME.fullmatch(name) is None:
            dropped.append(_UNSAFE_DETAIL_NAME)
            continue
        if name not in DURABLE_DETAIL_FIELDS:
            dropped.append(name)
            continue
        expected = DURABLE_DETAIL_FIELDS[name]
        try:
            if expected is list:
                if not isinstance(value, list) or len(value) > MAX_DETAIL_ITEMS:
                    raise DurableDetailError(name)
                cleaned[name] = [
                    _check_scalar(f"{name}[]", item, str) for item in value
                ]
            else:
                cleaned[name] = _check_scalar(name, value, expected)
        except DurableDetailError:
            dropped.append(name)
    return (cleaned or None), sorted(dropped)


class JobFailure(Exception):
    """Raised by a callback to fail its attempt with a chosen classification.

    The alternative - inferring a class from the exception type - would be
    guesswork, and S10's vocabulary is about *what went wrong for the system*,
    not about which Python exception happened to surface.
    """

    def __init__(
        self, error_class: JobErrorClass, *, detail: dict[str, Any] | None = None
    ) -> None:
        super().__init__(f"job failed: {JobErrorClass(error_class).value}")
        self.error_class = JobErrorClass(error_class)
        self.detail = detail


class RunOutcome(StrEnum):
    """What the lifecycle did. Distinct from the attempt's stored status.

    ``NOT_RUN`` has no stored status at all, which is the point of having a
    separate vocabulary: nothing was claimed, allocated or executed.
    """

    SUCCEEDED = "succeeded"
    SKIPPED = "skipped"
    FAILED = "failed"
    NOT_RUN = "not_run"


@dataclass(frozen=True)
class JobContext:
    """What the work is told about itself.

    Deliberately identifiers plus the configuration the job needs to do its
    work. The runner never logs ``config``; a callback that does so is
    logging its own configuration, which S16 forbids.
    """

    job_type: str
    scheduled_for: datetime
    logical_job_key: str
    scheduled_job_id: str
    attempt: int
    correlation_id: str
    config: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class JobResult:
    """What a callback returns when it finishes without raising.

    Only the two non-failure terminal states are constructible here.
    ``FAILED`` is not something a callback *returns*; it is what happens when
    one raises, which keeps "it went wrong" from being an easy default.
    """

    status: JobAttemptStatus
    error_class: JobErrorClass | None = None
    detail: dict[str, Any] | None = None
    report_id: str | None = None

    #: The only statuses a *returned* result may carry. `FAILED` is absent
    #: deliberately - see the class docstring - and `RUNNING` is not an
    #: outcome at all.
    RETURNABLE = (JobAttemptStatus.SUCCEEDED, JobAttemptStatus.SKIPPED)

    def __post_init__(self) -> None:
        """Reject a status the contract has no mapping for, at construction.

        Checked here rather than at persistence because the failure this
        prevents is silent: a ``FAILED`` result used to be stored as ``FAILED``
        while the returned ``RunReport`` said ``SKIPPED``, so the caller and
        the audit disagreed and neither looked wrong on its own (P6S5-02).

        Deliberately *not* checked here: whether ``error_class`` is a member of
        the vocabulary. That belongs to persistence, where the ORM validator
        and the CHECK constraint already own it - and where a rejection leaves
        the attempt durably ``RUNNING`` rather than pretending the run never
        produced a result.
        """
        status = JobAttemptStatus(self.status)
        if status not in JobResult.RETURNABLE:
            raise ValueError(
                f"a callback may not return {status.value}; a JobResult carries "
                f"{[s.value for s in JobResult.RETURNABLE]}. A failure is raised, "
                "not returned - see JobFailure"
            )
        object.__setattr__(self, "status", status)

    @classmethod
    def succeeded(
        cls, *, detail: dict[str, Any] | None = None, report_id: str | None = None
    ) -> JobResult:
        return cls(
            status=JobAttemptStatus.SUCCEEDED, detail=detail, report_id=report_id
        )

    @classmethod
    def skipped(
        cls, error_class: JobErrorClass, *, detail: dict[str, Any] | None = None
    ) -> JobResult:
        """A skip must say why. S12 keeps skips observable, not silent.

        The schema agrees: a ``SKIPPED`` row without an ``error_class`` is
        refused by a CHECK constraint, so an unexplained skip is not storable.
        """
        return cls(
            status=JobAttemptStatus.SKIPPED,
            error_class=JobErrorClass(error_class),
            detail=detail,
        )


class JobCallable(Protocol):
    """The work. Returns a :class:`JobResult`, or raises to fail the attempt."""

    def __call__(self, context: JobContext) -> JobResult: ...


@dataclass(frozen=True)
class RunReport:
    """What the lifecycle did, for a caller that is not going to read the rows."""

    outcome: RunOutcome
    logical_job_key: str
    correlation_id: str
    scheduled_job_id: str | None = None
    attempt: int | None = None
    claim_outcome: ClaimOutcome | None = None
    error_class: str | None = None

    @property
    def ran(self) -> bool:
        """True when an attempt was allocated and executed."""
        return self.outcome is not RunOutcome.NOT_RUN


def safe_detail(detail: dict[str, Any] | None) -> dict[str, Any] | None:
    """The only way structured detail reaches an attempt row.

    S16 says the schema cannot prove what is in a JSON column, so the writer
    must. Four steps, in this order:

    1. **allow-list** - only the fields in :data:`DURABLE_DETAIL_FIELDS`;
    2. **type and shape** - each field's declared type, bounded, unnested;
    3. **redaction** - ``redact_value`` over what survived, in case a
       legitimate field was handed a credential;
    4. **JSON-safety** - ``to_safe_json_value``, so a stray object cannot fail
       the flush *after* the work already ran.

    Steps 3 and 4 are belt and braces. Step 1 is the one that matters: the
    previous version had only 3 and 4, and a field called ``report_payload``
    passes every redaction check ever written - it is not a credential, it is
    simply a thing that must never be in an append-only table.

    Not configurable. A caller that could opt out would, on the day it was
    inconvenient.
    """
    validated, dropped = sanitize_durable_detail(detail)
    if dropped:
        safe_names = [name for name in dropped if _SAFE_DETAIL_NAME.fullmatch(name)]
        logger.warning(
            "runner.detail_fields_dropped",
            dropped_fields=safe_names,
            unsafe_dropped_field_count=len(dropped) - len(safe_names),
        )
    if validated is None:
        return None
    cleaned = to_safe_json_value(redact_value(validated))
    if not isinstance(cleaned, dict):  # pragma: no cover - redaction keeps shape
        raise DurableDetailError("detail did not survive redaction as a mapping")
    return cleaned


def close_attempt(
    session: Session,
    attempt: JobAttempt,
    *,
    status: JobAttemptStatus,
    finished_at: datetime,
    error_class: JobErrorClass | str | None = None,
    detail: dict[str, Any] | None = None,
    report_id: str | None = None,
) -> JobAttempt:
    """Record how an attempt ended. The one permitted UPDATE.

    Narrow on purpose: it writes the terminal fields of one row and nothing
    else. It does not touch ``scheduled_jobs`` - there is no column there to
    touch (S8.2) - and it never allocates another attempt, because a retry is
    a new row created by a later run, not something a close decides.

    **The rules are not re-implemented here.** "Only a `RUNNING` attempt may
    be closed", "exactly once", "terminal is final" and "the identity cannot
    move" are Step 2's, enforced by ``_reject_invalid_close`` in the ORM and
    by ``atlas_reject_settled_attempt()`` on the server. Re-checking them in
    this function would create a second statement of the same rule, free to
    drift from the first. What is checked here is only what Step 2 cannot see:
    that the status being written is terminal at all.

    Nothing is committed. The caller owns the transaction.
    """
    terminal = JobAttemptStatus(status)
    if terminal.value not in JobAttemptStatus.terminal():
        raise RunnerError(
            f"{terminal.value} is not a terminal state; an attempt is closed "
            f"into one of {list(JobAttemptStatus.terminal())}"
        )

    attempt.status = terminal
    attempt.finished_at = finished_at
    attempt.error_class = error_class
    attempt.detail = safe_detail(detail)
    if report_id is not None:
        attempt.report_id = report_id
    session.flush()
    return attempt


def _classify(exc: BaseException) -> tuple[JobErrorClass, dict[str, Any]]:
    """Turn a raised exception into a stored classification.

    The detail carries the exception's **type name only**. ``str(exc)`` is
    excluded on purpose: an arbitrary exception message is exactly the channel
    through which a connection string or a token reaches durable storage, and
    S16 rules it out. A reader who needs the message has the logs, which pass
    through redaction.
    """
    if isinstance(exc, JobFailure):
        return exc.error_class, {"error_type": type(exc).__name__}
    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
        # The same class boot reconciliation uses for a job that stopped
        # mid-flight (S10.7); the cause is the same, only the discovery differs.
        return JobErrorClass.INTERRUPTED, {"error_type": type(exc).__name__}
    return JobErrorClass.UNHANDLED_ERROR, {"error_type": type(exc).__name__}


def run_scheduled_job(
    *,
    engine: Engine,
    session_factory: Callable[[], Session],
    job_type: JobType | str,
    scheduled_for: datetime,
    config: dict[str, Any],
    work: JobCallable,
    correlation_id: str | None = None,
    now: Callable[[], datetime] = utcnow,
) -> RunReport:
    """Run one logical job through the whole S9.3 lifecycle, once.

    Returns a :class:`RunReport`. The outcomes, and why each is a *return*
    rather than an exception:

    ``NOT_RUN``
        The lock was contended, so another runner owns this job. **Nothing is
        written** - no `scheduled_jobs` row, no attempt, and *not* a `SKIPPED`
        attempt either. S9.3 and S10.6 describe a `SKIPPED` row with
        `lock_not_acquired` here, and that is not implementable: an attempt
        needs a parent, a parent needs a claim, and a claim needs the lock
        that was just refused. Writing one would also mean recording an
        execution that never started. See docs/phase-6.md S10.6.
    ``SUCCEEDED`` / ``SKIPPED``
        The callback returned a :class:`JobResult` saying so.
    ``FAILED``
        The callback raised an ``Exception``. A failed job is an ordinary
        outcome for a scheduler, so it is reported, not raised.

    **Exception precedence**, stated exactly:

    1. A callback ``Exception`` is recorded as ``FAILED`` and **returned**.
    2. A callback ``BaseException`` that is not an ``Exception`` -
       ``KeyboardInterrupt``, ``SystemExit`` - is recorded as ``FAILED`` with
       ``interrupted`` and then **re-raised**. Recording first means the
       attempt is not silently lost; re-raising means a shutdown that was
       asked for still happens. Converting one into a return value would stop
       an interpreter that is trying to exit.
    3. If *closing* the attempt fails, that failure propagates as
       :class:`AttemptNotClosed`, chained from the callback error when there
       was one. It is never swallowed: a caller told "FAILED was recorded"
       when nothing was written would trust a record that does not exist. The
       attempt is left ``RUNNING`` and durable for step 7 to reconcile.

    Retry is not implemented and not implied. A failure produces one closed
    attempt; whether anything runs again, and when, belongs to a later step.
    """
    resolved_type = JobType(job_type).value
    config_identity = canonical_config_identity(config)
    key = derive_logical_job_key(
        job_type=resolved_type,
        scheduled_for=scheduled_for,
        config_identity=config_identity,
    )
    correlation = correlation_id or str(uuid.uuid4())

    with job_lock(engine, key) as lock:
        if lock is None:
            logger.info(
                "runner.not_run",
                logical_job_key=key,
                job_type=resolved_type,
                correlation_id=correlation,
                error_class=JobErrorClass.LOCK_NOT_ACQUIRED.value,
            )
            return RunReport(
                outcome=RunOutcome.NOT_RUN,
                logical_job_key=key,
                correlation_id=correlation,
                error_class=JobErrorClass.LOCK_NOT_ACQUIRED.value,
            )

        context, attempt_id, claim_outcome = _claim_and_start(
            session_factory=session_factory,
            job_type=resolved_type,
            scheduled_for=scheduled_for,
            config=config,
            lock=lock,
            correlation_id=correlation,
            started_at=now(),
        )

        # Nothing of ours is open here. The claim session is committed and
        # closed; the only live connection is the lock's.
        failure: BaseException | None = None
        result: JobResult | None = None
        try:
            result = work(context)
            if not isinstance(result, JobResult):
                raise RunnerError(
                    "the work callable must return a JobResult, got "
                    f"{type(result).__name__}"
                )
        except BaseException as exc:  # noqa: BLE001 - recorded, then re-raised or reported
            failure = exc

        report = _record_outcome(
            session_factory=session_factory,
            attempt_id=attempt_id,
            context=context,
            claim_outcome=claim_outcome,
            result=result,
            failure=failure,
            finished_at=now(),
        )

        if failure is not None and not isinstance(failure, Exception):
            # Precedence rule 2: recorded first, then allowed to keep going.
            raise failure
        return report


def _claim_and_start(
    *,
    session_factory: Callable[[], Session],
    job_type: str,
    scheduled_for: datetime,
    config: dict[str, Any],
    lock: Any,
    correlation_id: str,
    started_at: datetime,
) -> tuple[JobContext, int, ClaimOutcome]:
    """Transaction one: claim the job and start an attempt, then commit.

    The context is built from values read *before* the commit, so the callback
    never holds an ORM object whose session has gone.
    """
    session = session_factory()
    try:
        claim = claim_scheduled_job(
            session,
            job_type=job_type,
            scheduled_for=scheduled_for,
            config=config,
            lock=lock,
        )
        if claim.scheduled_job is None:  # pragma: no cover - lock checked above
            raise RunnerError("claim returned no job while holding the lock")

        attempt = create_next_attempt(
            session,
            claim.scheduled_job,
            correlation_id=correlation_id,
            started_at=started_at,
            lock=lock,
        )
        context = JobContext(
            job_type=job_type,
            scheduled_for=scheduled_for,
            logical_job_key=claim.scheduled_job.logical_job_key,
            scheduled_job_id=claim.scheduled_job.scheduled_job_id,
            attempt=attempt.attempt,
            correlation_id=correlation_id,
            config=dict(config),
        )
        attempt_id = attempt.id
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()

    logger.info(
        "runner.attempt_started",
        logical_job_key=context.logical_job_key,
        scheduled_job_id=context.scheduled_job_id,
        job_type=job_type,
        attempt=context.attempt,
        correlation_id=correlation_id,
        claim_outcome=claim.outcome.value,
    )
    return context, attempt_id, claim.outcome


def _cleanup_terminal_session(
    session: Session,
    connection: Connection | None,
    context: JobContext,
    *,
    abort: bool,
    keep_connection: bool = False,
) -> None:
    """Finish cleanup without replacing the outcome or its primary error.

    A hook/subclass may raise *before* or *after* doing the real cleanup.
    An exception alone therefore proves neither safety nor a leak. Inspect
    the retained connection without checking out a new one. A closed
    connection and a session outside a transaction are conclusively safe;
    otherwise invalidate, bypassing a failed rollback/close implementation.
    No exception messages (including driver SQL/parameters) enter diagnostics.
    """
    def diagnostic(event: str, error: BaseException) -> None:
        logger.warning(
            event,
            logical_job_key=context.logical_job_key,
            correlation_id=context.correlation_id,
            error_type=type(error).__name__,
        )

    if abort:
        try:
            session.rollback()
        except BaseException as error:
            diagnostic("runner.rollback_failed", error)
    try:
        session.close()
    except BaseException as error:
        diagnostic("runner.session_close_failed", error)

    # Reconciliation binds its short transaction to the connection whose
    # advisory lock protects it. That outer owner, not this Session, closes
    # the connection. The runner's original, separately pooled path is unchanged.
    externally_owned_clean = (
        keep_connection and connection is not None and not connection.closed
        and not connection.invalidated and not connection.in_transaction()
    )
    if not session.in_transaction() and (
        connection is None or connection.closed or externally_owned_clean
    ):
        return

    # Session.invalidate closes its transaction with connection invalidation;
    # it does not call the possibly failed Session.close/rollback overrides.
    try:
        session.invalidate()
    except BaseException as error:
        diagnostic("runner.session_invalidate_failed", error)

    # Retain the Connection separately: a transaction-end hook can raise
    # after Session has detached its transaction but before returning it.
    if connection is not None and not connection.closed:
        try:
            if not connection.invalidated:
                connection.invalidate()
            connection.close()
        except BaseException as error:
            diagnostic("runner.connection_discard_failed", error)
    if session.in_transaction():
        try:
            Session.close(session)
        except BaseException as error:
            diagnostic("runner.session_reset_failed", error)


def _record_outcome(
    *,
    session_factory: Callable[[], Session],
    attempt_id: int,
    context: JobContext,
    claim_outcome: ClaimOutcome,
    result: JobResult | None,
    failure: BaseException | None,
    finished_at: datetime,
) -> RunReport:
    """Transaction two: close the attempt exactly once, then commit."""
    if failure is not None:
        status = JobAttemptStatus.FAILED
        error_class, detail = _classify(failure)
        report_id = None
        outcome = RunOutcome.FAILED
    else:
        assert result is not None  # noqa: S101 - narrowed by the caller
        status = JobAttemptStatus(result.status)
        error_class = result.error_class
        detail = result.detail
        report_id = result.report_id
        # Exhaustive on purpose. The previous `else` silently mapped every
        # unexpected status to SKIPPED, which is how a FAILED result came to
        # be reported as a skip (P6S5-02). An unmapped status is now an error,
        # not a default.
        if status is JobAttemptStatus.SUCCEEDED:
            outcome = RunOutcome.SUCCEEDED
        elif status is JobAttemptStatus.SKIPPED:
            outcome = RunOutcome.SKIPPED
        else:
            raise ResultContractError(
                f"no RunOutcome is defined for a returned status of "
                f"{status.value}; the contract maps SUCCEEDED and SKIPPED only"
            )

    # Everything that can fail while closing lives inside this boundary,
    # including `session_factory()` itself. It used to sit outside, so a
    # factory that raised - a pool exhausted, a server gone - escaped as its
    # own exception and bypassed the documented precedence entirely
    # (P6S5-03). Opening the session *is* part of persisting the terminal
    # state, so it is protected like the rest of it.
    session: Session | None = None
    connection: Connection | None = None
    try:
        session = session_factory()
        # Keep the actual terminal transaction connection for hard cleanup.
        # Never obtain a replacement connection while handling a failure.
        connection = session.connection(bind_arguments={"mapper": JobAttempt})
        attempt = session.get(JobAttempt, attempt_id)
        if attempt is None:  # pragma: no cover - committed moments earlier
            raise AttemptNotClosed(f"attempt {attempt_id} is no longer present")
        close_attempt(
            session,
            attempt,
            status=status,
            finished_at=finished_at,
            error_class=error_class,
            detail=detail,
            report_id=report_id,
        )
        session.commit()
    except BaseException as close_error:
        if session is not None:
            _cleanup_terminal_session(session, connection, context, abort=True)
        logger.warning(
            "runner.attempt_not_closed",
            logical_job_key=context.logical_job_key,
            scheduled_job_id=context.scheduled_job_id,
            attempt=context.attempt,
            correlation_id=context.correlation_id,
            # The type name only. An exception *message* from a driver
            # routinely contains the connection string that produced it.
            error_class=type(close_error).__name__,
        )
        # Precedence: AttemptNotClosed is primary, and the underlying cause is
        # kept - the work's error when the work failed, otherwise the
        # persistence failure itself. The other one is named by type in the
        # message so neither is lost and neither leaks.
        raise AttemptNotClosed(
            f"attempt {context.attempt} of {context.scheduled_job_id} could not be "
            f"closed ({type(close_error).__name__}); it remains RUNNING and durable"
        ) from (failure if failure is not None else close_error)
    else:
        _cleanup_terminal_session(session, connection, context, abort=False)

    logger.info(
        "runner.attempt_closed",
        logical_job_key=context.logical_job_key,
        scheduled_job_id=context.scheduled_job_id,
        job_type=context.job_type,
        attempt=context.attempt,
        correlation_id=context.correlation_id,
        claim_outcome=claim_outcome.value,
        error_class=None if error_class is None else JobErrorClass(error_class).value,
    )
    return RunReport(
        outcome=outcome,
        logical_job_key=context.logical_job_key,
        correlation_id=context.correlation_id,
        scheduled_job_id=context.scheduled_job_id,
        attempt=context.attempt,
        claim_outcome=claim_outcome,
        error_class=None if error_class is None else JobErrorClass(error_class).value,
    )
