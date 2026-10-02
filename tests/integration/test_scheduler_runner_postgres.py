"""The runner lifecycle on a real server, where the claims can be checked.

Three things can only be shown here: that the lock is genuinely held across
the work (so a second runner cannot execute the same job), that no transaction
spans the callback (so long work does not pin a connection), and that a
process killed mid-lifecycle leaves exactly the durable state the contract
promises.

Nothing here runs a real job. The work is a callback, which is the point of
step 5: the lifecycle is provable before any collection, research or report
job exists.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import threading
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.database.identity import canonical_config_identity
from app.database.identity import logical_job_key as derive_key
from app.database.models import JobAttemptStatus, JobErrorClass, JobType
from app.scheduler.locks import try_acquire_job_lock
from app.scheduler.runner import (
    AttemptNotClosed,
    JobContext,
    JobFailure,
    JobResult,
    RunOutcome,
    run_scheduled_job,
)
from tests.integration.conftest import database_url

pytestmark = pytest.mark.integration

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIRE = datetime(2026, 4, 1, 8, 0, tzinfo=UTC)
CONFIG: dict[str, Any] = {"cadence": "hourly", "symbols": ["BTC/USDT"]}
KEY = derive_key(
    job_type=JobType.COLLECT_MARKET_DATA.value,
    scheduled_for=FIRE,
    config_identity=canonical_config_identity(CONFIG),
)


@pytest.fixture
def runner_engine(pg_schema: Engine) -> Iterator[Engine]:
    engine = create_engine(database_url(), poolclass=NullPool)
    yield engine
    engine.dispose()


@pytest.fixture
def observer() -> Iterator[Engine]:
    engine = create_engine(database_url(), poolclass=NullPool)
    yield engine
    engine.dispose()


def run(engine: Engine, work: Callable[[JobContext], JobResult], **kw: Any):
    return run_scheduled_job(
        engine=engine,
        session_factory=sessionmaker(bind=engine, expire_on_commit=False),
        job_type=kw.get("job_type", JobType.COLLECT_MARKET_DATA),
        scheduled_for=kw.get("scheduled_for", FIRE),
        config=kw.get("config", CONFIG),
        work=work,
        correlation_id=kw.get("correlation_id"),
    )


def attempts(engine: Engine) -> list[tuple[Any, ...]]:
    with engine.connect() as c:
        return list(
            c.execute(
                text(
                    "SELECT attempt, status, error_class, finished_at IS NOT NULL, "
                    "detail FROM job_attempts ORDER BY attempt"
                )
            )
        )


def count(engine: Engine, table: str) -> int:
    with engine.connect() as c:
        return int(c.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())  # noqa: S608


# --- the three terminal lifecycles ----------------------------------------


def test_success_lifecycle(runner_engine: Engine) -> None:
    report = run(runner_engine, lambda ctx: JobResult.succeeded(detail={"rows": 7}))

    assert report.outcome is RunOutcome.SUCCEEDED
    assert report.attempt == 1
    assert report.error_class is None
    assert attempts(runner_engine) == [(1, "SUCCEEDED", None, True, {"rows": 7})]
    assert count(runner_engine, "scheduled_jobs") == 1


def test_skip_lifecycle(runner_engine: Engine) -> None:
    """A skip is terminal, and it does not cause another attempt (§12)."""
    report = run(
        runner_engine,
        lambda ctx: JobResult.skipped(JobErrorClass.NO_QUALIFYING_EVIDENCE),
    )

    assert report.outcome is RunOutcome.SKIPPED
    assert report.error_class == "no_qualifying_evidence"
    assert attempts(runner_engine) == [
        (1, "SKIPPED", "no_qualifying_evidence", True, None)
    ]
    assert count(runner_engine, "job_attempts") == 1


def test_failure_lifecycle_is_reported_not_raised(runner_engine: Engine) -> None:
    """A failed job is an ordinary outcome for a scheduler, so it is returned.

    Raising would force every future caller to wrap the runner in a try block
    to learn something the return value already says.
    """

    def work(ctx: JobContext) -> JobResult:
        raise JobFailure(JobErrorClass.UPSTREAM_UNAVAILABLE, detail={"tries": 2})

    report = run(runner_engine, work)

    assert report.outcome is RunOutcome.FAILED
    assert report.error_class == "upstream_unavailable"
    stored = attempts(runner_engine)
    assert stored[0][:4] == (1, "FAILED", "upstream_unavailable", True)


def test_an_unclassified_exception_is_recorded_without_its_message(
    runner_engine: Engine,
) -> None:
    """The message is excluded on purpose - it is how a secret reaches storage.

    `job_attempts` is append-only. A connection string inside an exception
    message would land in a table nothing is permitted to delete from.
    """

    def work(ctx: JobContext) -> JobResult:
        raise RuntimeError("postgresql://user:hunter2@host/db exploded")

    report = run(runner_engine, work)

    assert report.outcome is RunOutcome.FAILED
    assert report.error_class == "unhandled_error"
    detail = attempts(runner_engine)[0][4]
    assert detail == {"error_type": "RuntimeError"}
    assert "hunter2" not in json.dumps(detail)


def test_detail_is_redacted_on_the_way_into_the_row(runner_engine: Engine) -> None:
    """Redaction is the second defence, behind the allow-list.

    A field named `token` no longer gets this far - the schema refuses it
    outright. What this covers is the remaining case: an *allowed* field
    handed a value it should never have been given.
    """
    report = run(
        runner_engine,
        lambda ctx: JobResult.succeeded(
            detail={"collection_run_id": "postgresql://u:SYNTHETIC-SECRET@h/db",
                    "rows": 1}
        ),
    )
    assert report.outcome is RunOutcome.SUCCEEDED
    detail = attempts(runner_engine)[0][4]
    assert "SYNTHETIC-SECRET" not in json.dumps(detail)
    assert detail["rows"] == 1


# --- BaseException: recorded, then allowed to continue --------------------


@pytest.mark.parametrize("failure", [KeyboardInterrupt, SystemExit])
def test_a_base_exception_is_recorded_and_re_raised(
    runner_engine: Engine, failure: type[BaseException]
) -> None:
    """The attempt must not be silently lost, and the shutdown must not be stopped.

    Recording first means the audit survives; re-raising means an interpreter
    that was asked to exit still exits. Converting it into a return value
    would do neither.
    """

    def work(ctx: JobContext) -> JobResult:
        raise failure("synthetic interruption")

    with pytest.raises(failure):
        run(runner_engine, work)

    assert attempts(runner_engine)[0][:4] == (1, "FAILED", "interrupted", True)


def test_an_ordinary_exception_is_not_re_raised(runner_engine: Engine) -> None:
    def work(ctx: JobContext) -> JobResult:
        raise ValueError("ordinary")

    report = run(runner_engine, work)  # must not raise
    assert report.outcome is RunOutcome.FAILED


def test_a_callback_returning_the_wrong_type_fails_the_attempt(
    runner_engine: Engine,
) -> None:
    report = run(runner_engine, lambda ctx: "not a JobResult")  # type: ignore[arg-type,return-value]
    assert report.outcome is RunOutcome.FAILED
    assert report.error_class == "unhandled_error"


# --- contention writes nothing --------------------------------------------


def test_contention_writes_nothing_at_all(
    runner_engine: Engine, observer: Engine
) -> None:
    """Not even a SKIPPED attempt.

    §9.3 and §10.6 describe a SKIPPED row with `lock_not_acquired` here. That
    is not implementable: an attempt needs a parent, a parent needs a claim,
    and a claim needs the lock that was just refused. Writing one would also
    record an execution that never began.
    """
    ran: list[bool] = []
    with observer.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as holder:
        assert try_acquire_job_lock(holder, KEY) is not None

        report = run(runner_engine, lambda ctx: ran.append(True) or JobResult.succeeded())

    assert report.outcome is RunOutcome.NOT_RUN
    assert report.error_class == "lock_not_acquired"
    assert not report.ran
    assert ran == [], "the work ran without the lock"
    assert count(runner_engine, "scheduled_jobs") == 0
    assert count(runner_engine, "job_attempts") == 0


def test_two_runners_cannot_execute_the_same_job_at_once(
    runner_engine: Engine, observer: Engine
) -> None:
    """The lock is held across the work, so the second runner does not start.

    The first runner blocks inside its callback until the second has tried and
    given up, which is the only arrangement that tests overlap rather than
    sequence.
    """
    inside = threading.Event()
    release = threading.Event()
    second: dict[str, Any] = {}

    def slow(ctx: JobContext) -> JobResult:
        inside.set()
        release.wait(timeout=30)
        return JobResult.succeeded()

    def contend() -> None:
        inside.wait(timeout=30)
        engine = create_engine(database_url(), poolclass=NullPool)
        try:
            second["report"] = run(engine, lambda ctx: JobResult.succeeded())
        finally:
            engine.dispose()
            release.set()

    thread = threading.Thread(target=contend)
    thread.start()
    first = run(runner_engine, slow)
    thread.join(timeout=60)

    assert first.outcome is RunOutcome.SUCCEEDED
    assert second["report"].outcome is RunOutcome.NOT_RUN
    assert count(runner_engine, "job_attempts") == 1


# --- transaction and connection boundaries --------------------------------


def test_no_transaction_is_open_during_the_work(
    runner_engine: Engine, observer: Engine
) -> None:
    """Work can take minutes; a transaction held across it pins a connection.

    Checked from the server's side, not the driver's: while the callback runs,
    no backend on this database is `idle in transaction`.
    """
    seen: dict[str, Any] = {}

    def work(ctx: JobContext) -> JobResult:
        with observer.connect() as c:
            seen["states"] = [
                row[0]
                for row in c.execute(
                    text(
                        "SELECT state FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND pid <> pg_backend_pid()"
                    )
                )
            ]
        return JobResult.succeeded()

    report = run(runner_engine, work)

    assert report.outcome is RunOutcome.SUCCEEDED
    assert "idle in transaction" not in seen["states"], seen["states"]


def test_the_lock_is_still_held_while_the_work_runs(
    runner_engine: Engine, observer: Engine
) -> None:
    from app.scheduler.locks import lock_key

    seen: dict[str, Any] = {}

    def work(ctx: JobContext) -> JobResult:
        with observer.connect() as c:
            seen["held"] = bool(
                c.execute(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE locktype='advisory' "
                        "AND granted AND ((classid::bigint << 32) | objid::bigint) = :k"
                    ),
                    {"k": lock_key(KEY)},
                ).scalar_one()
            )
        return JobResult.succeeded()

    run(runner_engine, work)
    assert seen["held"] is True


def test_the_lock_is_released_after_the_run(
    runner_engine: Engine, observer: Engine
) -> None:
    run(runner_engine, lambda ctx: JobResult.succeeded())
    with observer.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as connection:
        regained = try_acquire_job_lock(connection, KEY)
        assert regained is not None, "the runner did not release the lock"


# --- retries are new rows, allocated by a later run -----------------------


def test_a_second_run_allocates_a_second_attempt(runner_engine: Engine) -> None:
    """And never reopens the first. Retry policy is not implemented here.

    This shows only that another attempt *can* follow a failure - whether one
    should, and when, is a later step.
    """
    first = run(
        runner_engine,
        lambda ctx: (_ for _ in ()).throw(
            JobFailure(JobErrorClass.UPSTREAM_UNAVAILABLE)
        ),
    )
    second = run(runner_engine, lambda ctx: JobResult.succeeded())

    assert first.outcome is RunOutcome.FAILED
    assert (first.attempt, second.attempt) == (1, 2)
    stored = attempts(runner_engine)
    assert [(row[0], row[1]) for row in stored] == [
        (1, "FAILED"),
        (2, "SUCCEEDED"),
    ]
    assert count(runner_engine, "scheduled_jobs") == 1


def test_the_parent_is_never_updated_by_a_run(runner_engine: Engine) -> None:
    run(runner_engine, lambda ctx: JobResult.succeeded())
    with runner_engine.connect() as c:
        before = c.execute(
            text("SELECT scheduled_job_id, created_at FROM scheduled_jobs")
        ).one()

    run(runner_engine, lambda ctx: JobResult.succeeded())
    with runner_engine.connect() as c:
        after = c.execute(
            text("SELECT scheduled_job_id, created_at FROM scheduled_jobs")
        ).one()

    assert before == after


# --- crash boundaries ------------------------------------------------------


CHILD = textwrap.dedent(
    """
    import sys, time
    from datetime import UTC, datetime
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import NullPool
    from app.database.models import JobType
    from app.scheduler.runner import JobResult, run_scheduled_job

    url, stage = sys.argv[1], sys.argv[2]
    fire = datetime(2026, 4, 1, 8, 0, tzinfo=UTC)
    config = {"cadence": "hourly", "symbols": ["BTC/USDT"]}
    engine = create_engine(url, poolclass=NullPool)

    def work(ctx):
        if stage == "during_work":
            print("ready", flush=True)
            time.sleep(120)
        return JobResult.succeeded()

    if stage == "before_claim_commit":
        # Never reaches a commit: killed while the lock is held and before
        # anything is written.
        from app.scheduler.locks import job_lock
        from app.database.identity import canonical_config_identity, logical_job_key
        key = logical_job_key(job_type="collect_market_data", scheduled_for=fire,
                              config_identity=canonical_config_identity(config))
        with job_lock(engine, key) as lock:
            print("ready", flush=True)
            time.sleep(120)
    else:
        report = run_scheduled_job(
            engine=engine,
            session_factory=sessionmaker(bind=engine, expire_on_commit=False),
            job_type=JobType.COLLECT_MARKET_DATA,
            scheduled_for=fire,
            config=config,
            work=work,
        )
        print("done " + report.outcome.value, flush=True)
        if stage == "after_terminal_commit":
            time.sleep(120)
    """
)


def start_child(stage: str) -> subprocess.Popen[str]:
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, database_url(), stage],
        cwd=PROJECT_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=os.environ.copy(),
    )
    assert child.stdout is not None
    for _ in range(80):
        line = child.stdout.readline()
        if not line:
            raise AssertionError(f"child exited early: {child.stderr.read()}")
        if line.strip().startswith(("ready", "done")):
            return child
    raise AssertionError("child never signalled")  # pragma: no cover


def kill(child: subprocess.Popen[str]) -> None:
    child.kill()
    child.wait(timeout=30)


def test_crash_before_the_claim_commit_leaves_nothing(runner_engine: Engine) -> None:
    """A. Nothing was committed, so nothing survives - the job is unclaimed."""
    child = start_child("before_claim_commit")
    kill(child)
    assert count(runner_engine, "scheduled_jobs") == 0
    assert count(runner_engine, "job_attempts") == 0


def test_crash_during_the_work_leaves_a_durable_running_attempt(
    runner_engine: Engine,
) -> None:
    """B and C. The claim is committed *before* the work for exactly this reason.

    A crash mid-work leaves evidence that the work began. Step 5 does not
    close it - reconciling a stale RUNNING attempt is step 7 - so it is
    deliberately left visible rather than tidied away.
    """
    child = start_child("during_work")
    kill(child)

    assert count(runner_engine, "scheduled_jobs") == 1
    stored = attempts(runner_engine)
    assert len(stored) == 1
    assert stored[0][:4] == (1, "RUNNING", None, False)


def test_a_crashed_runners_lock_does_not_outlive_it(
    runner_engine: Engine, observer: Engine
) -> None:
    """The stale RUNNING row must not also mean a stuck lock.

    The lock belongs to the connection, so the server releases it when the
    process dies - which is what lets the next run claim a second attempt.
    """
    child = start_child("during_work")
    kill(child)

    import time

    deadline = time.monotonic() + 30
    while True:
        with observer.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        ) as connection:
            handle = try_acquire_job_lock(connection, KEY)
            if handle is not None:
                from app.scheduler.locks import release_job_lock

                assert release_job_lock(handle) is True
                break
        assert time.monotonic() < deadline, "the dead runner kept the lock"
        time.sleep(0.5)


def test_crash_after_the_terminal_commit_keeps_the_terminal_state(
    runner_engine: Engine,
) -> None:
    """D. Once recorded, the outcome is durable."""
    child = start_child("after_terminal_commit")
    kill(child)

    assert attempts(runner_engine)[0][:4] == (1, "SUCCEEDED", None, True)


def test_a_stale_running_attempt_does_not_block_the_next_run(
    runner_engine: Engine,
) -> None:
    """The durable RUNNING row is left for step 7, and does not wedge the job.

    A later run allocates attempt 2 and completes it. Nothing reopens attempt
    1 - a retry is always a new row.
    """
    child = start_child("during_work")
    kill(child)

    report = run(runner_engine, lambda ctx: JobResult.succeeded())
    assert report.outcome is RunOutcome.SUCCEEDED
    assert report.attempt == 2

    stored = attempts(runner_engine)
    assert [(row[0], row[1]) for row in stored] == [(1, "RUNNING"), (2, "SUCCEEDED")]


# --- the correlation id threads it together -------------------------------


def test_the_correlation_id_reaches_the_row(runner_engine: Engine) -> None:
    correlation = str(uuid.uuid4())
    seen: dict[str, Any] = {}

    def work(ctx: JobContext) -> JobResult:
        seen["context"] = ctx.correlation_id
        return JobResult.succeeded()

    report = run(runner_engine, work, correlation_id=correlation)

    with runner_engine.connect() as c:
        stored = c.execute(text("SELECT correlation_id FROM job_attempts")).scalar_one()
    assert seen["context"] == correlation
    assert stored == correlation
    assert report.correlation_id == correlation


def test_the_context_describes_the_attempt_it_belongs_to(
    runner_engine: Engine,
) -> None:
    seen: dict[str, Any] = {}

    def work(ctx: JobContext) -> JobResult:
        seen["ctx"] = ctx
        return JobResult.succeeded()

    run(runner_engine, work)
    ctx = seen["ctx"]
    assert ctx.logical_job_key == KEY
    assert ctx.attempt == 1
    assert ctx.job_type == JobType.COLLECT_MARKET_DATA.value
    assert ctx.scheduled_for == FIRE


def test_different_jobs_run_independently(runner_engine: Engine) -> None:
    a = run(runner_engine, lambda ctx: JobResult.succeeded())
    b = run(
        runner_engine,
        lambda ctx: JobResult.succeeded(),
        job_type=JobType.RUN_RESEARCH,
    )
    assert a.outcome is b.outcome is RunOutcome.SUCCEEDED
    assert a.logical_job_key != b.logical_job_key
    assert count(runner_engine, "scheduled_jobs") == 2
    assert count(runner_engine, "job_attempts") == 2


def test_the_run_writes_nothing_outside_its_two_tables(
    runner_engine: Engine,
) -> None:
    run(runner_engine, lambda ctx: JobResult.succeeded())
    for table in ("deliveries", "delivery_attempts", "analysis_reports"):
        assert count(runner_engine, table) == 0, table


def test_a_later_run_of_a_finished_job_starts_a_new_attempt(
    runner_engine: Engine,
) -> None:
    """The second run finds the job ALREADY_EXISTS and allocates attempt 2."""
    first = run(runner_engine, lambda ctx: JobResult.succeeded())
    second = run(runner_engine, lambda ctx: JobResult.succeeded())
    assert first.claim_outcome.value == "created"
    assert second.claim_outcome.value == "already_exists"
    assert second.attempt == 2


# --- P6S5-03: the terminal session factory is inside the failure boundary --
#
# `session_factory()` used to be called *before* the try/except that turns a
# terminal persistence failure into AttemptNotClosed. A factory that raised -
# an exhausted pool, a server that went away - escaped as its own exception
# and bypassed the documented precedence entirely. Opening the session is part
# of persisting the terminal state, so it is now protected like the rest of it.


class FactoryFailure(RuntimeError):
    """Raised by a session factory on purpose."""


_factory_engine: list[Engine] = []


def failing_factory(error: BaseException) -> Callable[[], Session]:
    """Works once - for the claim - then fails for the terminal close."""
    calls = {"n": 0}

    def factory() -> Session:
        calls["n"] += 1
        if calls["n"] == 1:
            return sessionmaker(bind=_factory_engine[0], expire_on_commit=False)()
        raise error

    return factory


def run_with_failing_close(
    engine: Engine,
    work: Callable[[JobContext], JobResult],
    error: BaseException,
) -> Any:
    _factory_engine.clear()
    _factory_engine.append(engine)
    return run_scheduled_job(
        engine=engine,
        session_factory=failing_factory(error),
        job_type=JobType.COLLECT_MARKET_DATA,
        scheduled_for=FIRE,
        config=CONFIG,
        work=work,
    )


def ok(ctx: JobContext) -> JobResult:
    return JobResult.succeeded()


@pytest.mark.parametrize(
    "error",
    [
        FactoryFailure("synthetic factory failure"),
        OperationalError("SELECT 1", {}, Exception("boom")),
    ],
    ids=["RuntimeError", "SQLAlchemyError"],
)
def test_a_failing_terminal_factory_raises_attempt_not_closed(
    runner_engine: Engine, error: BaseException
) -> None:
    """Work succeeded; the close could not even open a session."""
    with pytest.raises(AttemptNotClosed) as raised:
        run_with_failing_close(runner_engine, ok, error)

    assert raised.value.__cause__ is error
    assert type(error).__name__ in str(raised.value)
    # Durably RUNNING: nothing may claim the attempt finished.
    assert attempts(runner_engine)[0][:4] == (1, "RUNNING", None, False)


@pytest.mark.parametrize(
    "work_error",
    [RuntimeError("work failed"), KeyboardInterrupt(), SystemExit()],
    ids=["RuntimeError", "KeyboardInterrupt", "SystemExit"],
)
def test_the_work_error_is_the_cause_when_both_fail(
    runner_engine: Engine, work_error: BaseException
) -> None:
    """Policy B: AttemptNotClosed is primary, the work error is the cause.

    Both survive - one as the exception a caller sees, the other as its
    `__cause__`. Neither is swallowed, and nobody is told "FAILED was
    recorded" when nothing was written.
    """

    def work(ctx: JobContext) -> JobResult:
        raise work_error

    with pytest.raises(AttemptNotClosed) as raised:
        run_with_failing_close(
            runner_engine, work, FactoryFailure("synthetic factory failure")
        )

    assert raised.value.__cause__ is work_error
    # The persistence failure stays diagnosable, by type name only.
    assert "FactoryFailure" in str(raised.value)
    assert attempts(runner_engine)[0][:4] == (1, "RUNNING", None, False)


def test_the_lock_is_released_even_when_the_close_fails(
    runner_engine: Engine, observer: Engine
) -> None:
    """A stranded RUNNING row must not also mean a stuck lock."""
    with pytest.raises(AttemptNotClosed):
        run_with_failing_close(
            runner_engine, ok, FactoryFailure("synthetic factory failure")
        )

    with observer.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as connection:
        assert try_acquire_job_lock(connection, KEY) is not None, (
            "the lock survived a failed close"
        )


def test_a_failed_close_does_not_leak_a_session(
    runner_engine: Engine, observer: Engine
) -> None:
    with pytest.raises(AttemptNotClosed):
        run_with_failing_close(
            runner_engine, ok, FactoryFailure("synthetic factory failure")
        )

    with observer.connect() as c:
        states = [
            row[0]
            for row in c.execute(
                text(
                    "SELECT state FROM pg_stat_activity "
                    "WHERE datname = current_database() AND pid <> pg_backend_pid()"
                )
            )
        ]
    assert "idle in transaction" not in states, states


def test_a_stranded_running_attempt_is_still_reconcilable_later(
    runner_engine: Engine,
) -> None:
    """The row behaves like any other stale RUNNING one.

    A later run allocates attempt 2 and completes it; attempt 1 is untouched,
    waiting for step 7. It is not reopened - a retry is always a new row.
    """
    with pytest.raises(AttemptNotClosed):
        run_with_failing_close(
            runner_engine, ok, FactoryFailure("synthetic factory failure")
        )

    report = run(runner_engine, lambda ctx: JobResult.succeeded())
    assert report.outcome is RunOutcome.SUCCEEDED
    assert report.attempt == 2
    assert [(row[0], row[1]) for row in attempts(runner_engine)] == [
        (1, "RUNNING"),
        (2, "SUCCEEDED"),
    ]


# --- P6S5-01 and P6S5-02 on the server ------------------------------------


@pytest.mark.parametrize(
    "field", ["report_payload", "response_body", "config", "recipient_reference"]
)
def test_a_forbidden_field_never_reaches_the_durable_row(
    runner_engine: Engine, field: str
) -> None:
    """The append-only table is exactly where a payload must not land."""
    marker = "QA_FORBIDDEN_CONTENT_MARKER"
    report = run(
        runner_engine,
        lambda ctx: JobResult.succeeded(detail={field: {"content": marker}, "rows": 1}),
    )

    # The work succeeded, so the attempt says so. The forbidden field is
    # dropped rather than failing a run whose only fault was its logging.
    assert report.outcome is RunOutcome.SUCCEEDED
    stored = attempts(runner_engine)[0]
    assert marker not in json.dumps(stored[4])
    assert stored[4] == {"rows": 1}


def test_approved_diagnostics_do_reach_the_durable_row(runner_engine: Engine) -> None:
    detail = {"rows": 12, "partial": True, "symbols": ["BTC/USDT"], "duration_ms": 90}
    report = run(runner_engine, lambda ctx: JobResult.succeeded(detail=detail))
    assert report.outcome is RunOutcome.SUCCEEDED
    assert attempts(runner_engine)[0][4] == detail


@pytest.mark.parametrize(
    ("make", "expected_status"),
    [
        (lambda: JobResult.succeeded(), "SUCCEEDED"),
        (lambda: JobResult.skipped(JobErrorClass.NO_QUALIFYING_EVIDENCE), "SKIPPED"),
    ],
    ids=["succeeded", "skipped"],
)
def test_the_report_outcome_always_equals_the_stored_status(
    runner_engine: Engine, make: Callable[[], JobResult], expected_status: str
) -> None:
    """Exhaustively, for every status a callback may return.

    The defect was a report that contradicted the row. This asserts the two
    agree on each branch, not only on the happy one.
    """
    report = run(runner_engine, lambda ctx: make())
    stored = attempts(runner_engine)[0]
    assert stored[1] == expected_status
    assert report.outcome.value.upper() == stored[1]


def test_an_invalid_error_class_strands_the_attempt_rather_than_storing_it(
    runner_engine: Engine,
) -> None:
    """The vocabulary is enforced at persistence, and the row stays RUNNING.

    Honest: the run produced a result the database would not accept, so
    nothing is claimed about how the work ended.
    """
    with pytest.raises(AttemptNotClosed):
        run(
            runner_engine,
            lambda ctx: JobResult(
                status=JobAttemptStatus.SKIPPED, error_class="password=SECRET"
            ),
        )

    assert attempts(runner_engine)[0][:4] == (1, "RUNNING", None, False)
