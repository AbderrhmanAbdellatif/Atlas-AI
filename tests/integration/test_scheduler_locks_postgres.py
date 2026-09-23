"""The advisory lock, on the only engine that has one.

A lock is a claim about what happens when *two* things run at once, so almost
nothing here can be shown with a single connection, and none of it can be shown
with a mock. Every contention case below uses two real connections, and the
process-death case uses a real second process that is killed - because the
guarantee being tested is precisely that PostgreSQL cleans up after a runner
that did not get the chance to clean up after itself.

These tests deliberately do **not** touch any Phase 6 table. Step 3 is locking
and nothing else; a test that inserted a `scheduled_job` to make the lock look
useful would be testing the claim logic that does not exist yet.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.pool import NullPool

from app.scheduler.locks import (
    LockReentrancyError,
    job_lock,
    lock_key,
    release_job_lock,
    try_acquire_job_lock,
)
from tests.integration.conftest import database_url

pytestmark = pytest.mark.integration

PROJECT_ROOT = Path(__file__).resolve().parents[2]

KEY_ONE = "1" * 64
KEY_TWO = "2" * 64


@pytest.fixture
def lock_engine() -> Iterator[Engine]:
    """A ``NullPool`` engine, so ``close()`` really ends the session.

    This matters more than it looks. A pooled connection that is closed goes
    back to the pool with its PostgreSQL *session* still alive - and a
    session-level advisory lock outlives every transaction on that session, so
    it would still be held. With ``NullPool`` the DBAPI connection is really
    closed, which is what makes "closing releases the lock" a statement about
    PostgreSQL rather than about SQLAlchemy's pool.
    """
    engine = create_engine(database_url(), poolclass=NullPool)
    yield engine
    engine.dispose()


@pytest.fixture
def other_engine() -> Iterator[Engine]:
    engine = create_engine(database_url(), poolclass=NullPool)
    yield engine
    engine.dispose()


def advisory_locks_held(engine: Engine) -> set[int]:
    """Every advisory lock on this database, read from the server's own view."""
    with engine.connect() as connection:
        return {
            int(row[0])
            for row in connection.execute(
                text(
                    "SELECT ((classid::bigint << 32) | objid::bigint) FROM pg_locks "
                    "WHERE locktype = 'advisory'"
                )
            )
        }


# --- 1-4: acquisition, contention, independence, release ------------------


def test_1_the_first_acquisition_succeeds(lock_engine: Engine) -> None:
    with lock_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as connection:
        handle = try_acquire_job_lock(connection, KEY_ONE)
        assert handle is not None
        assert handle.lock_key == lock_key(KEY_ONE)
        assert handle.connection is connection
        assert release_job_lock(handle) is True


def test_2_the_same_key_on_a_second_connection_fails_immediately(
    lock_engine: Engine, other_engine: Engine
) -> None:
    """And *immediately*: a runner that cannot get the lock never queues.

    Waiting would build a backlog of work whose moment has already passed -
    the next fire time is a better answer than a late execution of this one.
    """
    with lock_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as owner:
        assert try_acquire_job_lock(owner, KEY_ONE) is not None

        with other_engine.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        ) as contender:
            import time

            started = time.monotonic()
            assert try_acquire_job_lock(contender, KEY_ONE) is None
            assert time.monotonic() - started < 2.0, "pg_try_advisory_lock blocked"


def test_3_a_different_key_succeeds_on_a_second_connection(
    lock_engine: Engine, other_engine: Engine
) -> None:
    """Locking one job must not serialise unrelated jobs."""
    with lock_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as owner:
        assert try_acquire_job_lock(owner, KEY_ONE) is not None

        with other_engine.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        ) as second:
            other = try_acquire_job_lock(second, KEY_TWO)
            assert other is not None
            assert other.lock_key != lock_key(KEY_ONE)
            assert release_job_lock(other) is True


def test_4_release_lets_another_connection_acquire(
    lock_engine: Engine, other_engine: Engine
) -> None:
    with lock_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as owner:
        handle = try_acquire_job_lock(owner, KEY_ONE)
        assert handle is not None

        with other_engine.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        ) as contender:
            assert try_acquire_job_lock(contender, KEY_ONE) is None
            assert release_job_lock(handle) is True
            regained = try_acquire_job_lock(contender, KEY_ONE)
            assert regained is not None
            assert release_job_lock(regained) is True


# --- 5: the session dying releases the lock -------------------------------


def test_5_closing_the_connection_releases_the_lock(
    lock_engine: Engine, other_engine: Engine
) -> None:
    connection = lock_engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    assert try_acquire_job_lock(connection, KEY_ONE) is not None
    connection.close()  # NullPool: the DBAPI connection really closes

    with other_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as contender:
        handle = try_acquire_job_lock(contender, KEY_ONE)
        assert handle is not None, "a closed session must not keep holding a lock"
        assert release_job_lock(handle) is True


def test_5b_a_killed_process_releases_the_lock(other_engine: Engine) -> None:
    """The real crash case, with a real process, killed rather than asked.

    This is the guarantee that removes the need for a lease on the *lock*
    (docs/phase-6.md §9.4): a runner that dies mid-job cannot leave the job
    locked forever, because the lock belongs to a connection and the
    connection dies with the process. Nothing in Atlas performs that cleanup,
    so nothing in Atlas can fail to.
    """
    script = textwrap.dedent(
        """
        import sys, time
        from sqlalchemy import create_engine
        from sqlalchemy.pool import NullPool
        from app.scheduler.locks import try_acquire_job_lock
        engine = create_engine(sys.argv[1], poolclass=NullPool)
        connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
        assert try_acquire_job_lock(connection, sys.argv[2]) is not None
        print("locked", flush=True)
        time.sleep(120)
        """
    )
    child = subprocess.Popen(
        [sys.executable, "-c", script, database_url(), KEY_ONE],
        cwd=PROJECT_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=os.environ.copy(),
    )
    try:
        assert child.stdout is not None
        # The child also emits structlog lines on stdout, so scan for the
        # marker rather than assuming it is the first thing written.
        for _ in range(50):
            line = child.stdout.readline()
            if not line:
                raise AssertionError(f"child exited early: {child.stderr.read()}")
            if line.strip() == "locked":
                break
        else:  # pragma: no cover - only if the child never locks
            raise AssertionError(f"child never locked: {child.stderr.read()}")

        with other_engine.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        ) as contender:
            assert try_acquire_job_lock(contender, KEY_ONE) is None

        child.kill()
        child.wait(timeout=30)

        # The server notices the dropped connection and drops its locks with
        # it; give it a moment rather than assuming it is instantaneous.
        import time

        deadline = time.monotonic() + 30
        while True:
            with other_engine.connect().execution_options(
                isolation_level="AUTOCOMMIT"
            ) as contender:
                handle = try_acquire_job_lock(contender, KEY_ONE)
                if handle is not None:
                    assert release_job_lock(handle) is True
                    break
            assert time.monotonic() < deadline, "a dead process kept the lock"
            time.sleep(0.5)
    finally:
        if child.poll() is None:  # pragma: no cover - only if an assert fired
            child.kill()
            child.wait(timeout=30)


# --- 6: a different session cannot release someone else's lock ------------


def test_6_another_connection_cannot_unlock_the_owners_lock(
    lock_engine: Engine, other_engine: Engine
) -> None:
    """PostgreSQL refuses, and the API will not even let you phrase it.

    ``release_job_lock`` takes a handle, and a handle carries the connection
    that owns it, so releasing "someone else's" lock is not an expressible
    call. The raw SQL below is therefore the only way to attempt it - and the
    server declines, returning false and leaving the owner in possession.
    """
    with lock_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as owner:
        handle = try_acquire_job_lock(owner, KEY_ONE)
        assert handle is not None

        with other_engine.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        ) as thief:
            unlocked = thief.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": handle.lock_key}
            ).scalar_one()
            assert unlocked is False

            # The owner still owns it, and the thief still cannot have it.
            assert try_acquire_job_lock(thief, KEY_ONE) is None

            assert release_job_lock(handle) is True
            regained = try_acquire_job_lock(thief, KEY_ONE)
            assert regained is not None
            assert release_job_lock(regained) is True


# --- 7: exceptions release the lock ---------------------------------------


def test_7_an_exception_inside_the_context_releases_the_lock(
    lock_engine: Engine, other_engine: Engine
) -> None:
    """And the exception is re-raised untouched, not swallowed."""

    class SyntheticFailure(RuntimeError):
        pass

    with pytest.raises(SyntheticFailure), job_lock(lock_engine, KEY_ONE) as handle:
        assert handle is not None
        raise SyntheticFailure("the job blew up")

    assert lock_key(KEY_ONE) not in advisory_locks_held(other_engine)
    with other_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as contender:
        handle = try_acquire_job_lock(contender, KEY_ONE)
        assert handle is not None, "an exception must not strand the lock"
        assert release_job_lock(handle) is True


def test_7b_the_context_manager_releases_on_the_ordinary_path(
    lock_engine: Engine, other_engine: Engine
) -> None:
    with job_lock(lock_engine, KEY_ONE) as handle:
        assert handle is not None
        assert lock_key(KEY_ONE) in advisory_locks_held(other_engine)
    assert lock_key(KEY_ONE) not in advisory_locks_held(other_engine)


def test_7c_the_body_runs_when_the_lock_was_not_acquired(
    lock_engine: Engine, other_engine: Engine
) -> None:
    """``None`` is a normal outcome the caller must be able to see and handle.

    The runner turns it into a ``SKIPPED`` attempt with ``lock_not_acquired``;
    it is not an error and must not be raised as one.
    """
    with other_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as owner:
        assert try_acquire_job_lock(owner, KEY_ONE) is not None
        seen = []
        with job_lock(lock_engine, KEY_ONE) as handle:
            seen.append(handle)
        assert seen == [None]


# --- 8: no transaction is held open just because a lock is held ----------


def test_8_no_transaction_remains_open_while_the_lock_is_held(
    lock_engine: Engine, other_engine: Engine
) -> None:
    """The whole reason for session-level locks over ``pg_advisory_xact_lock``.

    Read from ``pg_stat_activity``, from *another* connection, so this is the
    server's opinion of the lock connection and not the driver's. An "idle in
    transaction" backend here would mean the work - collection, research,
    report building, a network send - runs with a transaction pinned open for
    its whole duration, which is exactly what §9.2 rejected.

    Note what is deliberately *not* asserted: SQLAlchemy's
    ``Connection.in_transaction()``. Under ``AUTOCOMMIT`` it reports ``True``,
    because it describes SQLAlchemy's own logical block, not a transaction on
    the server - the DBAPI is in autocommit and PostgreSQL has none open. The
    question that matters is the server's, so the server is the one asked, in
    two independent ways: its backend state, and whether a transaction id has
    been assigned.
    """
    with job_lock(lock_engine, KEY_ONE) as handle:
        assert handle is not None
        pid = handle.connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
        assigned = handle.connection.execute(
            text("SELECT txid_current_if_assigned()")
        ).scalar_one()
        assert assigned is None, f"a transaction id was assigned: {assigned}"

        with other_engine.connect() as observer:
            state = observer.execute(
                text("SELECT state FROM pg_stat_activity WHERE pid = :pid"),
                {"pid": pid},
            ).scalar_one()

        assert state == "idle", f"lock connection is {state!r}, expected 'idle'"
        # And the lock really is held while that is true.
        assert lock_key(KEY_ONE) in advisory_locks_held(other_engine)


# --- 9: the key is the same in a fresh process ---------------------------


def test_9_the_lock_key_is_identical_in_a_fresh_process(lock_engine: Engine) -> None:
    """Two runners agree on which lock to contend for, or they do not contend.

    Computed in a separate interpreter with a different hash seed, and compared
    with what this process would use *and* with what the server reports it
    locked.
    """
    script = "from app.scheduler.locks import lock_key; print(lock_key('" + KEY_ONE + "'))"
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PYTHONHASHSEED": "31337"},
    )
    from_child = int(result.stdout.strip())
    assert from_child == lock_key(KEY_ONE)

    with job_lock(lock_engine, KEY_ONE) as handle:
        assert handle is not None
        assert handle.lock_key == from_child
        with lock_engine.connect() as observer:
            held = {
                int(row[0])
                for row in observer.execute(
                    text(
                        "SELECT ((classid::bigint << 32) | objid::bigint) "
                        "FROM pg_locks WHERE locktype = 'advisory'"
                    )
                )
            }
    assert from_child in held


# --- reentrancy policy: refused, not counted -----------------------------


def test_a_second_acquisition_on_one_connection_is_refused(
    lock_engine: Engine,
) -> None:
    """The documented policy (§6 of the module), asserted rather than implied.

    PostgreSQL would grant this: advisory locks are session-reentrant and keep
    a counter, so two acquisitions need two unlocks. That accounting is a
    liability in application code - one exception unwinding one level leaves
    the lock held for the life of the connection, and nothing in the system
    would ever notice. So the handle abstraction refuses the second
    acquisition outright, which turns a silent leak into a loud error at the
    point where the mistake was made.
    """
    with lock_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as connection:
        handle = try_acquire_job_lock(connection, KEY_ONE)
        assert handle is not None

        with pytest.raises(LockReentrancyError, match="already holds the lock"):
            try_acquire_job_lock(connection, KEY_ONE)

        # One acquisition, therefore one release, therefore no lock left.
        assert release_job_lock(handle) is True
        with lock_engine.connect() as observer:
            remaining = {
                int(row[0])
                for row in observer.execute(
                    text(
                        "SELECT ((classid::bigint << 32) | objid::bigint) "
                        "FROM pg_locks WHERE locktype = 'advisory'"
                    )
                )
            }
        assert lock_key(KEY_ONE) not in remaining


def test_a_different_key_on_the_same_connection_is_allowed(
    lock_engine: Engine,
) -> None:
    """The refusal is per key, not per connection."""
    with lock_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as connection:
        first = try_acquire_job_lock(connection, KEY_ONE)
        second = try_acquire_job_lock(connection, KEY_TWO)
        assert first is not None and second is not None
        assert release_job_lock(first) is True
        assert release_job_lock(second) is True


def test_a_key_can_be_taken_again_after_it_is_released(lock_engine: Engine) -> None:
    """The bookkeeping is cleared by the release, not left behind."""
    with lock_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as connection:
        for _ in range(3):
            handle = try_acquire_job_lock(connection, KEY_ONE)
            assert handle is not None
            assert release_job_lock(handle) is True


# --- step 3 wrote nothing ------------------------------------------------


def test_locking_touches_no_phase_6_table(pg_schema: Engine) -> None:
    """Step 3 is locking only: no claim, no attempt, no reconciliation."""
    with job_lock(pg_schema, KEY_ONE) as handle:
        assert handle is not None

    with pg_schema.connect() as connection:
        for table in (
            "scheduled_jobs",
            "job_attempts",
            "deliveries",
            "delivery_attempts",
        ):
            count = connection.execute(
                text(f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed names
            ).scalar_one()
            assert count == 0, table
