"""The runner lifecycle: what it records, and what it refuses to record.

SQLite, so the *contract* is settled here — which terminal state each outcome
produces, that a skip must say why, that detail is redacted, that a second
close is refused. What SQLite cannot show is the part that only exists with
two runners and a real lock; that lives in
`tests/integration/test_scheduler_runner_postgres.py`.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.database.identity import canonical_config_identity
from app.database.identity import logical_job_key as derive_key
from app.database.models import (
    JobAttempt,
    JobAttemptStatus,
    JobErrorClass,
    JobType,
    ScheduledJob,
    SettledAttemptError,
)
from app.scheduler.claims import claim_scheduled_job, create_next_attempt
from app.scheduler.locks import BACKEND_POSTGRESQL, LockHandle, lock_key
from app.scheduler.runner import (
    AttemptNotClosed,
    JobContext,
    JobFailure,
    JobResult,
    RunnerError,
    RunOutcome,
    close_attempt,
    safe_detail,
)

FIRE = datetime(2026, 4, 1, 8, 0, tzinfo=UTC)
LATER = FIRE + timedelta(minutes=5)
CONFIG: dict[str, Any] = {"cadence": "hourly", "symbols": ["BTC/USDT"]}
KEY = derive_key(
    job_type=JobType.COLLECT_MARKET_DATA.value,
    scheduled_for=FIRE,
    config_identity=canonical_config_identity(CONFIG),
)
HANDLE = LockHandle(
    logical_job_key=KEY,
    lock_key=lock_key(KEY),
    connection=None,
    backend=BACKEND_POSTGRESQL,
    exclusion_guaranteed=True,
)


@pytest.fixture
def running_attempt(db_session: Session) -> Iterator[JobAttempt]:
    """A claimed job with one RUNNING attempt - the state a close acts on."""
    claim = claim_scheduled_job(
        db_session,
        job_type=JobType.COLLECT_MARKET_DATA,
        scheduled_for=FIRE,
        config=CONFIG,
        lock=HANDLE,
    )
    assert claim.scheduled_job is not None
    attempt = create_next_attempt(
        db_session,
        claim.scheduled_job,
        correlation_id="corr-1",
        started_at=FIRE,
        lock=HANDLE,
    )
    db_session.commit()
    yield attempt


# --- closing an attempt ----------------------------------------------------


def test_a_successful_close_records_the_terminal_state(
    db_session: Session, running_attempt: JobAttempt
) -> None:
    close_attempt(
        db_session,
        running_attempt,
        status=JobAttemptStatus.SUCCEEDED,
        finished_at=LATER,
        detail={"partial": False},
    )
    db_session.commit()

    stored = db_session.query(JobAttempt).one()
    assert stored.status == "SUCCEEDED"
    assert stored.finished_at == LATER
    assert stored.error_class is None
    assert stored.detail == {"partial": False}


def test_a_skip_is_terminal_and_must_say_why(
    db_session: Session, running_attempt: JobAttempt
) -> None:
    """§12: a skip is persisted and observable, not silent.

    And it is *terminal* - a skipped run does not leave the job half-done for
    something else to pick up, which is why nothing here allocates another
    attempt.
    """
    close_attempt(
        db_session,
        running_attempt,
        status=JobAttemptStatus.SKIPPED,
        finished_at=LATER,
        error_class=JobErrorClass.NO_QUALIFYING_EVIDENCE,
    )
    db_session.commit()

    stored = db_session.query(JobAttempt).one()
    assert stored.status == "SKIPPED"
    assert stored.error_class == "no_qualifying_evidence"
    assert db_session.query(JobAttempt).count() == 1


def test_a_failure_records_a_class(
    db_session: Session, running_attempt: JobAttempt
) -> None:
    close_attempt(
        db_session,
        running_attempt,
        status=JobAttemptStatus.FAILED,
        finished_at=LATER,
        error_class=JobErrorClass.UPSTREAM_UNAVAILABLE,
        detail={"error_type": "TimeoutError"},
    )
    db_session.commit()
    stored = db_session.query(JobAttempt).one()
    assert (stored.status, stored.error_class) == ("FAILED", "upstream_unavailable")


def test_closing_into_running_is_refused(
    db_session: Session, running_attempt: JobAttempt
) -> None:
    """The one rule this helper owns: a close ends an attempt."""
    with pytest.raises(RunnerError, match="not a terminal state"):
        close_attempt(
            db_session,
            running_attempt,
            status=JobAttemptStatus.RUNNING,
            finished_at=LATER,
        )


def test_a_second_close_is_refused_by_step_2(
    db_session: Session, running_attempt: JobAttempt
) -> None:
    """Not re-implemented here - Step 2's guard is the one that refuses it.

    Re-checking "already closed" in the runner would be a second statement of
    the same rule, free to drift from the first. This asserts the delegation
    works, not that the runner has its own copy.
    """
    close_attempt(
        db_session,
        running_attempt,
        status=JobAttemptStatus.SUCCEEDED,
        finished_at=LATER,
    )
    db_session.commit()

    with pytest.raises(SettledAttemptError, match="already closed"):
        close_attempt(
            db_session,
            running_attempt,
            status=JobAttemptStatus.FAILED,
            finished_at=LATER,
            error_class=JobErrorClass.INTERRUPTED,
        )
    db_session.rollback()


def test_closing_never_touches_the_parent(
    db_session: Session, running_attempt: JobAttempt
) -> None:
    before = db_session.query(ScheduledJob).one()
    identity = (before.scheduled_job_id, before.created_at, before.logical_job_key)

    close_attempt(
        db_session,
        running_attempt,
        status=JobAttemptStatus.SUCCEEDED,
        finished_at=LATER,
    )
    db_session.commit()

    after = db_session.query(ScheduledJob).one()
    assert (after.scheduled_job_id, after.created_at, after.logical_job_key) == identity


def test_closing_allocates_no_further_attempt(
    db_session: Session, running_attempt: JobAttempt
) -> None:
    """A retry is a new row created by a later run, never by a close."""
    close_attempt(
        db_session,
        running_attempt,
        status=JobAttemptStatus.FAILED,
        finished_at=LATER,
        error_class=JobErrorClass.UPSTREAM_UNAVAILABLE,
    )
    db_session.commit()
    assert db_session.query(JobAttempt).count() == 1


# --- detail is redacted, not merely stored --------------------------------


def test_a_secret_under_a_sensitive_key_never_reaches_the_row() -> None:
    """§16 says the schema cannot prove this, so the writer must.

    The exact channel this closes: a job puts its whole context into `detail`
    "for debugging", and an access token lands in an append-only audit table
    that nothing is allowed to delete from.
    """
    cleaned = safe_detail(
        {
            "token": "SYNTHETIC-SECRET-VALUE",
            "api_key": "SYNTHETIC-KEY",
            "password": "SYNTHETIC",
            "rows": 14,
        }
    )
    assert cleaned is not None
    assert "SYNTHETIC-SECRET-VALUE" not in str(cleaned)
    assert "SYNTHETIC-KEY" not in str(cleaned)
    assert cleaned["rows"] == 14


def test_a_database_url_with_a_credential_is_redacted() -> None:
    cleaned = safe_detail({"source": "postgresql://user:hunter2@host:5432/db"})
    assert cleaned is not None
    assert "hunter2" not in str(cleaned)


def test_detail_is_reduced_to_values_json_can_hold() -> None:
    """A stray object must not fail the flush *after* the work already ran."""

    class Opaque:
        def __repr__(self) -> str:
            return "<opaque>"

    cleaned = safe_detail({"thing": Opaque(), "when": FIRE})
    assert cleaned is not None
    import json

    json.dumps(cleaned)  # must not raise


def test_an_oversized_detail_is_refused() -> None:
    """A diagnostic, not a payload."""
    with pytest.raises(RunnerError, match="at most"):
        safe_detail({f"k{i}": i for i in range(64)})


def test_detail_stays_none_when_there_is_nothing_to_say() -> None:
    assert safe_detail(None) is None


def test_the_stored_detail_is_the_redacted_one(
    db_session: Session, running_attempt: JobAttempt
) -> None:
    """End to end: redaction is not optional on the way into the row."""
    close_attempt(
        db_session,
        running_attempt,
        status=JobAttemptStatus.SUCCEEDED,
        finished_at=LATER,
        detail={"token": "SYNTHETIC-SECRET-VALUE", "rows": 3},
    )
    db_session.commit()
    stored = db_session.query(JobAttempt).one()
    assert "SYNTHETIC-SECRET-VALUE" not in str(stored.detail)
    assert stored.detail["rows"] == 3


# --- the result type -------------------------------------------------------


def test_a_skip_cannot_be_constructed_without_a_reason() -> None:
    """The schema refuses an unexplained skip; so does the constructor."""
    with pytest.raises((TypeError, ValueError)):
        JobResult.skipped()  # type: ignore[call-arg]


def test_success_carries_no_error_class() -> None:
    result = JobResult.succeeded(detail={"rows": 1})
    assert result.status is JobAttemptStatus.SUCCEEDED
    assert result.error_class is None


def test_failed_is_not_constructible_as_a_return_value() -> None:
    """FAILED is what happens when a callback raises, not what it returns.

    Making it returnable would make "it went wrong" an easy default, and the
    classification would drift towards whatever was convenient.
    """
    assert not hasattr(JobResult, "failed")


def test_a_job_failure_carries_its_classification() -> None:
    failure = JobFailure(JobErrorClass.UPSTREAM_UNAVAILABLE, detail={"attempts": 3})
    assert failure.error_class is JobErrorClass.UPSTREAM_UNAVAILABLE
    assert failure.detail == {"attempts": 3}


def test_the_run_report_distinguishes_not_run_from_every_other_outcome() -> None:
    from app.scheduler.runner import RunReport

    not_run = RunReport(
        outcome=RunOutcome.NOT_RUN, logical_job_key=KEY, correlation_id="c"
    )
    assert not not_run.ran
    assert not_run.attempt is None
    assert not_run.scheduled_job_id is None

    ran = RunReport(
        outcome=RunOutcome.SKIPPED,
        logical_job_key=KEY,
        correlation_id="c",
        attempt=1,
        scheduled_job_id="job",
    )
    assert ran.ran


# --- scope: step 5 stops before the things that come after ----------------


def test_the_runner_implements_no_retry_no_reconciliation_no_schedule() -> None:
    """Asserted on the parse tree, because scope creep is invisible at runtime."""
    import ast
    from pathlib import Path

    tree = ast.parse(Path("app/scheduler/runner.py").read_text(encoding="utf-8"))
    names = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }
    # "schedule" is deliberately absent from this list: the module's whole job
    # is running a *scheduled* job, so matching on it would flag
    # `run_scheduled_job` itself. What must not appear is the machinery of the
    # later steps - deciding when to run, whether to run again, or what to do
    # with the result.
    forbidden = {"retry", "backoff", "reconcile", "cron", "trigger", "deliver",
                 "formatter", "format_report", "health", "telegram"}
    assert not {n for n in names if any(w in n.lower() for w in forbidden)}, names

    imports = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert not any(
        bad in module
        for module in imports
        for bad in ("apscheduler", "httpx", "telegram", "aiohttp", "requests")
    ), imports


def test_the_runner_allocates_exactly_one_attempt_per_run() -> None:
    """One `create_next_attempt` call site, so a run cannot quietly retry."""
    import ast
    from pathlib import Path

    tree = ast.parse(Path("app/scheduler/runner.py").read_text(encoding="utf-8"))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "create_next_attempt"
    ]
    assert len(calls) == 1, f"{len(calls)} allocation sites"


def test_the_attempt_not_closed_error_is_distinct() -> None:
    """A persistence failure must be distinguishable from a job failure."""
    assert issubclass(AttemptNotClosed, RunnerError)
    assert not issubclass(AttemptNotClosed, JobFailure)


def test_the_job_context_carries_identifiers_the_runner_may_log() -> None:
    context = JobContext(
        job_type="collect_market_data",
        scheduled_for=FIRE,
        logical_job_key=KEY,
        scheduled_job_id="job-1",
        attempt=1,
        correlation_id="corr",
        config=CONFIG,
    )
    assert context.attempt == 1
    # The config travels to the work, which needs it - but see the module
    # docstring: the runner never logs it.
    assert context.config == CONFIG
