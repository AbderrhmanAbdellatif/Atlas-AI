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
    ResultContractError,
    RunnerError,
    RunOutcome,
    close_attempt,
    safe_detail,
    sanitize_durable_detail,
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


# --- P6S5-01: the durable detail allow-list --------------------------------
#
# The previous contract was generic redaction plus a key cap, and it was not
# enough. Redaction asks "does this key look sensitive?" - a field called
# `report_payload` or `config` passes that test effortlessly, because it is
# not a credential; it is simply a thing that must never reach an append-only
# table. A key cap does not help either: one key is enough to carry a report.
#
# So the question is inverted: nothing is stored unless the schema names it.
# Unapproved fields are *dropped*, not rejected - a job that genuinely
# succeeded must not be recorded as failed because its logging was wrong. The
# outcome is the important fact; the diagnostic gives way, and says so in a
# log line naming what it discarded.


@pytest.mark.parametrize(
    "field",
    ["report_payload", "response_body", "config", "recipient_reference",
     "request_body", "payload", "context", "token", "reason"],
)
def test_a_payload_bearing_field_is_dropped(field: str) -> None:
    marker = "FORBIDDEN-CONTENT-MARKER"
    cleaned, dropped = sanitize_durable_detail({field: {"content": marker}, "rows": 1})
    assert cleaned == {"rows": 1}
    assert dropped == [field]
    assert marker not in str(cleaned)


def test_nesting_cannot_smuggle_a_payload_through_an_allowed_field() -> None:
    """An allowed *name* does not license an arbitrary *shape*.

    `report_id` points at a row. Handing it a dict would make it the row.
    """
    cleaned, dropped = sanitize_durable_detail(
        {"report_id": {"payload": {"deep": "SECRET"}}}
    )
    assert cleaned is None
    assert dropped == ["report_id"]


def test_dropping_is_not_silent() -> None:
    """The names are reported, so a caller can find its mistake.

    Values are never reported - they are the part that might be a payload,
    which is why they were dropped.
    """
    _, dropped = sanitize_durable_detail({"harmless_note": "x", "config": "y"})
    assert dropped == ["config", "harmless_note"]


def test_the_approved_diagnostic_fields_persist(
    db_session: Session, running_attempt: JobAttempt
) -> None:
    detail = {
        "rows": 120,
        "partial": True,
        "duration_ms": 4200,
        "collection_run_id": "run-1",
        "symbols": ["BTC/USDT", "ETH/USDT"],
        "timeframe": "1h",
    }
    close_attempt(
        db_session,
        running_attempt,
        status=JobAttemptStatus.SUCCEEDED,
        finished_at=LATER,
        detail=detail,
    )
    db_session.commit()
    assert db_session.query(JobAttempt).one().detail == detail


@pytest.mark.parametrize(
    "detail",
    [
        {"rows": "many"},
        {"rows": -1},
        {"partial": 1},
        {"report_id": 7},
        {"report_id": "x" * 200},
        {"symbols": "BTC/USDT"},
        {"symbols": [f"s{i}" for i in range(64)]},
        {"symbols": [{"nested": 1}]},
        {"rows": True},
    ],
)
def test_a_wrongly_shaped_value_is_dropped_too(detail: dict[str, Any]) -> None:
    """Shape is checked after the allow-list, and a failure drops the field.

    The last case matters on its own: `bool` is a subclass of `int`, so a
    lenient check would let a flag through where a count belongs.
    """
    cleaned, dropped = sanitize_durable_detail(detail)
    assert cleaned is None
    assert dropped == sorted(detail)


def test_redaction_still_runs_after_the_allow_list(
    db_session: Session, running_attempt: JobAttempt
) -> None:
    """Belt and braces: an allowed field handed something it should not have."""
    close_attempt(
        db_session,
        running_attempt,
        status=JobAttemptStatus.SUCCEEDED,
        finished_at=LATER,
        detail={"collection_run_id": "postgresql://u:hunter2@host/db"},
    )
    db_session.commit()
    assert "hunter2" not in str(db_session.query(JobAttempt).one().detail)


def test_detail_stays_none_when_there_is_nothing_to_say() -> None:
    assert safe_detail(None) is None
    assert sanitize_durable_detail(None) == (None, [])


def test_a_non_mapping_detail_is_discarded_whole() -> None:
    cleaned, dropped = sanitize_durable_detail(["rows", 1])  # type: ignore[arg-type]
    assert cleaned is None
    assert dropped == ["<list>"]


def test_the_runners_own_detail_satisfies_its_own_schema() -> None:
    """`error_type` is what the runner writes for a raised exception."""
    assert sanitize_durable_detail({"error_type": "RuntimeError"}) == (
        {"error_type": "RuntimeError"},
        [],
    )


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


# --- P6S5-02: a result cannot misreport what was stored --------------------


@pytest.mark.parametrize(
    "status", [JobAttemptStatus.FAILED, JobAttemptStatus.RUNNING]
)
def test_a_callback_cannot_return_a_non_contract_status(
    status: JobAttemptStatus,
) -> None:
    """The defect: a FAILED result stored FAILED while the report said SKIPPED.

    Neither half looked wrong on its own, which is what made it dangerous -
    the caller and the audit disagreed and nothing surfaced the disagreement.
    Rejected at construction, so the contradiction cannot be built.
    """
    with pytest.raises(ValueError, match="may not return"):
        JobResult(status=status, error_class=JobErrorClass.UPSTREAM_UNAVAILABLE)


def test_the_returnable_statuses_are_exactly_two() -> None:
    assert JobResult.RETURNABLE == (
        JobAttemptStatus.SUCCEEDED,
        JobAttemptStatus.SKIPPED,
    )


def test_every_returnable_status_has_an_explicit_outcome() -> None:
    """Exhaustive, with no fallback branch.

    The previous mapping was `SUCCEEDED if ... else SKIPPED`, so every status
    the contract had not thought about silently became a skip.
    """
    import ast
    import inspect

    from app.scheduler import runner as module

    source = inspect.getsource(module._record_outcome)
    tree = ast.parse(inspect.cleandoc(source).replace("def _record_outcome", "def f", 1))
    # A bare `else` that assigns an outcome would be the fallback we removed;
    # the only `else` left must raise.
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and node.orelse:
            tail = node.orelse
            if tail and isinstance(tail[0], ast.If):
                continue
            branch = ast.Module(body=tail, type_ignores=[])
            assert any(isinstance(n, ast.Raise) for n in ast.walk(branch)), (
                "an else branch assigns an outcome instead of raising"
            )


def test_an_unmapped_status_raises_rather_than_defaulting() -> None:
    """Constructed past the guard, to prove the mapping itself is exhaustive."""
    from app.scheduler.runner import JobResult as Result

    smuggled = Result.succeeded()
    object.__setattr__(smuggled, "status", JobAttemptStatus.RUNNING)

    from app.scheduler.runner import _record_outcome

    with pytest.raises(ResultContractError, match="no RunOutcome is defined"):
        _record_outcome(
            session_factory=lambda: (_ for _ in ()).throw(
                AssertionError("must not reach persistence")
            ),
            attempt_id=1,
            context=JobContext(
                job_type="collect_market_data",
                scheduled_for=FIRE,
                logical_job_key=KEY,
                scheduled_job_id="job",
                attempt=1,
                correlation_id="corr",
            ),
            claim_outcome=None,  # type: ignore[arg-type]
            result=smuggled,
            failure=None,
            finished_at=LATER,
        )


def test_an_invalid_error_class_is_left_to_persistence() -> None:
    """Deliberately *not* rejected at construction.

    The vocabulary belongs to the ORM validator and the CHECK constraint. A
    rejection there leaves the attempt durably RUNNING, which is honest: the
    run produced a result the database would not accept. Rejecting it here
    would instead turn it into a FAILED attempt and imply the work failed.
    """
    result = JobResult(status=JobAttemptStatus.SKIPPED, error_class="not-a-class")
    assert result.error_class == "not-a-class"
