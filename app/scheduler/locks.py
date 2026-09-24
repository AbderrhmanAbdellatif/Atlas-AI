"""Cross-process locking for one logical scheduled job (Phase 6, step 3).

This is the first Phase 6 runtime module. It does one thing: it stops two
runners from executing the same logical job at the same time. It does not
claim, insert, allocate an attempt number, close anything or reconcile
anything - those are later steps, and keeping them out of here is what makes
the lock testable on its own.

**Why session-level and not ``pg_advisory_xact_lock``.** A transaction-scoped
lock would have to be held by an open transaction for as long as the work
runs - across data collection, research, report building and a network send.
That pins a connection, blocks vacuum, and turns any slow external call into
database pressure. A session-level lock is held by a *connection* instead, so
the work runs with no transaction open at all, and the lock still disappears
if the process dies (docs/phase-6.md §9.2).

**Never blocking.** ``pg_try_advisory_lock`` returns immediately. A runner that
cannot get the lock does not queue and does not wait: another runner already
owns this job, so this tick is ``SKIPPED`` with ``lock_not_acquired``, and the
next fire time will come around on its own. Waiting would build a backlog of
work whose moment has passed.

The safety invariant
--------------------

**A PostgreSQL session that may still own an advisory lock must never go back
into the connection pool.**

Everything below follows from that one sentence. A session-level lock lives on
the *session*, and returning a pooled connection does not end the session - so
a connection handed back while it might still hold a lock takes the lock with
it, invisibly, into some later unrelated piece of work. Nothing would ever
release it. ``Connection.close()`` is therefore not a cleanup step here; it is
a *hand-back*, and it is only safe once ownership is known to be clean.

There are exactly two safe outcomes, and the code is arranged so that every
path reaches one of them:

* **ownership confirmed clean** - the lock was never taken, or
  ``pg_advisory_unlock`` returned ``true``. The connection may be pooled.
* **ownership uncertain** - anything else at all. The session is destroyed
  with ``Connection.invalidate()``, which closes the underlying DBAPI socket
  and so ends the PostgreSQL session, releasing whatever it held.

"Uncertain" is deliberately broad, because the cost is asymmetric: discarding
a healthy connection costs one reconnection, while pooling a lock-owning one
costs a job that can never run again until the process restarts. So *any*
``BaseException`` - including ``KeyboardInterrupt`` and ``SystemExit``, which
arrive precisely when a process is being torn down and cleanup is least likely
to complete - is treated as uncertainty, not as an error to report and move
past.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from weakref import WeakKeyDictionary

from sqlalchemy import Connection, Engine, text

from app.observability import get_logger

logger = get_logger(__name__)

#: What is actually providing exclusion. Recorded on every handle, because a
#: caller cannot otherwise tell a real lock from the SQLite declaration below.
BACKEND_POSTGRESQL = "postgresql"
BACKEND_SQLITE_FALLBACK = "sqlite_single_process_fallback"

#: The only two statements this module ever sends. Compiled once, at module
#: scope, so that the set of SQL it can issue is readable in one place - and
#: so a static reader (or an auditor's AST walk) sees exactly two, in the order
#: they are used, rather than having to find them nested inside control flow.
ACQUIRE_SQL = text("SELECT pg_try_advisory_lock(:key)")
RELEASE_SQL = text("SELECT pg_advisory_unlock(:key)")

#: Keys currently held per connection, so a second acquisition of the same key
#: on one session can be refused rather than silently counted (see
#: :class:`LockReentrancyError`). Weak, and keyed by the per-checkout
#: ``Connection`` object, so bookkeeping cannot outlive the checkout it
#: describes.
_HELD: WeakKeyDictionary[Connection, set[int]] = WeakKeyDictionary()


class LockError(RuntimeError):
    """Base class for the ways this module refuses to pretend."""


class UnsupportedLockBackend(LockError):
    """Advisory locks were asked for on an engine that has none.

    Raised rather than degraded. SQLite has no advisory locks, and returning a
    handle anyway would mean the caller believes two processes are serialised
    when nothing is serialising them - the failure would then appear as
    duplicated work with no error anywhere near the cause.
    """


class LockReentrancyError(LockError):
    """The same key was acquired twice on one connection. See §6 of the docs."""


def lock_key(logical_job_key: str) -> int:
    """The signed 64-bit PostgreSQL lock key for a logical job.

    The rule, stated so another implementation can reproduce it exactly:

    1. encode ``logical_job_key`` as UTF-8;
    2. take its SHA-256 digest;
    3. take the **first 8 bytes** of that digest;
    4. read them as a **big-endian, two's-complement signed** integer.

    Every step is a property of the input alone. There is no ``hash()`` -
    Python's string hash is randomised per process by default, so a lock built
    on it would protect a job from itself and nothing else. There is no locale
    dependence, no process salt, no clock and no machine identity: the same
    logical job key yields the same bigint on every process, platform and
    restart, which is the only reason two runners can agree on which lock to
    contend for.

    The result spans the whole signed bigint range because the sign comes from
    the digest's top bit, which is what ``pg_try_advisory_lock(bigint)``
    expects. Distinct keys collide only at the ordinary 64-bit rate, and **no
    value is reserved**: zero is a possible output like any other, so it must
    never be used as a sentinel for "not a real lock". What distinguishes a
    real lock from the SQLite declaration is :attr:`LockHandle.backend`.
    """
    if not isinstance(logical_job_key, str) or not logical_job_key:
        raise ValueError("logical_job_key must be a non-empty string")
    digest = hashlib.sha256(logical_job_key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


@dataclass(frozen=True)
class LockHandle:
    """Proof of what was obtained for this job, and by what.

    Ownership is why the connection is carried here rather than letting a
    caller pass any connection to :func:`release_job_lock`. PostgreSQL will not
    let one session unlock another's advisory lock - it warns and returns false
    - and a handle that names its own connection means the application cannot
    even phrase that mistake.

    ``backend`` and ``exclusion_guaranteed`` exist because a handle is not
    self-evidently a lock. The SQLite path (§10) yields a handle too, and it
    guarantees nothing; a caller that treats the two alike would believe it was
    serialised when it was not. So the handle says which it is, in a field,
    rather than leaving it to be inferred from a magic value.
    """

    logical_job_key: str
    lock_key: int
    connection: Connection | None
    backend: str = BACKEND_POSTGRESQL
    #: True only when a PostgreSQL advisory lock is actually held.
    exclusion_guaranteed: bool = True

    def describe(self) -> dict[str, Any]:
        """Structured metadata for a log line. No payloads, no secrets.

        A logical job key is a SHA-256 of the job's identity, not its
        contents, so it names a job without disclosing what the job was
        configured to do.
        """
        return {
            "logical_job_key": self.logical_job_key,
            "lock_key": self.lock_key,
            "backend": self.backend,
            "exclusion_guaranteed": self.exclusion_guaranteed,
        }


def _require_postgresql(connection: Connection) -> None:
    dialect = connection.dialect.name
    if dialect != "postgresql":
        raise UnsupportedLockBackend(
            f"advisory locks require PostgreSQL; this connection is {dialect}. "
            "SQLite has no advisory locks, so cross-process exclusion cannot be "
            "provided - run single-process, or use single_process_fallback on "
            "job_lock() to say so explicitly"
        )


def _discard_session(connection: Connection, *, reason: str) -> None:
    """End the PostgreSQL session behind this connection, whatever it holds.

    ``invalidate()`` drops the underlying DBAPI connection instead of returning
    it to the pool. The socket closes, the backend exits, and every advisory
    lock that session held is released by PostgreSQL - which is the only
    mechanism here that works without knowing *what* was held.

    Failures to invalidate are swallowed deliberately. This runs on paths that
    are already handling another exception, and the alternative - raising from
    the safety net - would replace a real error with a secondary one while
    leaving the session no safer. It is logged instead.
    """
    try:
        connection.invalidate()
    except Exception:
        logger.warning("job_lock.invalidate_failed", backend=BACKEND_POSTGRESQL)
    else:
        logger.debug("job_lock.session_discarded", backend=BACKEND_POSTGRESQL)
    del reason  # kept in the signature as documentation at each call site


def try_acquire_job_lock(
    connection: Connection, logical_job_key: str
) -> LockHandle | None:
    """Take the lock for one logical job, or return ``None`` immediately.

    Non-blocking by construction: ``pg_try_advisory_lock`` either succeeds now
    or reports that someone else holds it. ``None`` means *another session owns
    this job*, which is a normal outcome and not an error.

    **If anything goes wrong once the statement has been issued, this function
    destroys the session before re-raising.** The window matters: between
    PostgreSQL granting the lock and this function returning a handle, there is
    bookkeeping and object construction, and an exception there - including a
    ``KeyboardInterrupt`` - would leave the server owning a lock that no handle
    describes. The caller would see only an exception and a live connection,
    and closing it would hand a lock-owning session back to the pool (P6S3-01).
    So the outcome is settled explicitly, and anything short of a settled
    outcome is treated as ownership-uncertain.

    The caller owns the connection and its transaction state. The lock is tied
    to the **session**, so it outlives any transaction on this connection and
    is released by :func:`release_job_lock` or by the session ending.
    """
    _require_postgresql(connection)
    key = lock_key(logical_job_key)

    held = _HELD.setdefault(connection, set())
    if key in held:
        # Refused, not counted. PostgreSQL would grant this and require a
        # matching number of unlocks; an exception unwinding one level of that
        # accounting leaks the lock for the life of the connection. Raised
        # before any SQL is issued, so the session is untouched and safe.
        raise LockReentrancyError(
            f"this connection already holds the lock for {logical_job_key!r}; "
            "nested acquisition is refused because balanced release cannot be "
            "guaranteed through an exception"
        )

    settled = False
    try:
        acquired = bool(
            connection.execute(ACQUIRE_SQL, {"key": key}).scalar_one()
        )
        logger.debug(
            "job_lock.acquire",
            logical_job_key=logical_job_key,
            lock_key=key,
            acquired=acquired,
            backend=BACKEND_POSTGRESQL,
        )
        if not acquired:
            # The server granted nothing, so there is nothing to be uncertain
            # about and the connection stays poolable.
            settled = True
            return None

        held.add(key)
        handle = LockHandle(
            logical_job_key=logical_job_key,
            lock_key=key,
            connection=connection,
            backend=BACKEND_POSTGRESQL,
            exclusion_guaranteed=True,
        )
        settled = True
        return handle
    finally:
        if not settled:
            # We do not know whether the server granted the lock, so we assume
            # it did. Conservative by design: a discarded connection costs one
            # reconnection, a pooled lock-owner costs a job forever.
            _discard_session(connection, reason="acquisition outcome unknown")


def release_job_lock(handle: LockHandle) -> bool:
    """Release the lock this handle owns. Returns whether PostgreSQL confirmed.

    A ``False`` return means the session did not in fact hold the lock - it was
    already released, or the connection was replaced underneath us. It is
    reported rather than raised, because the caller's ``finally`` is usually
    already unwinding something more interesting. It is **not** a safe outcome,
    though: :func:`job_lock` treats it as ownership-uncertain and discards the
    session.
    """
    connection = handle.connection
    if connection is None:
        raise LockError(
            "this handle holds no PostgreSQL lock "
            f"(backend={handle.backend}); there is nothing to release"
        )
    _require_postgresql(connection)
    released = bool(
        connection.execute(RELEASE_SQL, {"key": handle.lock_key}).scalar_one()
    )
    if released:
        _HELD.get(connection, set()).discard(handle.lock_key)
    logger.debug(
        "job_lock.release",
        logical_job_key=handle.logical_job_key,
        lock_key=handle.lock_key,
        released=released,
        backend=handle.backend,
    )
    return released


@contextmanager
def job_lock(
    engine: Engine, logical_job_key: str, *, single_process_fallback: bool = False
) -> Iterator[LockHandle | None]:
    """Hold the lock for one logical job on a dedicated connection.

    Yields a :class:`LockHandle` if the lock was taken and ``None`` if another
    runner owns the job. The body runs either way, so the caller decides what
    "not acquired" means - for the runner that will be a ``SKIPPED`` attempt
    with ``lock_not_acquired``, never a wait.

    The connection is **dedicated and autocommit**. Dedicated, because sharing
    one with a Phase 1-5 service would tie the lock's lifetime to that
    service's connection. Autocommit, because the lock must be held with **no
    transaction open**: the work it protects can run for minutes, and an idle
    transaction held for that long is the problem §9.2 rejected
    ``pg_advisory_xact_lock`` to avoid.

    Cleanup, stated precisely
    -------------------------

    On the way out exactly one of two things happens, on every path:

    * ``pg_advisory_unlock`` returned ``true`` - ownership is confirmed clean
      and the connection is closed normally, back into the pool;
    * **anything else** - the unlock returned ``false``, raised an
      ``Exception``, or raised a ``BaseException`` such as
      ``KeyboardInterrupt`` or ``SystemExit`` - ownership is uncertain, so the
      session is destroyed before the connection object is closed (P6S3-02).

    Exception precedence
    --------------------

    Two exceptions can be in flight at once - one from the body, one from
    cleanup - and only one can propagate. The rule, chosen so that a caller is
    never misled about *why* its work failed:

    * **the body raised**: the session is made safe first, then the **body's**
      exception propagates. A cleanup failure is attached to it as a note and
      logged; it does not replace the error the caller actually needs to see,
      merely because the tidying-up also went wrong.
    * **the body succeeded**: the session is made safe first, then the
      **cleanup** exception propagates - including ``KeyboardInterrupt`` and
      ``SystemExit``, which are never converted into anything else.

    In both cases "safe first" is the invariant; which exception surfaces is a
    reporting decision made after the lock is no longer at risk.

    ``single_process_fallback`` is the documented local developer path
    (docs/phase-6.md §7.1 and §10). On a non-PostgreSQL engine it yields a
    handle that locked *nothing* and says so - ``backend`` is
    ``sqlite_single_process_fallback`` and ``exclusion_guaranteed`` is
    ``False``. It is off by default, so the default behaviour on SQLite is to
    raise.
    """
    if engine.dialect.name != "postgresql":
        if not single_process_fallback:
            raise UnsupportedLockBackend(
                f"advisory locks require PostgreSQL; this engine is "
                f"{engine.dialect.name}. Pass single_process_fallback=True to "
                "declare that this deployment runs one process and needs no "
                "cross-process exclusion"
            )
        logger.debug(
            "job_lock.single_process_fallback",
            logical_job_key=logical_job_key,
            backend=BACKEND_SQLITE_FALLBACK,
            exclusion_guaranteed=False,
        )
        # No connection and no lock. The handle still carries the real derived
        # key for traceability; what marks it as guaranteeing nothing is the
        # backend field, never a reserved key value.
        yield LockHandle(
            logical_job_key=logical_job_key,
            lock_key=lock_key(logical_job_key),
            connection=None,
            backend=BACKEND_SQLITE_FALLBACK,
            exclusion_guaranteed=False,
        )
        return

    connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        # try_acquire_job_lock discards the session itself if the outcome is
        # uncertain, so by the time this returns the connection is either safe
        # to pool or already dead.
        handle = try_acquire_job_lock(connection, logical_job_key)

        body_error: BaseException | None = None
        try:
            yield handle
        except BaseException as exc:
            body_error = exc
            raise
        finally:
            if handle is not None:
                _settle(connection, handle, body_error)
    finally:
        connection.close()


def _settle(
    connection: Connection, handle: LockHandle, body_error: BaseException | None
) -> None:
    """Release the lock, or destroy the session trying. Never both uncertain.

    Split out of :func:`job_lock` so the precedence rule is readable in one
    place rather than nested inside two ``finally`` blocks.
    """
    try:
        released = release_job_lock(handle)
    except BaseException as cleanup_error:
        _discard_session(connection, reason="unlock raised; ownership unknown")
        if body_error is None:
            # Nothing else is in flight, so this is the error the caller needs
            # - including KeyboardInterrupt and SystemExit, which are re-raised
            # as themselves rather than wrapped.
            raise
        # The body's failure is the one that explains the outcome. Keep it, and
        # carry the cleanup failure along as context rather than losing it.
        logger.warning(
            "job_lock.release_failed_during_error",
            logical_job_key=handle.logical_job_key,
            lock_key=handle.lock_key,
            backend=handle.backend,
        )
        body_error.add_note(
            "job_lock: releasing the advisory lock also failed "
            f"({type(cleanup_error).__name__}); the database session was "
            "discarded so the lock could not be stranded"
        )
        return

    if not released:
        # PostgreSQL says this session did not hold the lock. Either something
        # released it underneath us or the session is not the one we think it
        # is; both mean ownership is not established, so it does not go back in
        # the pool.
        _discard_session(connection, reason="unlock returned false")
