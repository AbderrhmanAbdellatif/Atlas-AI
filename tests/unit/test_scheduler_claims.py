"""Claiming a logical job, and allocating the attempt that runs it.

These run on SQLite, which enforces the unique constraints that make a claim a
claim. What SQLite cannot show is the part that only exists under concurrency -
two processes reaching the same `INSERT` at once - so every *concurrency*
guarantee is asserted against a real server in
`tests/integration/test_scheduler_claims_postgres.py` and nowhere here. A
serial test cannot prove an atomic operation is atomic; it can only prove the
contract it implements is the right one.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.identity import canonical_config_identity
from app.database.identity import logical_job_key as derive_key
from app.database.models import JobAttempt, JobType, ScheduledJob
from app.scheduler.claims import (
    ClaimIdentityMismatch,
    ClaimOutcome,
    ClaimResult,
    LockNotHeldError,
    claim_scheduled_job,
    create_next_attempt,
)
from app.scheduler.locks import BACKEND_POSTGRESQL, LockHandle, lock_key

FIRE_TIME = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
CONFIG: dict[str, Any] = {"cadence": "0 12 * * *", "symbols": ["BTC/USDT"]}


def handle_for(
    *,
    job_type: JobType | str = JobType.COLLECT_MARKET_DATA,
    scheduled_for: datetime = FIRE_TIME,
    config: dict[str, Any] | None = None,
) -> LockHandle:
    """A handle standing for "the caller holds this job's lock".

    Built rather than acquired: these tests are about the claim contract, and
    on SQLite there is no advisory lock to take. What the claim layer actually
    requires is evidence naming the job, and that is exactly what a handle is.
    """
    key = derive_key(
        job_type=JobType(job_type).value,
        scheduled_for=scheduled_for,
        config_identity=canonical_config_identity(CONFIG if config is None else config),
    )
    return LockHandle(
        logical_job_key=key,
        lock_key=lock_key(key),
        connection=None,
        backend=BACKEND_POSTGRESQL,
        exclusion_guaranteed=True,
    )


def claim(
    session: Session,
    *,
    job_type: JobType | str = JobType.COLLECT_MARKET_DATA,
    scheduled_for: datetime = FIRE_TIME,
    config: dict[str, Any] | None = None,
    lock: LockHandle | None = ...,  # type: ignore[assignment]
) -> ClaimResult:
    resolved = CONFIG if config is None else config
    if lock is ...:
        lock = handle_for(job_type=job_type, scheduled_for=scheduled_for, config=resolved)
    return claim_scheduled_job(
        session,
        job_type=job_type,
        scheduled_for=scheduled_for,
        config=resolved,
        lock=lock,
    )


# --- claiming --------------------------------------------------------------


def test_the_first_claim_creates_the_job(db_session: Session) -> None:
    result = claim(db_session)
    assert result.outcome is ClaimOutcome.CREATED
    assert result.claimed
    assert db_session.query(ScheduledJob).count() == 1


def test_the_second_claim_finds_the_same_job(db_session: Session) -> None:
    """The expected outcome for a retry, and it must be reported as such.

    A caller needs to know whether it is the first to reach this job, and the
    database is the only thing that can answer - which is why the answer comes
    from what the INSERT did rather than from a lookup beforehand.
    """
    first = claim(db_session)
    second = claim(db_session)

    assert first.outcome is ClaimOutcome.CREATED
    assert second.outcome is ClaimOutcome.ALREADY_EXISTS
    assert db_session.query(ScheduledJob).count() == 1
    assert second.scheduled_job is not None
    assert first.scheduled_job is not None
    assert second.scheduled_job.id == first.scheduled_job.id
    assert second.scheduled_job.scheduled_job_id == first.scheduled_job.scheduled_job_id


def test_a_configuration_that_canonicalises_the_same_is_the_same_job(
    db_session: Session,
) -> None:
    """Key order is not part of what a job was configured to do.

    Two callers that write the same configuration differently must not each
    claim "their own" copy of one job - which is why identity is derived here
    from canonical text rather than accepted from the caller.
    """
    claim(db_session, config={"cadence": "hourly", "window": {"a": 1, "b": 2}})
    again = claim(db_session, config={"window": {"b": 2, "a": 1}, "cadence": "hourly"})

    assert again.outcome is ClaimOutcome.ALREADY_EXISTS
    assert db_session.query(ScheduledJob).count() == 1


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("job_type", JobType.RUN_RESEARCH),
        ("scheduled_for", FIRE_TIME + timedelta(hours=1)),
        ("config", {"cadence": "0 12 * * *", "symbols": ["ETH/USDT"]}),
    ],
)
def test_any_difference_in_the_identity_makes_a_different_job(
    db_session: Session, field: str, value: Any
) -> None:
    claim(db_session)
    other = claim(db_session, **{field: value})
    assert other.outcome is ClaimOutcome.CREATED
    assert db_session.query(ScheduledJob).count() == 2


def test_a_row_carrying_our_key_but_describing_another_job_is_refused(
    db_session: Session,
) -> None:
    """The impossible case, which is why it is checked.

    ``logical_job_key`` is SHA-256 over the identity, so a row bearing it
    should agree with that identity everywhere. If it does not, the row is
    corrupt or the hash collided - and either way, attaching this execution to
    it would silently run our work against someone else's record.
    """
    key = derive_key(
        job_type=JobType.COLLECT_MARKET_DATA.value,
        scheduled_for=FIRE_TIME,
        config_identity=canonical_config_identity(CONFIG),
    )
    db_session.add(
        ScheduledJob(
            scheduled_job_id="planted",
            logical_job_key=key,
            job_type=JobType.RUN_RESEARCH,  # the lie
            scheduled_for=FIRE_TIME,
            config_identity=canonical_config_identity(CONFIG),
        )
    )
    db_session.flush()

    with pytest.raises(ClaimIdentityMismatch, match="describes a different job"):
        claim(db_session)


def test_the_claim_derives_identity_and_does_not_take_it_from_the_caller() -> None:
    """Asserted on the signature: there is nowhere to pass a key in."""
    import inspect

    parameters = set(inspect.signature(claim_scheduled_job).parameters)
    assert "logical_job_key" not in parameters
    assert "config_identity" not in parameters
    assert {"job_type", "scheduled_for", "config", "lock"} <= parameters


def test_the_stored_key_is_the_one_the_identity_functions_produce(
    db_session: Session,
) -> None:
    result = claim(db_session)
    assert result.scheduled_job is not None
    assert result.scheduled_job.logical_job_key == derive_key(
        job_type=JobType.COLLECT_MARKET_DATA.value,
        scheduled_for=FIRE_TIME,
        config_identity=canonical_config_identity(CONFIG),
    )


# --- the lock is the caller's ---------------------------------------------


def test_without_the_lock_nothing_is_written(db_session: Session) -> None:
    """Contention writes nothing at all - not even a SKIPPED attempt.

    No execution was attempted, so there is nothing to record about one. A row
    saying "we skipped" would be a claim about work, and no work was reached.
    """
    result = claim(db_session, lock=None)

    assert result.outcome is ClaimOutcome.LOCK_NOT_ACQUIRED
    assert result.scheduled_job is None
    assert not result.claimed
    assert db_session.query(ScheduledJob).count() == 0
    assert db_session.query(JobAttempt).count() == 0


def test_the_lock_must_name_the_job_being_claimed(db_session: Session) -> None:
    """Holding job A's lock while claiming job B is not expressible."""
    wrong = handle_for(job_type=JobType.RUN_RESEARCH)
    with pytest.raises(LockNotHeldError, match="different logical job"):
        claim(db_session, lock=wrong)
    assert db_session.query(ScheduledJob).count() == 0


# --- attempt allocation ----------------------------------------------------


def test_the_first_attempt_is_one(db_session: Session) -> None:
    result = claim(db_session)
    assert result.scheduled_job is not None
    attempt = create_next_attempt(
        db_session,
        result.scheduled_job,
        correlation_id="corr-1",
        started_at=FIRE_TIME,
        lock=handle_for(),
    )
    assert attempt.attempt == 1
    assert attempt.status == "RUNNING"
    assert attempt.finished_at is None
    assert attempt.error_class is None


def test_the_next_attempt_is_two(db_session: Session) -> None:
    """Allocating a second attempt is not a retry policy - see the module.

    It proves only that another execution *can* be recorded. What should
    happen after a failure, and whether anything should, is a later step.
    """
    job = claim(db_session).scheduled_job
    assert job is not None
    first = create_next_attempt(
        db_session, job, correlation_id="a", started_at=FIRE_TIME, lock=handle_for()
    )
    first.status = "FAILED"
    first.finished_at = FIRE_TIME
    first.error_class = "interrupted"
    db_session.flush()

    second = create_next_attempt(
        db_session, job, correlation_id="b", started_at=FIRE_TIME, lock=handle_for()
    )
    assert (first.attempt, second.attempt) == (1, 2)
    assert db_session.query(JobAttempt).count() == 2


def test_the_caller_cannot_choose_the_attempt_number() -> None:
    """On the signature, because a caller that could choose could rewrite history."""
    import inspect

    assert "attempt" not in inspect.signature(create_next_attempt).parameters


def test_an_attempt_always_starts_running(db_session: Session) -> None:
    job = claim(db_session).scheduled_job
    assert job is not None
    for index in range(3):
        row = create_next_attempt(
            db_session,
            job,
            correlation_id=f"c{index}",
            started_at=FIRE_TIME,
            lock=handle_for(),
        )
        assert row.status == "RUNNING"
        row.status = "SUCCEEDED"
        row.finished_at = FIRE_TIME
        db_session.flush()


def test_two_jobs_may_each_have_an_attempt_one(db_session: Session) -> None:
    first = claim(db_session).scheduled_job
    second = claim(db_session, job_type=JobType.RUN_RESEARCH).scheduled_job
    assert first is not None and second is not None

    a = create_next_attempt(
        db_session, first, correlation_id="a", started_at=FIRE_TIME, lock=handle_for()
    )
    b = create_next_attempt(
        db_session,
        second,
        correlation_id="b",
        started_at=FIRE_TIME,
        lock=handle_for(job_type=JobType.RUN_RESEARCH),
    )
    assert a.attempt == b.attempt == 1
    assert a.scheduled_job_fk != b.scheduled_job_fk


def test_allocating_an_attempt_needs_this_jobs_lock(db_session: Session) -> None:
    job = claim(db_session).scheduled_job
    assert job is not None
    for wrong in (None, handle_for(job_type=JobType.RUN_RESEARCH)):
        with pytest.raises(LockNotHeldError):
            create_next_attempt(
                db_session,
                job,
                correlation_id="x",
                started_at=FIRE_TIME,
                lock=wrong,  # type: ignore[arg-type]
            )
    assert db_session.query(JobAttempt).count() == 0


def test_a_duplicate_attempt_number_is_refused_by_the_database(
    db_session: Session,
) -> None:
    """The backstop behind the lock, asserted to still be there.

    The allocator is correct because the lock serialises it. If that discipline
    is ever broken the constraint must fail loudly rather than let a duplicate
    through - and it is deliberately not caught and retried, because a
    concurrent allocation means the lock was not held and that is the defect
    worth seeing.
    """
    job = claim(db_session).scheduled_job
    assert job is not None
    create_next_attempt(
        db_session, job, correlation_id="a", started_at=FIRE_TIME, lock=handle_for()
    )
    db_session.add(
        JobAttempt(
            job_attempt_id="collider",
            scheduled_job_fk=job.id,
            attempt=1,
            status="RUNNING",
            correlation_id="b",
            started_at=FIRE_TIME,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


# --- atomicity -------------------------------------------------------------


def test_a_failed_attempt_rolls_back_the_new_job_too(db_session: Session) -> None:
    """§13 A: a new logical job and its first attempt land together, or not at all.

    A claimed job with no attempt would be a job nothing ever ran and nothing
    ever will: the claim says the work exists, and only an attempt says anyone
    reached it.
    """
    job = claim(db_session).scheduled_job
    assert job is not None
    create_next_attempt(
        db_session, job, correlation_id="a", started_at=FIRE_TIME, lock=handle_for()
    )
    db_session.rollback()

    assert db_session.query(ScheduledJob).count() == 0
    assert db_session.query(JobAttempt).count() == 0


def test_a_failed_allocation_leaves_the_existing_job_alone(
    db_session: Session,
) -> None:
    """§13 B: the parent survives its own commit; a later failure is not its problem."""
    job = claim(db_session).scheduled_job
    assert job is not None
    db_session.commit()

    with pytest.raises(LockNotHeldError):
        create_next_attempt(
            db_session,
            job,
            correlation_id="x",
            started_at=FIRE_TIME,
            lock=None,  # type: ignore[arg-type]
        )
    db_session.rollback()

    assert db_session.query(ScheduledJob).count() == 1
    assert db_session.query(JobAttempt).count() == 0


def test_neither_helper_commits() -> None:
    """The caller owns the transaction, so claim and attempt land together.

    Asserted against the source: a stray ``commit()`` in either helper would
    split the two into separate transactions and make §13 A unachievable by
    any caller.
    """
    import ast
    import inspect

    from app.scheduler import claims as module

    for function in (module.claim_scheduled_job, module.create_next_attempt):
        tree = ast.parse(inspect.getsource(function))
        called = {
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        }
        assert "commit" not in called, function.__name__


# --- the parent stays immutable -------------------------------------------


def test_claiming_never_updates_the_logical_parent(db_session: Session) -> None:
    """§15: the attempts are the audit truth; the parent carries no status.

    Re-claiming an existing job must be a read, not a touch - the row is
    immutable, so an update would not merely be wrong, it would raise.
    """
    first = claim(db_session)
    db_session.commit()
    assert first.scheduled_job is not None
    created_at = first.scheduled_job.created_at
    external_id = first.scheduled_job.scheduled_job_id

    again = claim(db_session)
    db_session.commit()

    assert again.outcome is ClaimOutcome.ALREADY_EXISTS
    stored = db_session.query(ScheduledJob).one()
    assert stored.created_at == created_at
    assert stored.scheduled_job_id == external_id


def test_the_parent_has_no_place_to_record_execution_state() -> None:
    columns = set(ScheduledJob.__table__.columns.keys())
    assert not (columns & {"status", "terminal_status", "attempts_made", "last_result"})


# --- step 4 stops before execution ----------------------------------------


def test_this_module_runs_no_job_and_closes_no_attempt() -> None:
    """Asserted structurally, because scope creep here is invisible at runtime."""
    import ast
    from pathlib import Path

    tree = ast.parse(Path("app/scheduler/claims.py").read_text(encoding="utf-8"))
    names = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    forbidden = {"run", "execute_job", "close_attempt", "reconcile", "retry"}
    assert not (names & forbidden), names & forbidden

    # The only status this module may name is RUNNING: an attempt is *started*
    # here and closed elsewhere. Read from the parse tree rather than the text,
    # because the module discusses the terminal states at length in prose and a
    # grep cannot tell an explanation from a use.
    statuses = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "JobAttemptStatus"
    }
    assert statuses == {"RUNNING"}, statuses
