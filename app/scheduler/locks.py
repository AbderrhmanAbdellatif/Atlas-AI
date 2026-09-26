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
if the process dies (docs/phase-6.md S9.2).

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
from enum import StrEnum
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
    """The same key was acquired twice on one connection. See S6 of the docs."""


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
    self-evidently a lock. The SQLite path (S10) yields a handle too, and it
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


class _Outcome(StrEnum):
    """What PostgreSQL is known to have done with this connection's lock.

    The names are about the *server*, not about Python. That is the whole
    point: a ``LockHandle`` is application bookkeeping and can fail to exist
    while the server has already granted a lock, so the question "may this
    connection go back into the pool?" must be answerable without one.
    """

    #: No statement has been sent. Nothing can have been granted.
    NOT_ATTEMPTED = "not_attempted"
    #: A statement has been sent and its result is not yet recorded here.
    #: The server may or may not have granted the lock; we cannot tell.
    IN_FLIGHT = "in_flight"
    #: PostgreSQL conclusively answered false. It granted nothing.
    REFUSED = "refused"
    #: PostgreSQL conclusively answered true. This session owns the lock.
    GRANTED = "granted"
    #: ``pg_advisory_unlock`` conclusively answered true. Ownership is over.
    RELEASED = "released"


#: The three states in which a connection is provably not holding a lock. Any
#: other state - including every state we are merely unsure about - is unsafe.
_POOLABLE = frozenset({_Outcome.NOT_ATTEMPTED, _Outcome.REFUSED, _Outcome.RELEASED})


@dataclass
class _Ownership:
    """What the **caller** knows about the server's lock, updated as it changes.

    This exists because of a window that no amount of exception handling inside
    the acquisition helper can close (P6S3-R01). The helper can know the lock
    was granted and still be interrupted on its way out - between its own
    cleanup deciding everything is fine and the caller's variable being
    assigned. In that gap the server owns a lock, the helper has finished, and
    the caller has nothing: no handle, no exception handler yet installed, and
    a live connection it is about to close.

    So the record is created by the scope that owns the *connection*, and the
    helper writes into it **before** it returns. There is then no instant at
    which the server owns a lock and the connection's owner does not know it.
    The record, not the handle, is what cleanup consults.

    It is a plain mutable object on purpose. Every transition is a single
    attribute assignment, which is as close to atomic as this can be made in
    Python: the interpreter cannot be interrupted part-way through one.
    """

    outcome: _Outcome = _Outcome.NOT_ATTEMPTED
    logical_job_key: str | None = None
    lock_key: int | None = None
    handle: LockHandle | None = None

    @property
    def safe_to_pool(self) -> bool:
        """True only when the server is known to hold nothing for us."""
        return self.outcome in _POOLABLE

    def mark_in_flight(self, logical_job_key: str, key: int) -> None:
        """Called immediately *before* the statement is sent.

        The key is recorded here rather than afterwards so that a release is
        possible even if every later step failed - cleanup needs the key, not
        the handle.
        """
        self.logical_job_key = logical_job_key
        self.lock_key = key
        self.outcome = _Outcome.IN_FLIGHT

    def mark_refused(self) -> None:
        self.outcome = _Outcome.REFUSED

    def mark_granted(self) -> None:
        self.outcome = _Outcome.GRANTED

    def mark_released(self) -> None:
        self.outcome = _Outcome.RELEASED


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
    connection: Connection,
    logical_job_key: str,
    *,
    record: _Ownership | None = None,
) -> LockHandle | None:
    """Take the lock for one logical job, or return ``None`` immediately.

    Non-blocking by construction: ``pg_try_advisory_lock`` either succeeds now
    or reports that someone else holds it. ``None`` means *another session owns
    this job*, which is a normal outcome and not an error.

    ``record`` is how the *caller* learns what the server did, and it is the
    part that matters. Every transition is written into it **before** this
    function returns, so there is no instant at which PostgreSQL owns a lock
    and the scope owning the connection does not know. Without that, an
    interruption on the way out - after this function is finished but before
    the caller's variable is bound - leaves a granted lock with nothing
    recording it, and the caller closes a lock-owning connection back into the
    pool (P6S3-R01). Fixing that inside this function is impossible: the gap is
    *between* the two frames, not within either.

    **Who cleans up depends on who owns the record**, and the two modes are
    exclusive so that no connection is torn down twice:

    * **caller supplied one** - the caller can see every outcome and acts on
      it, so this function never invalidates. :func:`job_lock` works this way.
    * **none supplied** (the plain two-argument public call) - nobody else can
      see the outcome, so this function is responsible until a handle is
      returned. Any exceptional exit while the record says ``IN_FLIGHT`` or
      ``GRANTED`` destroys the session first (P6S3-F01). A ``LockHandle``
      returned normally transfers that responsibility to the caller.

    ``REFUSED`` is conclusively safe either way: the server granted nothing, so
    the connection is poolable and a contended call costs no reconnection.

    **One gap remains, and it is a property of the signature rather than of
    this code.** A value returned normally is owned by the caller from the
    instant the frame pops, and an interruption between that instant and the
    caller binding it would strand the lock with nothing to release it. No
    code inside this function can cover that window - it is outside the
    function. :func:`job_lock` exists precisely to close it, by keeping the
    record in the scope that owns the connection; a caller that needs that
    guarantee should use it rather than this helper.

    The caller owns the connection and its transaction state. The lock is tied
    to the **session**, so it outlives any transaction on this connection and
    is released by :func:`release_job_lock` or by the session ending.
    """
    # Who is responsible for the connection if this goes wrong. When the
    # caller supplied a record it is watching the outcome itself and will act
    # on it (that is what the record is *for*), so this function must not also
    # invalidate - two layers tearing down the same connection independently is
    # how a normal path acquires a surprise. When there is no caller record,
    # nobody else can see the outcome, so cleanup stops here.
    helper_owns_cleanup = record is None
    record = _Ownership() if record is None else record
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
    # From here until the server answers, the outcome is unknowable: the
    # statement may have been sent, executed and granted without this process
    # ever seeing the reply. The key is recorded now, not later, so cleanup can
    # release by key even if nothing else below completes.
    record.mark_in_flight(logical_job_key, key)
    try:
        acquired = bool(
            connection.execute(ACQUIRE_SQL, {"key": key}).scalar_one()
        )
        if not acquired:
            # Conclusively refused. The server granted nothing, so the
            # connection is provably clean and stays poolable - a contended
            # tick must not cost a reconnection.
            record.mark_refused()
            logger.debug(
                "job_lock.acquire",
                logical_job_key=logical_job_key,
                lock_key=key,
                acquired=False,
                backend=BACKEND_POSTGRESQL,
            )
            settled = True
            return None

        # Conclusively granted. Recorded *first*, before any bookkeeping or
        # object construction, so that an interruption in any of the steps
        # below - or on the way out of this frame - still finds the truth.
        record.mark_granted()
        held.add(key)
        handle = LockHandle(
            logical_job_key=logical_job_key,
            lock_key=key,
            connection=connection,
            backend=BACKEND_POSTGRESQL,
            exclusion_guaranteed=True,
        )
        record.handle = handle
        logger.debug(
            "job_lock.acquire",
            logical_job_key=logical_job_key,
            lock_key=key,
            acquired=True,
            backend=BACKEND_POSTGRESQL,
        )
        settled = True
        return handle
    except BaseException:
        # Exceptional exit, which is the only kind that can strand a lock here.
        #
        # `settled` is deliberately **not** consulted to make this decision. A
        # boolean set immediately before `return` has a window between those
        # two statements, and an interruption landing in it reads as "all
        # finished" while the server holds the lock - which is precisely the
        # bug this module has now been bitten by twice. An `except` clause has
        # no such window: it runs if and only if control left the block
        # abnormally, whatever line that happened on, including the `return`
        # itself. The flag survives only as a diagnostic below.
        if helper_owns_cleanup and not record.safe_to_pool:
            # IN_FLIGHT: the statement went out and no answer came back.
            # GRANTED: the server said yes and the caller never received a
            # handle, so nothing else will ever release it. Both are
            # ownership-uncertain, and nobody upstream is watching.
            # Conservative by design: a discarded connection costs one
            # reconnection, a pooled lock-owner costs a job forever (P6S3-F01).
            _discard_session(
                connection,
                reason=(
                    "helper-owned acquisition failed after the outcome was "
                    "settled" if settled else "acquisition outcome unknown"
                ),
            )
        raise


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
    transaction held for that long is the problem S9.2 rejected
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
    (docs/phase-6.md S7.1 and S10). On a non-PostgreSQL engine it yields a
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

    # Created before the connection, so there is never a connection in hand
    # without a record describing what the server holds on it. It starts in
    # the only state that is safe by ignorance - nothing has been sent yet -
    # and every later state must be earned.
    record = _Ownership()
    connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        # Deliberately outside the block below. If acquisition is interrupted -
        # anywhere inside the call, or in the handoff after it returns but
        # before the body block is entered - control goes straight to the outer
        # `finally`, which reads the record and ends the session. No release is
        # attempted: the body never ran, the caller never received the handle,
        # and issuing more statements on a connection whose control flow was
        # just interrupted is not a way to become more certain about it.
        #
        # The record is written by the callee before it returns, so it already
        # knows the lock was granted even though `handle` was never bound
        # (P6S3-R01).
        handle = try_acquire_job_lock(connection, logical_job_key, record=record)

        body_error: BaseException | None = None
        try:
            yield handle
        except BaseException as exc:
            body_error = exc
            raise
        finally:
            _settle(connection, record, body_error)
    finally:
        if not record.safe_to_pool:
            # The only paths that reach the pool are: nothing was ever sent,
            # the server conclusively refused, or a granted lock was
            # conclusively released. Everything else - including "we cannot
            # tell" - ends the session here.
            _discard_session(
                connection, reason=f"ownership not proven clean ({record.outcome})"
            )
        connection.close()


def _settle(
    connection: Connection, record: _Ownership, body_error: BaseException | None
) -> None:
    """Release the lock if one is owned, and record whether that was confirmed.

    Driven by ``record``, never by the presence of a :class:`LockHandle`. A
    handle is application bookkeeping and can be missing while the server holds
    the lock - which is precisely the case this exists to survive - so the
    release goes by ``record.lock_key``.

    This function never decides the connection's fate on its own. It updates
    the record; :func:`job_lock` reads it once, at the end, and that single
    reading is what keeps the rule in one place.
    """
    if record.outcome is not _Outcome.GRANTED:
        # NOT_ATTEMPTED and REFUSED are already clean. IN_FLIGHT is not, and
        # cannot be made so: there is nothing reliable to release, so the
        # session is ended by the caller instead.
        return

    handle = record.handle
    try:
        # Through the public function when a handle exists, so that the one
        # documented release path is the one exercised; by key otherwise,
        # because a granted lock with no handle still has to come off.
        released = (
            release_job_lock(handle)
            if handle is not None
            else _release_key(connection, record)
        )
    except BaseException as cleanup_error:
        if body_error is None:
            # Nothing else is in flight, so this is the error the caller needs
            # - including KeyboardInterrupt and SystemExit, which are re-raised
            # as themselves rather than wrapped.
            raise
        # The body's failure is the one that explains the outcome. Keep it, and
        # carry the cleanup failure along as context rather than losing it.
        logger.warning(
            "job_lock.release_failed_during_error",
            logical_job_key=record.logical_job_key,
            lock_key=record.lock_key,
            backend=BACKEND_POSTGRESQL,
        )
        body_error.add_note(
            "job_lock: releasing the advisory lock also failed "
            f"({type(cleanup_error).__name__}); the database session was "
            "discarded so the lock could not be stranded"
        )
        return

    if released:
        # The only transition that earns a return to the pool.
        record.mark_released()
    # A false answer means PostgreSQL says this session does not hold what we
    # thought it held. That is a disagreement about ownership, not a clean
    # outcome, so the record stays GRANTED and the session is discarded.


def _release_key(connection: Connection, record: _Ownership) -> bool:
    """``pg_advisory_unlock`` by key. Returns the server's confirmation."""
    key = record.lock_key
    if key is None:  # pragma: no cover - GRANTED always carries a key
        return False
    released = bool(connection.execute(RELEASE_SQL, {"key": key}).scalar_one())
    if released:
        _HELD.get(connection, set()).discard(key)
    logger.debug(
        "job_lock.release",
        logical_job_key=record.logical_job_key,
        lock_key=key,
        released=released,
        backend=BACKEND_POSTGRESQL,
    )
    return released
