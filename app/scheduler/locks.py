"""Cross-process locking for one logical scheduled job (Phase 6, step 3).

This is the first Phase 6 runtime module. It does one thing: it stops two
runners from executing the same logical job at the same time. It does not
claim, insert, allocate an attempt number, close anything or reconcile
anything — those are later steps, and keeping them out of here is what makes
the lock testable on its own.

**Why session-level and not `pg_advisory_xact_lock`.** A transaction-scoped
lock would have to be held by an open transaction for as long as the work
runs — across data collection, research, report building and a network send.
That pins a connection, blocks vacuum, and turns any slow external call into
database pressure. A session-level lock is held by a *connection* instead, so
the work runs with no transaction open at all, and the lock still disappears
if the process dies (docs/phase-6.md §9.2).

**Never blocking.** `pg_try_advisory_lock` returns immediately. A runner that
cannot get the lock does not queue and does not wait: another runner already
owns this job, so this tick is `SKIPPED` with `lock_not_acquired`, and the
next fire time will come around on its own. Waiting would build a backlog of
work whose moment has passed.

**A trap worth naming.** Returning a pooled connection to the pool does *not*
end the PostgreSQL session, so it does *not* release a session-level advisory
lock — the lock would silently outlive the code that took it, and nothing
would ever release it short of a restart. Every path here therefore unlocks
explicitly, and if the unlock does not confirm, the connection is invalidated
rather than returned, which drops the underlying DBAPI connection and ends the
session that holds the lock. A leaked lock is worse than a dropped connection.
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

#: Keys currently held per connection, so a second acquisition of the same key
#: on one session can be refused rather than silently counted (see
#: :class:`LockReentrancyError`). Weak, so a garbage-collected connection takes
#: its bookkeeping with it and cannot resurrect a stale entry through a reused
#: object identity.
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
    """The same key was acquired twice on one connection. See §6 of the module."""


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
    expects. Distinct keys collide only at the ordinary 64-bit rate.
    """
    if not isinstance(logical_job_key, str) or not logical_job_key:
        raise ValueError("logical_job_key must be a non-empty string")
    digest = hashlib.sha256(logical_job_key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


@dataclass(frozen=True)
class LockHandle:
    """Proof that *this connection* holds the lock for *this job*.

    Ownership is the point of carrying the connection here rather than letting
    a caller pass any connection to :func:`release_job_lock`. PostgreSQL will
    not let one session unlock another's advisory lock - it warns and returns
    false - and a handle that names its own connection means the application
    cannot even phrase that mistake.
    """

    logical_job_key: str
    lock_key: int
    connection: Connection

    def describe(self) -> dict[str, Any]:
        """Structured metadata for a log line. No payloads, no secrets.

        A logical job key is a SHA-256 of the job's identity, not its
        contents, so it names a job without disclosing what the job was
        configured to do.
        """
        return {
            "logical_job_key": self.logical_job_key,
            "lock_key": self.lock_key,
            "acquired": True,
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


def try_acquire_job_lock(
    connection: Connection, logical_job_key: str
) -> LockHandle | None:
    """Take the lock for one logical job, or return ``None`` immediately.

    Non-blocking by construction: ``pg_try_advisory_lock`` either succeeds now
    or reports that someone else holds it. ``None`` means *another session owns
    this job*, which is a normal outcome and not an error.

    The caller owns the connection and its transaction state. The lock is tied
    to the **session**, so it outlives any transaction on this connection and
    is released by :func:`release_job_lock` or by the session ending.
    """
    _require_postgresql(connection)
    key = lock_key(logical_job_key)

    held = _HELD.setdefault(connection, set())
    if key in held:
        # Refused, not counted. See the module's reentrancy policy: PostgreSQL
        # would happily grant this and require a matching number of unlocks,
        # and an exception unwinding one level of that accounting leaks the
        # lock for the life of the connection.
        raise LockReentrancyError(
            f"this connection already holds the lock for {logical_job_key!r}; "
            "nested acquisition is refused because balanced release cannot be "
            "guaranteed through an exception"
        )

    acquired = bool(
        connection.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": key}
        ).scalar_one()
    )
    logger.debug(
        "job_lock.acquire",
        logical_job_key=logical_job_key,
        lock_key=key,
        acquired=acquired,
    )
    if not acquired:
        return None

    held.add(key)
    return LockHandle(
        logical_job_key=logical_job_key, lock_key=key, connection=connection
    )


def release_job_lock(handle: LockHandle) -> bool:
    """Release the lock this handle owns. Returns whether PostgreSQL confirmed.

    A ``False`` return means the session did not in fact hold the lock - it was
    already released, or the connection was replaced underneath us. It is
    reported rather than raised, because the caller's ``finally`` is usually
    already unwinding something more interesting, and because the outcome that
    matters (nobody holds a lock they are not using) has been reached either
    way.
    """
    connection = handle.connection
    _require_postgresql(connection)
    released = bool(
        connection.execute(
            text("SELECT pg_advisory_unlock(:key)"), {"key": handle.lock_key}
        ).scalar_one()
    )
    _HELD.get(connection, set()).discard(handle.lock_key)
    logger.debug(
        "job_lock.release",
        logical_job_key=handle.logical_job_key,
        lock_key=handle.lock_key,
        released=released,
    )
    return released


@contextmanager
def job_lock(
    engine: Engine, logical_job_key: str, *, single_process_fallback: bool = False
) -> Iterator[LockHandle | None]:
    """Hold the lock for one logical job on a dedicated connection.

    Yields a :class:`LockHandle` if the lock was taken and ``None`` if another
    runner owns the job. The body runs either way, so the caller decides what
    "not acquired" means — for the runner that will be a ``SKIPPED`` attempt
    with ``lock_not_acquired``, never a wait.

    The connection is **dedicated and autocommit**. Dedicated, because sharing
    one with a Phase 1–5 service would tie the lock's lifetime to that
    service's connection. Autocommit, because the lock must be held with **no
    transaction open**: the work it protects can run for minutes, and an idle
    transaction held for that long is the problem §9.2 rejected
    ``pg_advisory_xact_lock`` to avoid.

    On the way out the lock is released and the connection closed, on every
    path including an exception, which is re-raised untouched. If the unlock
    does not confirm, the connection is **invalidated** rather than returned to
    the pool: returning it would leave a session alive that still holds a lock
    nothing will ever release.

    ``single_process_fallback`` is the documented local developer path
    (docs/phase-6.md §7.1). On a non-PostgreSQL engine it yields a handle that
    locked *nothing* — it is an explicit declaration that this deployment is
    single-process, not an emulation of one. It is off by default, so the
    default behaviour on SQLite is to raise.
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
            dialect=engine.dialect.name,
        )
        # No connection, and a null lock_key: a handle from this path must not
        # be mistaken for one that locked something.
        yield LockHandle(
            logical_job_key=logical_job_key, lock_key=0, connection=None  # type: ignore[arg-type]
        )
        return

    connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    handle: LockHandle | None = None
    try:
        handle = try_acquire_job_lock(connection, logical_job_key)
        yield handle
    finally:
        try:
            if handle is not None and not release_job_lock(handle):
                # The session still believes it holds something, or we cannot
                # tell. Do not hand this connection back to the pool.
                connection.invalidate()
        except Exception:  # pragma: no cover - defensive
            connection.invalidate()
            raise
        finally:
            connection.close()
