"""The safety invariant, on a real pool: a lock-owning session is never pooled.

``test_scheduler_locks_postgres.py`` proves the lock works. This file proves
the thing that goes wrong when it *doesn't* work cleanly - that a connection
which may still own an advisory lock is destroyed rather than handed back.

Why ``QueuePool`` with ``pool_size=1, max_overflow=0`` and not ``NullPool``:
with ``NullPool`` every connection is closed for real, so the bug under test
cannot occur and a green run would mean nothing. A pool of exactly one makes
reuse *observable* - the next checkout is either the same PostgreSQL backend or
a new one, and the backend PID says which. That is the whole measurement.

Every case here asserts the same three things, because any one of them alone
could pass while the lock is still stranded:

1. a **contender on a separate engine can acquire the key** - the lock is
   genuinely gone from the server, not merely forgotten locally;
2. the **next checkout from the original pool has a different backend PID** -
   the suspect session was destroyed rather than reused;
3. **no advisory lock remains** in ``pg_locks`` - nothing invisible is held.
"""

from __future__ import annotations

import textwrap
from collections.abc import Callable, Iterator

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.pool import NullPool, QueuePool

from app.scheduler import locks as locks_module
from app.scheduler.locks import (
    LockReentrancyError,
    job_lock,
    lock_key,
    release_job_lock,
    try_acquire_job_lock,
)
from tests.integration.conftest import database_url

pytestmark = pytest.mark.integration

KEY = "5" * 64


class SyntheticFailure(RuntimeError):
    """Raised on purpose, at a chosen instant. Never a real fault."""


@pytest.fixture
def pooled_engine() -> Iterator[Engine]:
    """One pooled connection, no overflow: reuse is visible or it is not."""
    engine = create_engine(
        database_url(), poolclass=QueuePool, pool_size=1, max_overflow=0
    )
    yield engine
    engine.dispose()


@pytest.fixture
def contender() -> Iterator[Engine]:
    """A separate engine, so acquiring proves the server released the lock."""
    engine = create_engine(database_url(), poolclass=NullPool)
    yield engine
    engine.dispose()


def backend_pid(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text("SELECT pg_backend_pid()")).scalar_one())


def advisory_locks(engine: Engine) -> set[int]:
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


def assert_session_was_destroyed(
    pooled_engine: Engine, contender: Engine, previous_pid: int
) -> None:
    """The three independent checks. Any one alone could pass while stranded."""
    # 1. the server really released it
    with contender.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as connection:
        handle = try_acquire_job_lock(connection, KEY)
        assert handle is not None, "the lock is still held by the discarded session"
        assert release_job_lock(handle) is True

    # 2. the suspect backend is not what the pool hands out next
    assert backend_pid(pooled_engine) != previous_pid, (
        "the pool returned the same PostgreSQL backend that may have owned the lock"
    )

    # 3. nothing invisible remains
    assert lock_key(KEY) not in advisory_locks(contender)


def assert_no_connection_leak(pooled_engine: Engine) -> None:
    """A pool of one must still be usable, i.e. nothing was checked out forever."""
    with pooled_engine.connect() as connection:
        assert connection.execute(text("SELECT 1")).scalar_one() == 1


# --- P6S3-01: the acquisition outcome was never established ---------------


def test_a_failure_after_the_lock_statement_destroys_the_session(
    pooled_engine: Engine, contender: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window between PostgreSQL granting the lock and a handle existing.

    ``pg_try_advisory_lock`` has already run and returned true; the failure is
    injected after it, where the bookkeeping and the handle are built. The old
    code produced ``handle is None`` here, so its cleanup concluded there was
    nothing to release and closed the connection - handing a lock-owning
    session straight back to the pool, where the lock became unreachable.
    """
    owner_pid = backend_pid(pooled_engine)

    def explode(*args: object, **kwargs: object) -> None:
        raise SyntheticFailure("after pg_try_advisory_lock, before the handle")

    monkeypatch.setattr(locks_module, "LockHandle", explode)

    with pytest.raises(SyntheticFailure), job_lock(pooled_engine, KEY):
        pytest.fail("the body must not run when acquisition failed")

    monkeypatch.undo()
    assert_session_was_destroyed(pooled_engine, contender, owner_pid)
    assert_no_connection_leak(pooled_engine)


@pytest.mark.parametrize(
    "failure", [SyntheticFailure, KeyboardInterrupt, SystemExit], ids=lambda f: f.__name__
)
def test_any_base_exception_during_acquisition_destroys_the_session(
    pooled_engine: Engine,
    contender: Engine,
    monkeypatch: pytest.MonkeyPatch,
    failure: type[BaseException],
) -> None:
    """Including the two that arrive exactly when cleanup is least likely to run.

    ``KeyboardInterrupt`` and ``SystemExit`` do not derive from ``Exception``,
    so a handler that caught ``Exception`` would let them through untouched -
    with the lock granted and nothing recorded.
    """
    owner_pid = backend_pid(pooled_engine)

    def explode(*args: object, **kwargs: object) -> None:
        raise failure("during acquisition")

    monkeypatch.setattr(locks_module, "LockHandle", explode)

    with pytest.raises(failure), job_lock(pooled_engine, KEY):
        pytest.fail("the body must not run when acquisition failed")

    monkeypatch.undo()
    assert_session_was_destroyed(pooled_engine, contender, owner_pid)
    assert_no_connection_leak(pooled_engine)


def test_a_refused_acquisition_keeps_the_connection_poolable(
    pooled_engine: Engine, contender: Engine
) -> None:
    """The other half of the rule: certainty in *either* direction is safe.

    When another session owns the lock, this one was granted nothing, so there
    is nothing to be uncertain about and the connection must be reused - a
    scheduler that discarded a connection on every contended tick would churn
    connections for no reason.
    """
    with contender.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as owner:
        assert try_acquire_job_lock(owner, KEY) is not None
        pid_before = backend_pid(pooled_engine)
        with job_lock(pooled_engine, KEY) as handle:
            assert handle is None
        assert backend_pid(pooled_engine) == pid_before, (
            "a connection that acquired nothing was needlessly discarded"
        )


def test_a_clean_release_keeps_the_connection_poolable(
    pooled_engine: Engine, contender: Engine
) -> None:
    pid_before = backend_pid(pooled_engine)
    with job_lock(pooled_engine, KEY) as handle:
        assert handle is not None
    assert backend_pid(pooled_engine) == pid_before
    assert lock_key(KEY) not in advisory_locks(contender)


# --- P6S3-02: cleanup did not complete -----------------------------------


@pytest.mark.parametrize(
    "failure", [SyntheticFailure, KeyboardInterrupt, SystemExit], ids=lambda f: f.__name__
)
def test_a_failure_before_the_unlock_destroys_the_session(
    pooled_engine: Engine,
    contender: Engine,
    monkeypatch: pytest.MonkeyPatch,
    failure: type[BaseException],
) -> None:
    """The unlock never reaches PostgreSQL, so the lock is certainly still held.

    The old cleanup caught ``Exception``. ``KeyboardInterrupt`` and
    ``SystemExit`` went straight past it to the ``close()``, returning a
    session that definitely owned a lock into the pool - and those two arrive
    precisely when a process is being shut down, which is when this matters
    most.
    """
    owner_pid = backend_pid(pooled_engine)

    def explode(handle: object) -> bool:
        raise failure("before pg_advisory_unlock was sent")

    with pytest.raises(failure), job_lock(pooled_engine, KEY) as handle:
        assert handle is not None
        monkeypatch.setattr(locks_module, "release_job_lock", explode)

    monkeypatch.undo()
    assert_session_was_destroyed(pooled_engine, contender, owner_pid)
    assert_no_connection_leak(pooled_engine)


def test_an_unlock_that_returns_false_destroys_the_session(
    pooled_engine: Engine, contender: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``false`` means this session does not hold what we thought it held.

    That is not a clean outcome - it is a disagreement about ownership - so the
    session is destroyed rather than trusted.
    """
    owner_pid = backend_pid(pooled_engine)

    real_release = locks_module.release_job_lock

    def release_then_lie(handle: object) -> bool:
        real_release(handle)  # genuinely release, so the server is left tidy
        return False

    with job_lock(pooled_engine, KEY) as handle:
        assert handle is not None
        monkeypatch.setattr(locks_module, "release_job_lock", release_then_lie)

    monkeypatch.undo()
    assert_session_was_destroyed(pooled_engine, contender, owner_pid)
    assert_no_connection_leak(pooled_engine)


# --- exception precedence -------------------------------------------------


def test_the_body_error_survives_a_cleanup_failure(
    pooled_engine: Engine, contender: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two exceptions, one outcome: the caller hears why *its* work failed.

    Letting the cleanup failure win would replace "the research job blew up"
    with "unlocking went wrong", which is true but useless - and the original
    cause would be gone from the traceback.
    """
    owner_pid = backend_pid(pooled_engine)

    class BodyError(RuntimeError):
        pass

    def explode(handle: object) -> bool:
        raise SyntheticFailure("cleanup also failed")

    with pytest.raises(BodyError) as raised, job_lock(pooled_engine, KEY) as handle:
        assert handle is not None
        monkeypatch.setattr(locks_module, "release_job_lock", explode)
        raise BodyError("the job blew up")

    monkeypatch.undo()
    # The cleanup failure is not lost - it is attached as context.
    assert any("releasing the advisory lock also failed" in note
               for note in getattr(raised.value, "__notes__", []))
    assert_session_was_destroyed(pooled_engine, contender, owner_pid)


@pytest.mark.parametrize(
    "failure", [KeyboardInterrupt, SystemExit], ids=lambda f: f.__name__
)
def test_a_cleanup_base_exception_propagates_when_the_body_succeeded(
    pooled_engine: Engine,
    contender: Engine,
    monkeypatch: pytest.MonkeyPatch,
    failure: type[BaseException],
) -> None:
    """Nothing else is in flight, so the cleanup failure is the caller's news.

    And it propagates as itself: a ``SystemExit`` converted into a
    ``RuntimeError`` would stop an interpreter shutdown that was asked for.
    """
    owner_pid = backend_pid(pooled_engine)

    def explode(handle: object) -> bool:
        raise failure("cleanup failed after a successful body")

    with pytest.raises(failure), job_lock(pooled_engine, KEY) as handle:
        assert handle is not None
        monkeypatch.setattr(locks_module, "release_job_lock", explode)

    monkeypatch.undo()
    assert_session_was_destroyed(pooled_engine, contender, owner_pid)


def test_a_body_error_alone_still_releases_cleanly(
    pooled_engine: Engine, contender: Engine
) -> None:
    """When only the body fails, the lock is released normally and pooled."""
    pid_before = backend_pid(pooled_engine)

    with pytest.raises(SyntheticFailure), job_lock(pooled_engine, KEY) as handle:
        assert handle is not None
        raise SyntheticFailure("the job blew up")

    assert backend_pid(pooled_engine) == pid_before, (
        "a clean release must not discard the connection"
    )
    assert lock_key(KEY) not in advisory_locks(contender)


# --- reentrancy is unchanged by the remediation ---------------------------


def test_reentrancy_is_still_refused_and_does_not_increment_the_lock(
    pooled_engine: Engine, contender: Engine
) -> None:
    """P6S3 must not have quietly turned the refusal into a counted acquisition.

    The refusal happens before any SQL is issued, so PostgreSQL's internal
    count is untouched - which is what makes **one** release sufficient. If the
    second acquisition had reached the server, one unlock would leave the lock
    still held and the contender below would fail.
    """
    with pooled_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as connection:
        handle = try_acquire_job_lock(connection, KEY)
        assert handle is not None

        with pytest.raises(LockReentrancyError, match="already holds the lock"):
            try_acquire_job_lock(connection, KEY)

        assert release_job_lock(handle) is True

    assert lock_key(KEY) not in advisory_locks(contender)
    with contender.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as second:
        regained = try_acquire_job_lock(second, KEY)
        assert regained is not None, "one release did not fully free the lock"
        assert release_job_lock(regained) is True


def test_the_refusal_leaves_the_connection_usable(pooled_engine: Engine) -> None:
    """A refused reentrant acquisition is a caller bug, not a session fault.

    The session held a valid lock before and still does, so it must not be
    discarded - that would turn a programming error into a dropped connection.
    """
    with pooled_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as connection:
        pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
        handle = try_acquire_job_lock(connection, KEY)
        assert handle is not None
        with pytest.raises(LockReentrancyError):
            try_acquire_job_lock(connection, KEY)
        assert (
            connection.execute(text("SELECT pg_backend_pid()")).scalar_one() == pid
        ), "the connection was discarded by a refusal that issued no SQL"
        assert release_job_lock(handle) is True


# --- the invalidation actually ends the backend ---------------------------


def test_invalidation_ends_the_postgres_backend(
    pooled_engine: Engine, contender: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Proved against ``pg_stat_activity``, not against an application flag.

    A boolean that says "this is unsafe" protects nothing if the operating
    system socket is still open and the backend still alive holding the lock.
    """
    owner_pid = backend_pid(pooled_engine)

    def explode(handle: object) -> bool:
        raise SyntheticFailure("cleanup failed")

    with pytest.raises(SyntheticFailure), job_lock(pooled_engine, KEY) as handle:
        assert handle is not None
        monkeypatch.setattr(locks_module, "release_job_lock", explode)
    monkeypatch.undo()

    with contender.connect() as connection:
        alive = connection.execute(
            text("SELECT count(*) FROM pg_stat_activity WHERE pid = :pid"),
            {"pid": owner_pid},
        ).scalar_one()
    assert alive == 0, f"backend {owner_pid} is still running after invalidation"


# --- P6S3-R01: the ownership handoff -------------------------------------
#
# The window these cover is not inside the acquisition helper; it is *between*
# two frames. The helper can know the lock was granted and still be interrupted
# on its way out, after its own cleanup has decided everything is fine but
# before the caller's variable is bound. At that instant the server owns a
# lock, the helper has finished, the caller has no handle and no cleanup
# installed - and a `finally: connection.close()` puts the owner in the pool.
#
# No amount of exception handling inside the helper closes that gap, which is
# why the ownership record lives in the scope that owns the connection and is
# written by the helper *before* it returns.


def interrupt_at_line(
    function: object, needle: str, failure: BaseException, occurrence: int = 0
) -> Callable[[], object]:
    """A tracer that raises at one exact source line of one exact function.

    Line tracing rather than a monkeypatch, because the point being tested is a
    moment *between* two statements - there is no callable to patch there, and
    patching either neighbour would move the injection somewhere else.
    """
    import inspect
    import sys

    lines, start = inspect.getsourcelines(function)
    matches = [index for index, line in enumerate(lines) if line.strip() == needle]
    # `occurrence` because some of these statements appear on more than one
    # branch: `settled = True` closes both the refused and the granted path,
    # and taking the first blindly would arm the tracer on a line the granted
    # path never executes - a test that silently injects nothing.
    assert len(matches) > occurrence, (needle, len(matches))
    target = start + matches[occurrence]
    seen: dict[str, object] = {}

    def tracer(frame: object, event: str, arg: object) -> object:
        if (
            frame.f_code is function.__code__  # type: ignore[attr-defined]
            and event == "line"
            and frame.f_lineno == target
        ):
            connection = frame.f_locals.get("connection")
            if connection is not None:
                seen["pid"] = (
                    connection.connection.driver_connection.info.backend_pid
                )
            seen["line"] = target
            raise failure
        return tracer

    tracer.seen = seen  # type: ignore[attr-defined]
    sys.settrace(tracer)
    return tracer


@pytest.mark.parametrize(
    ("needle", "occurrence"),
    [
        ("acquired = bool(", 0),        # B/C: statement out, no answer yet
        ("record.mark_granted()", 0),   # C/D: granted, nothing else recorded
        ("held.add(key)", 0),           # D: recorded, bookkeeping not done
        ("record.handle = handle", 0),  # E: handle built, not yet attached
        ("settled = True", 1),          # F: all done, not yet returned
        ("return handle", 0),           # G: the handoff itself - P6S3-R01
    ],
)
def test_an_interruption_anywhere_in_the_handoff_cannot_pool_the_owner(
    pooled_engine: Engine, contender: Engine, needle: str, occurrence: int
) -> None:
    """Every meaningful boundary from "statement sent" to "caller has it".

    Each is a distinct instant at which the server may own the lock while
    Python's picture of it is incomplete. The only acceptable outcome at every
    one of them is that the session does not survive into the pool.
    """
    import sys

    from app.scheduler.locks import try_acquire_job_lock as acquire

    owner_pid = backend_pid(pooled_engine)
    failure = KeyboardInterrupt(f"synthetic interrupt at {needle!r}")
    body_ran = False
    previous = sys.gettrace()
    interrupt_at_line(acquire, needle, failure, occurrence)
    try:
        with pytest.raises(KeyboardInterrupt) as caught, job_lock(pooled_engine, KEY):
            body_ran = True
    finally:
        sys.settrace(previous)

    assert caught.value is failure, "the original interrupt must propagate"
    assert not body_ran, "the protected body ran after an interrupted acquisition"
    assert_session_was_destroyed(pooled_engine, contender, owner_pid)
    assert_no_connection_leak(pooled_engine)


def test_a_refused_acquisition_is_still_poolable_after_the_change(
    pooled_engine: Engine, contender: Engine
) -> None:
    """The efficiency half of the rule, re-asserted against the new machinery.

    A conclusive `false` from PostgreSQL means nothing was granted, so the
    connection is provably clean. Invalidating on every contended tick would
    cost a reconnection each time two runners overlap, which is the normal
    case, not the exceptional one.
    """
    with contender.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as owner:
        assert try_acquire_job_lock(owner, KEY) is not None
        pid_before = backend_pid(pooled_engine)
        for _ in range(3):
            with job_lock(pooled_engine, KEY) as handle:
                assert handle is None
        assert backend_pid(pooled_engine) == pid_before


def test_cleanup_does_not_consult_the_handle_to_decide_ownership() -> None:
    """P6S3-R01 §3, asserted structurally: no `if handle is None` in cleanup.

    A handle is application bookkeeping. PostgreSQL can own a lock before
    Python has a usable handle for it, so a handle's absence is not evidence
    that no lock exists - and the old cleanup used exactly that as its test.
    """
    import ast
    import inspect

    from app.scheduler import locks as module

    source = inspect.getsource(module.job_lock)
    tree = ast.parse(textwrap.dedent(source))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Compare)
            and isinstance(node.left, ast.Name)
            and node.left.id == "handle"
            and any(isinstance(op, (ast.Is, ast.IsNot)) for op in node.ops)
        ):
            raise AssertionError(
                "job_lock decides cleanup from `handle is/is not None`; "
                "ownership must come from the record"
            )


# --- P6S3-F01: the public helper, called directly -------------------------
#
# `job_lock` closes the inter-frame handoff by keeping the ownership record in
# the scope that owns the connection. A caller of the plain two-argument helper
# has no such scope - so the helper itself must be safe, or a granted lock
# escapes into the pool the moment anything between the server's "yes" and the
# `return` goes wrong. `LockHandle` construction is the obvious candidate, but
# it is only the most reachable point on a stretch that must be safe end to end.


@pytest.mark.parametrize(
    "failure", [SyntheticFailure, KeyboardInterrupt, SystemExit], ids=lambda f: f.__name__
)
def test_the_direct_helper_invalidates_when_the_handle_cannot_be_built(
    pooled_engine: Engine, contender: Engine, monkeypatch: pytest.MonkeyPatch,
    failure: type[BaseException],
) -> None:
    """The lock is provably held when the constructor fails, and must not survive.

    The patched constructor asserts the server has actually granted the lock
    before raising, so this is not a test of a hypothetical state: at the
    moment of the failure PostgreSQL is holding it, and only this function
    knows.
    """
    connection = pooled_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    )
    pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()

    def failed_constructor(**kwargs: object) -> None:
        assert lock_key(KEY) in advisory_locks(contender), (
            "the test must fail with the lock genuinely held, or it proves nothing"
        )
        raise failure("synthetic direct-helper constructor failure")

    monkeypatch.setattr(locks_module, "LockHandle", failed_constructor)
    try:
        with pytest.raises(failure):
            try_acquire_job_lock(connection, KEY)
    finally:
        monkeypatch.undo()
        connection.close()

    assert_session_was_destroyed(pooled_engine, contender, pid)
    assert_no_connection_leak(pooled_engine)


@pytest.mark.parametrize(
    ("needle", "occurrence"),
    [
        ("acquired = bool(", 0),        # after SQL / during result processing
        ("record.mark_granted()", 0),   # before the grant is recorded
        ("held.add(key)", 0),           # after mark_granted
        ("record.handle = handle", 0),  # after construction
        ("settled = True", 1),          # immediately before the return
        ("return handle", 0),           # the return itself
    ],
)
def test_the_direct_helper_invalidates_at_every_uncertain_boundary(
    pooled_engine: Engine, contender: Engine, needle: str, occurrence: int
) -> None:
    """Every point from "statement sent" to "about to return", via the helper.

    `job_lock` is not involved. Each of these is an instant at which the server
    may own the lock and the plain helper is the only thing that knows, so each
    must end the session rather than let the caller close it into the pool.

    The one exception is a *confirmed refusal*, covered separately: nothing was
    granted, so nothing needs undoing.
    """
    import sys

    from app.scheduler.locks import try_acquire_job_lock as acquire

    connection = pooled_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    )
    pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
    failure = KeyboardInterrupt(f"synthetic direct-helper interrupt at {needle!r}")
    previous = sys.gettrace()
    interrupt_at_line(acquire, needle, failure, occurrence)
    try:
        with pytest.raises(KeyboardInterrupt) as caught:
            acquire(connection, KEY)
    finally:
        sys.settrace(previous)
        connection.close()

    assert caught.value is failure
    assert_session_was_destroyed(pooled_engine, contender, pid)
    assert_no_connection_leak(pooled_engine)


def test_the_direct_helper_keeps_a_refused_connection_poolable(
    pooled_engine: Engine, contender: Engine
) -> None:
    """Confirmed contention is conclusive, so it costs nothing.

    A helper that invalidated on every refusal would make overlap - the normal
    case for a scheduler - more expensive than success.
    """
    with contender.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as owner:
        assert try_acquire_job_lock(owner, KEY) is not None

        pid_before = backend_pid(pooled_engine)
        for _ in range(3):
            with pooled_engine.connect().execution_options(
                isolation_level="AUTOCOMMIT"
            ) as connection:
                assert try_acquire_job_lock(connection, KEY) is None
        assert backend_pid(pooled_engine) == pid_before


def test_a_handle_returned_normally_transfers_responsibility(
    pooled_engine: Engine, contender: Engine
) -> None:
    """The other half of the rule: a successful return must not self-destruct.

    If the helper tore the session down whenever it could not prove the caller
    had finished, the ordinary acquire/release cycle would never reuse a
    connection at all.
    """
    pid_before = backend_pid(pooled_engine)
    with pooled_engine.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    ) as connection:
        handle = try_acquire_job_lock(connection, KEY)
        assert handle is not None
        assert lock_key(KEY) in advisory_locks(contender)
        assert release_job_lock(handle) is True
    assert backend_pid(pooled_engine) == pid_before
    assert lock_key(KEY) not in advisory_locks(contender)


def test_the_two_layers_do_not_both_invalidate(
    pooled_engine: Engine, contender: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a caller-supplied record the helper defers; job_lock decides once.

    Counted rather than asserted structurally: `_discard_session` is called
    exactly once for a failure inside `job_lock`, not twice. Two independent
    teardowns of one connection is the kind of thing that works until the day
    it races.
    """
    calls: list[str] = []
    real_discard = locks_module._discard_session

    def counting_discard(connection: object, *, reason: str) -> None:
        calls.append(reason)
        real_discard(connection, reason=reason)

    monkeypatch.setattr(locks_module, "_discard_session", counting_discard)

    def explode(**kwargs: object) -> None:
        raise SyntheticFailure("constructor failed inside job_lock")

    monkeypatch.setattr(locks_module, "LockHandle", explode)
    owner_pid = backend_pid(pooled_engine)
    with pytest.raises(SyntheticFailure), job_lock(pooled_engine, KEY):
        pytest.fail("body ran")
    monkeypatch.undo()

    assert len(calls) == 1, f"connection torn down {len(calls)} times: {calls}"
    assert_session_was_destroyed(pooled_engine, contender, owner_pid)
