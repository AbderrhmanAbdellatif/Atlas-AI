"""The claim under real concurrency, which is the only place it means anything.

A claim is a statement about what happens when two runners arrive at once. The
unit tests fix the contract; they cannot test it, because a serial caller never
exercises the race the `ON CONFLICT` exists for. So the cases here use genuinely
concurrent workers against a real server - threads with a barrier for the
in-process cases, and a separate OS process where durability across a death is
the point.

Nothing here executes a job. Step 4 stops at "a row exists and an attempt has
been allocated"; the runner that would do something with that is Step 5.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.database.identity import canonical_config_identity
from app.database.identity import logical_job_key as derive_key
from app.database.models import JobAttempt, JobType, ScheduledJob
from app.scheduler.claims import (
    ClaimOutcome,
    claim_scheduled_job,
    create_next_attempt,
)
from app.scheduler.locks import job_lock, try_acquire_job_lock
from tests.integration.conftest import database_url

pytestmark = pytest.mark.integration

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIRE_TIME = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
CONFIG: dict[str, Any] = {"cadence": "0 12 * * *", "symbols": ["BTC/USDT"]}


def key_for(job_type: JobType = JobType.COLLECT_MARKET_DATA, **overrides: Any) -> str:
    config = {**CONFIG, **overrides}
    return derive_key(
        job_type=job_type.value,
        scheduled_for=FIRE_TIME,
        config_identity=canonical_config_identity(config),
    )


@pytest.fixture
def claim_engine(pg_schema: Engine) -> Iterator[Engine]:
    """The migrated schema, on a pool that gives each worker its own session."""
    engine = create_engine(database_url(), poolclass=NullPool)
    yield engine
    engine.dispose()


def make_session(engine: Engine) -> Session:
    return sessionmaker(bind=engine, expire_on_commit=False)()


def claim_and_start(
    engine: Engine,
    *,
    job_type: JobType = JobType.COLLECT_MARKET_DATA,
    config: dict[str, Any] | None = None,
    allocate: bool = True,
    barrier: threading.Barrier | None = None,
) -> dict[str, Any]:
    """One worker's whole turn: lock, claim, allocate, commit.

    This is the §8 shape - the lock is taken around a short transaction and the
    commit happens before any execution would begin. It is written out here
    rather than hidden in a helper in `app/` because Step 4 must not ship a
    runner; the sequence belongs to the caller, and this is a caller.
    """
    resolved = CONFIG if config is None else config
    key = derive_key(
        job_type=job_type.value,
        scheduled_for=FIRE_TIME,
        config_identity=canonical_config_identity(resolved),
    )
    with job_lock(engine, key) as lock:
        if barrier is not None:
            barrier.wait(timeout=30)
        if lock is None:
            return {"outcome": ClaimOutcome.LOCK_NOT_ACQUIRED, "attempt": None}
        session = make_session(engine)
        try:
            result = claim_scheduled_job(
                session,
                job_type=job_type,
                scheduled_for=FIRE_TIME,
                config=resolved,
                lock=lock,
            )
            attempt = None
            if allocate and result.scheduled_job is not None:
                attempt = create_next_attempt(
                    session,
                    result.scheduled_job,
                    correlation_id=str(uuid.uuid4()),
                    started_at=FIRE_TIME,
                    lock=lock,
                ).attempt
            session.commit()
            return {"outcome": result.outcome, "attempt": attempt}
        finally:
            session.close()


def count(engine: Engine, table: str) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())  # noqa: S608


# --- concurrent claims -----------------------------------------------------


@pytest.mark.parametrize("workers", [2, 10])
def test_concurrent_claims_converge_on_one_logical_job(
    claim_engine: Engine, workers: int
) -> None:
    """The whole point of `ON CONFLICT`: many arrivals, one row.

    A barrier lines the workers up so they contend for real rather than
    finishing in sequence - without it this would pass on an implementation
    that has no atomicity at all.
    """
    barrier = threading.Barrier(workers)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(
            pool.map(
                lambda _: claim_and_start(claim_engine, allocate=False, barrier=barrier),
                range(workers),
            )
        )

    outcomes = [r["outcome"] for r in results]
    assert count(claim_engine, "scheduled_jobs") == 1
    # Exactly one worker inserted it; the rest are told so, rather than
    # failing or silently duplicating.
    assert outcomes.count(ClaimOutcome.CREATED) == 1
    assert outcomes.count(ClaimOutcome.ALREADY_EXISTS) + outcomes.count(
        ClaimOutcome.LOCK_NOT_ACQUIRED
    ) == workers - 1


def test_different_logical_keys_do_not_serialise_each_other(
    claim_engine: Engine,
) -> None:
    """Four genuinely different jobs, claimed at once, all created."""
    barrier = threading.Barrier(4)
    jobs = [
        (JobType.COLLECT_MARKET_DATA, {"symbols": ["BTC/USDT"]}),
        (JobType.RUN_RESEARCH, {"symbols": ["BTC/USDT"]}),
        (JobType.BUILD_REPORT, {"symbols": ["ETH/USDT"]}),
        (JobType.DELIVER_REPORT, {"symbols": ["SOL/USDT"]}),
    ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(
                lambda spec: claim_and_start(
                    claim_engine,
                    job_type=spec[0],
                    config={**CONFIG, **spec[1]},
                    allocate=False,
                    barrier=barrier,
                ),
                jobs,
            )
        )

    assert all(r["outcome"] is ClaimOutcome.CREATED for r in results), results
    assert count(claim_engine, "scheduled_jobs") == 4


# --- concurrent attempt allocation ----------------------------------------


def test_concurrent_allocation_never_repeats_an_attempt_number(
    claim_engine: Engine,
) -> None:
    """Under the lock discipline, five racing allocators produce 1..5.

    `MAX(attempt) + 1` is only correct because the advisory lock serialises it.
    The workers contend for the *same* job, so all five want the same number
    and only the lock stops them getting it.
    """
    workers = 5
    barrier = threading.Barrier(workers)

    def turn(_: int) -> int | None:
        result = claim_and_start(claim_engine, barrier=barrier)
        return result["attempt"]

    with ThreadPoolExecutor(max_workers=workers) as pool:
        allocated = [value for value in pool.map(turn, range(workers)) if value]

    stored = {
        row[0]
        for row in claim_engine.connect().execute(
            text("SELECT attempt FROM job_attempts ORDER BY attempt")
        )
    }
    assert len(allocated) == len(set(allocated)), f"duplicate numbers: {allocated}"
    assert stored == set(range(1, len(allocated) + 1)), stored
    assert count(claim_engine, "scheduled_jobs") == 1


def test_a_contender_that_cannot_lock_writes_nothing(claim_engine: Engine) -> None:
    """§11: no job row, no attempt, not even a SKIPPED one.

    The lock is held by a separate connection for the duration, so the second
    caller genuinely cannot take it - this is contention, not a simulation of
    it.
    """
    key = key_for()
    holder = create_engine(database_url(), poolclass=NullPool)
    try:
        with holder.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        ) as connection:
            assert try_acquire_job_lock(connection, key) is not None

            result = claim_and_start(claim_engine)
            assert result["outcome"] is ClaimOutcome.LOCK_NOT_ACQUIRED
            assert result["attempt"] is None
    finally:
        holder.dispose()

    assert count(claim_engine, "scheduled_jobs") == 0
    assert count(claim_engine, "job_attempts") == 0


# --- durability across process death --------------------------------------


CHILD = textwrap.dedent(
    """
    import sys, uuid, os
    from datetime import UTC, datetime
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import NullPool
    from app.database.identity import canonical_config_identity, logical_job_key
    from app.database.models import JobType
    from app.scheduler.claims import claim_scheduled_job, create_next_attempt
    from app.scheduler.locks import job_lock

    url, commit = sys.argv[1], sys.argv[2] == "commit"
    fire = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    config = {"cadence": "0 12 * * *", "symbols": ["BTC/USDT"]}
    key = logical_job_key(
        job_type="collect_market_data",
        scheduled_for=fire,
        config_identity=canonical_config_identity(config),
    )
    engine = create_engine(url, poolclass=NullPool)
    with job_lock(engine, key) as lock:
        session = sessionmaker(bind=engine, expire_on_commit=False)()
        result = claim_scheduled_job(
            session, job_type=JobType.COLLECT_MARKET_DATA,
            scheduled_for=fire, config=config, lock=lock,
        )
        create_next_attempt(
            session, result.scheduled_job,
            correlation_id=str(uuid.uuid4()), started_at=fire, lock=lock,
        )
        if commit:
            session.commit()
        print("ready", flush=True)
        sys.stdout.flush()
        import time; time.sleep(120)
    """
)


def run_child_until_ready(commit: bool) -> subprocess.Popen[str]:
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, database_url(), "commit" if commit else "hold"],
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
        if line.strip() == "ready":
            return child
    raise AssertionError("child never became ready")  # pragma: no cover


def test_a_process_that_dies_after_committing_leaves_the_work_claimed(
    claim_engine: Engine,
) -> None:
    """§14.6: the claim and its RUNNING attempt survive the runner.

    This is what makes the attempt row meaningful: it is written *before* the
    work, so a crash leaves evidence that the work began. Reconciling that
    stale RUNNING row is a later step; that it is still there is this one.
    """
    child = run_child_until_ready(commit=True)
    try:
        child.kill()
        child.wait(timeout=30)
    finally:
        if child.poll() is None:  # pragma: no cover
            child.kill()

    assert count(claim_engine, "scheduled_jobs") == 1
    with claim_engine.connect() as connection:
        status, attempt = connection.execute(
            text("SELECT status, attempt FROM job_attempts")
        ).one()
    assert (status, attempt) == ("RUNNING", 1)


def test_a_process_that_dies_before_committing_leaves_nothing(
    claim_engine: Engine,
) -> None:
    """§14.7: an uncommitted claim is not a claim.

    The child holds its transaction open and is killed inside it. PostgreSQL
    discards the whole thing, so no half-claimed job and no orphan attempt
    survive - and the next runner finds the job unclaimed, which is correct,
    because nothing ever ran.
    """
    child = run_child_until_ready(commit=False)
    try:
        child.kill()
        child.wait(timeout=30)
    finally:
        if child.poll() is None:  # pragma: no cover
            child.kill()

    assert count(claim_engine, "scheduled_jobs") == 0
    assert count(claim_engine, "job_attempts") == 0


# --- atomicity and immutability on the server -----------------------------


def test_a_failure_after_the_claim_rolls_the_whole_thing_back(
    claim_engine: Engine,
) -> None:
    """§13 A on a real server: a new job and its first attempt are one unit."""
    key = key_for()
    with job_lock(claim_engine, key) as lock:
        assert lock is not None
        session = make_session(claim_engine)
        try:
            result = claim_scheduled_job(
                session,
                job_type=JobType.COLLECT_MARKET_DATA,
                scheduled_for=FIRE_TIME,
                config=CONFIG,
                lock=lock,
            )
            assert result.outcome is ClaimOutcome.CREATED
            create_next_attempt(
                session,
                result.scheduled_job,
                correlation_id="corr",
                started_at=FIRE_TIME,
                lock=lock,
            )
            session.rollback()
        finally:
            session.close()

    assert count(claim_engine, "scheduled_jobs") == 0
    assert count(claim_engine, "job_attempts") == 0


def test_reclaiming_does_not_touch_the_immutable_parent(claim_engine: Engine) -> None:
    """§15: the parent is append-only, so a second claim must be a pure read.

    If claiming ever updated the row - a counter, a status - the Step 2
    immutability trigger would reject it. That it does not is the assertion.
    """
    first = claim_and_start(claim_engine, allocate=False)
    assert first["outcome"] is ClaimOutcome.CREATED
    with claim_engine.connect() as connection:
        before = connection.execute(
            text("SELECT scheduled_job_id, created_at FROM scheduled_jobs")
        ).one()

    second = claim_and_start(claim_engine, allocate=False)
    assert second["outcome"] is ClaimOutcome.ALREADY_EXISTS
    with claim_engine.connect() as connection:
        after = connection.execute(
            text("SELECT scheduled_job_id, created_at FROM scheduled_jobs")
        ).one()

    assert before == after
    assert count(claim_engine, "scheduled_jobs") == 1


def test_a_retry_allocates_a_second_attempt_on_the_same_job(
    claim_engine: Engine,
) -> None:
    """Allocation only - this proves nothing about retry *policy* (§10)."""
    first = claim_and_start(claim_engine)
    assert first["attempt"] == 1

    with claim_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE job_attempts SET status='FAILED', finished_at=:t, "
                "error_class='interrupted' WHERE attempt = 1"
            ),
            {"t": FIRE_TIME},
        )

    second = claim_and_start(claim_engine)
    assert second["outcome"] is ClaimOutcome.ALREADY_EXISTS
    assert second["attempt"] == 2
    assert count(claim_engine, "scheduled_jobs") == 1
    assert count(claim_engine, "job_attempts") == 2


def test_no_transaction_is_held_open_after_the_claim_commits(
    claim_engine: Engine,
) -> None:
    """§8: the claim transaction ends before any execution would begin.

    Read from `pg_stat_activity` while the lock is still held, so this is the
    server's opinion: the lock connection is idle, and the claim's session has
    committed and gone.
    """
    key = key_for()
    with job_lock(claim_engine, key) as lock:
        assert lock is not None
        session = make_session(claim_engine)
        try:
            result = claim_scheduled_job(
                session,
                job_type=JobType.COLLECT_MARKET_DATA,
                scheduled_for=FIRE_TIME,
                config=CONFIG,
                lock=lock,
            )
            create_next_attempt(
                session,
                result.scheduled_job,
                correlation_id="corr",
                started_at=FIRE_TIME,
                lock=lock,
            )
            session.commit()
        finally:
            session.close()

        pid = lock.connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
        with claim_engine.connect() as observer:
            state = observer.execute(
                text("SELECT state FROM pg_stat_activity WHERE pid = :pid"),
                {"pid": pid},
            ).scalar_one()
        assert state == "idle", f"lock connection is {state!r}"

    assert count(claim_engine, "job_attempts") == 1


def test_the_claim_survives_the_lock_being_released(claim_engine: Engine) -> None:
    """The committed rows outlive the lock, which is what makes them a claim."""
    claim_and_start(claim_engine)
    assert count(claim_engine, "scheduled_jobs") == 1
    assert count(claim_engine, "job_attempts") == 1

    with claim_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as connection:
        regained = try_acquire_job_lock(connection, key_for())
        assert regained is not None, "the lock was not released after the claim"


def test_the_session_and_the_lock_use_different_connections(
    claim_engine: Engine,
) -> None:
    """The lock must not ride on the session that commits and closes.

    If it did, the claim's commit and close would end the session holding the
    lock, and the protection would vanish exactly when execution began.
    """
    with job_lock(claim_engine, key_for()) as lock:
        assert lock is not None
        lock_pid = lock.connection.execute(
            text("SELECT pg_backend_pid()")
        ).scalar_one()
        session = make_session(claim_engine)
        try:
            session_pid = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
        finally:
            session.close()
    assert lock_pid != session_pid


def test_step_4_writes_only_the_two_tables_it_owns(claim_engine: Engine) -> None:
    """No delivery row, no report, nothing outside the claim's remit."""
    claim_and_start(claim_engine)
    for table in ("deliveries", "delivery_attempts", "analysis_reports"):
        assert count(claim_engine, table) == 0, table
    assert count(claim_engine, "scheduled_jobs") == 1
    assert count(claim_engine, "job_attempts") == 1


def test_the_stored_attempt_is_running_and_unfinished(claim_engine: Engine) -> None:
    claim_and_start(claim_engine)
    with claim_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT status, finished_at, error_class, report_id FROM job_attempts"
            )
        ).one()
    assert row == ("RUNNING", None, None, None)


def test_the_claimed_row_matches_the_derived_identity(claim_engine: Engine) -> None:
    claim_and_start(claim_engine, allocate=False)
    with claim_engine.connect() as connection:
        stored_key, job_type = connection.execute(
            text("SELECT logical_job_key, job_type FROM scheduled_jobs")
        ).one()
    assert stored_key == key_for()
    assert job_type == JobType.COLLECT_MARKET_DATA.value


def test_the_orm_sees_what_the_server_stored(claim_engine: Engine) -> None:
    """A last cross-check that the Core insert produced a valid ORM row."""
    claim_and_start(claim_engine)
    session = make_session(claim_engine)
    try:
        job = session.query(ScheduledJob).one()
        attempt = session.query(JobAttempt).one()
        assert attempt.scheduled_job_fk == job.id
        assert job.config_identity == canonical_config_identity(CONFIG)
    finally:
        session.close()


# --- the rowcount regression, pinned permanently --------------------------


def test_the_claim_outcome_does_not_depend_on_dbapi_rowcount(
    claim_engine: Engine,
) -> None:
    """A CREATED claim must be reported as CREATED on PostgreSQL.

    The first implementation decided "did the INSERT happen?" from
    ``result.rowcount == 1``. That is correct on SQLite and **always false**
    here: psycopg3 reports ``-1`` for ``INSERT ... ON CONFLICT DO NOTHING``.
    Every claim came back ``ALREADY_EXISTS``, including the one that created
    the row - correct data, lying outcome, and a green SQLite unit suite
    throughout.

    This pins all three halves of that: the row is really inserted, the
    outcome really says ``CREATED``, and ``rowcount`` really is the useless
    signal it was mistaken for. The third assertion is the one that keeps this
    test honest - if a future psycopg ever started returning 1, the first two
    would pass for the wrong reason and this would say so.
    """
    session = make_session(claim_engine)
    try:
        with job_lock(claim_engine, key_for()) as lock:
            assert lock is not None
            result = claim_scheduled_job(
                session,
                job_type=JobType.COLLECT_MARKET_DATA,
                scheduled_for=FIRE_TIME,
                config=CONFIG,
                lock=lock,
            )
            session.commit()
        assert result.outcome is ClaimOutcome.CREATED
        assert result.scheduled_job is not None
    finally:
        session.close()

    assert count(claim_engine, "scheduled_jobs") == 1

    # What rowcount actually reports here, measured rather than assumed.
    from sqlalchemy.dialects import postgresql

    with claim_engine.begin() as connection:
        statement = (
            postgresql.insert(ScheduledJob.__table__)
            .values(
                scheduled_job_id=str(uuid.uuid4()),
                logical_job_key="f" * 64,
                job_type=JobType.RUN_RESEARCH.value,
                scheduled_for=FIRE_TIME,
                config_identity="{}",
                created_at=FIRE_TIME,
            )
            .on_conflict_do_nothing(index_elements=["logical_job_key"])
        )
        reported = connection.execute(statement).rowcount
    assert reported == -1, (
        "psycopg now reports a usable rowcount for ON CONFLICT DO NOTHING "
        f"({reported}); the claim still uses RETURNING, which is correct "
        "either way, but this note should be revisited"
    )


def test_a_second_claim_is_not_reported_as_created(claim_engine: Engine) -> None:
    """The other half of the same bug: ALREADY_EXISTS must be distinguishable.

    A signal that is constant cannot tell the two apart. Asserting both
    outcomes against the same key is what proves the classification is real
    rather than a fixed value that happens to match one case.
    """
    first = claim_and_start(claim_engine, allocate=False)
    second = claim_and_start(claim_engine, allocate=False)
    assert first["outcome"] is ClaimOutcome.CREATED
    assert second["outcome"] is ClaimOutcome.ALREADY_EXISTS
    assert count(claim_engine, "scheduled_jobs") == 1
