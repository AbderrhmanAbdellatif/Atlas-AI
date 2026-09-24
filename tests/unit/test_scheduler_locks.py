"""The lock key, and what the lock helper refuses to pretend.

Everything here is engine-independent or SQLite. The actual *locking* is a
PostgreSQL property and cannot be demonstrated anywhere else, so it is asserted
in ``tests/integration/test_scheduler_locks_postgres.py`` and nowhere here.
A lock test that passes without a server is testing nothing.

What can be settled without a server is the part that must be identical
everywhere: the derivation of the lock key, which two runners in two processes
have to agree on before they can contend for anything at all.
"""

from __future__ import annotations

import ast
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from app.scheduler.locks import (
    BACKEND_POSTGRESQL,
    BACKEND_SQLITE_FALLBACK,
    LockHandle,
    UnsupportedLockBackend,
    job_lock,
    lock_key,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]

#: Fixed vectors, computed from the documented rule rather than from this
#: implementation: sha256(utf-8 bytes), first 8 bytes, big-endian, signed.
#: If the rule ever changes, every one of these changes with it, which is the
#: point - a lock key is a wire format between processes, not an internal
#: detail, and it may not drift silently.
KNOWN_VECTORS = {
    "a" * 64: -8913747294762131,
    "0" * 64: 6980680378609938223,
    "atlas": 8971839119714253478,
}


def expected(value: str) -> int:
    return int.from_bytes(
        hashlib.sha256(value.encode("utf-8")).digest()[:8], "big", signed=True
    )


# --- the derivation rule ---------------------------------------------------


@pytest.mark.parametrize("value", ["a" * 64, "0" * 64, "atlas", "job:2026-01-01"])
def test_the_lock_key_follows_the_documented_rule(value: str) -> None:
    assert lock_key(value) == expected(value)


@pytest.mark.parametrize("value", list(KNOWN_VECTORS))
def test_fixed_vectors(value: str) -> None:
    """Pinned numbers, so a refactor that changes the rule cannot pass quietly."""
    assert lock_key(value) == KNOWN_VECTORS[value]


def test_the_key_is_a_signed_postgres_bigint() -> None:
    """It must fit ``pg_try_advisory_lock(bigint)`` for every input."""
    low, high = -(2**63), 2**63 - 1
    for index in range(500):
        key = lock_key(f"logical-job-{index}")
        assert low <= key <= high


def test_both_signs_occur() -> None:
    """The sign comes from the digest's top bit, so the whole range is used.

    Worth asserting: an implementation that read the bytes as *unsigned* would
    pass every other test here and then fail at the database for half of all
    inputs, because the value would overflow a bigint.
    """
    keys = [lock_key(f"job-{index}") for index in range(200)]
    assert any(key < 0 for key in keys)
    assert any(key > 0 for key in keys)


def test_distinct_keys_do_not_collide_in_practice() -> None:
    keys = {lock_key(f"logical-job-{index}") for index in range(2000)}
    assert len(keys) == 2000


def test_the_key_depends_on_the_whole_input() -> None:
    assert lock_key("a" * 64) != lock_key("a" * 63 + "b")


@pytest.mark.parametrize("value", ["", None, 42, b"bytes"])
def test_a_key_that_is_not_a_logical_job_key_is_refused(value: object) -> None:
    with pytest.raises(ValueError):
        lock_key(value)  # type: ignore[arg-type]


def test_the_key_is_stable_across_processes() -> None:
    """The property the whole module rests on, measured rather than assumed.

    Python randomises ``hash()`` per process by default, so a lock built on it
    would give each runner its own key and protect a job from nobody. This runs
    a *fresh interpreter* - with hash randomisation explicitly on and a
    different seed - and requires the same integers back.
    """
    script = (
        "from app.scheduler.locks import lock_key;"
        "print(lock_key('atlas'), lock_key('a' * 64), lock_key('job:2026-01-01'))"
    )
    outputs = set()
    for seed in ("1", "98765"):
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
        )
        outputs.add(result.stdout.strip())

    assert len(outputs) == 1, outputs
    in_process = f"{lock_key('atlas')} {lock_key('a' * 64)} {lock_key('job:2026-01-01')}"
    assert outputs.pop() == in_process


def test_the_module_does_not_call_pythons_hash() -> None:
    """Asserted against the parse tree, because this failure is silent by nature.

    A grep would not do: the module *discusses* ``hash()`` at length in its
    docstring, explaining why it is not used, and a text search cannot tell an
    explanation from a call. The AST can.
    """
    tree = ast.parse(
        (PROJECT_ROOT / "app" / "scheduler" / "locks.py").read_text(encoding="utf-8")
    )
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "hash" not in called
    assert "id" not in called  # nor any other process-dependent identity


# --- SQLite: refuse rather than emulate ------------------------------------


def test_sqlite_is_refused_by_default(tmp_path: Path) -> None:
    """The important one. A silent no-op here would look exactly like success.

    Two processes would each believe they were serialised, both would run the
    same job, and the duplicate work would appear far from its cause.
    """
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'locks.sqlite3'}")
    try:
        with (
            pytest.raises(UnsupportedLockBackend, match="require PostgreSQL"),
            job_lock(engine, "a" * 64),
        ):
            pass  # pragma: no cover - the context manager raises first
    finally:
        engine.dispose()


def test_sqlite_single_process_fallback_is_explicit(tmp_path: Path) -> None:
    """Opt-in, and the handle says plainly that it guarantees nothing.

    This is the documented local developer path (docs/phase-6.md §7.1, §10): a
    declaration that the deployment runs one process, not an emulation of a
    distributed lock. What marks it is ``backend`` and
    ``exclusion_guaranteed`` - fields a caller can branch on - and not a magic
    ``lock_key``.
    """
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'locks.sqlite3'}")
    try:
        with job_lock(engine, "a" * 64, single_process_fallback=True) as handle:
            assert isinstance(handle, LockHandle)
            assert handle.backend == BACKEND_SQLITE_FALLBACK
            assert handle.exclusion_guaranteed is False
            assert handle.connection is None
    finally:
        engine.dispose()


def test_the_fallback_reports_no_exclusion_in_its_metadata(tmp_path: Path) -> None:
    """A log line from the fallback must not read like a lock was taken."""
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'locks.sqlite3'}")
    try:
        with job_lock(engine, "a" * 64, single_process_fallback=True) as handle:
            assert handle is not None
            described = handle.describe()
        assert described["backend"] == BACKEND_SQLITE_FALLBACK
        assert described["exclusion_guaranteed"] is False
        assert "acquired" not in described, (
            "a bare 'acquired' flag was how the fallback used to look identical "
            "to a real lock in the log"
        )
    finally:
        engine.dispose()


def test_a_real_handle_reports_a_guarantee() -> None:
    handle = LockHandle(
        logical_job_key="a" * 64, lock_key=lock_key("a" * 64), connection=None
    )
    assert handle.backend == BACKEND_POSTGRESQL
    assert handle.exclusion_guaranteed is True
    assert handle.describe()["exclusion_guaranteed"] is True


def test_zero_is_not_reserved_and_is_not_used_as_a_sentinel() -> None:
    """P6S3-03: a SHA-derived signed int64 may legitimately be zero.

    The earlier implementation gave the fallback ``lock_key == 0`` and a test
    asserted no real key could be zero. That assertion is unprovable - it held
    for the sample that was tried and says nothing about the input that has not
    been tried yet - and if a real key ever were zero, a real lock would have
    been read as "no exclusion". The distinction now lives in a field, so zero
    carries no meaning at all.
    """
    import ast

    source = (PROJECT_ROOT / "app" / "scheduler" / "locks.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)
    comparisons = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Compare)
        and any(
            isinstance(c, ast.Constant) and c.value == 0 for c in node.comparators
        )
    ]
    assert comparisons == [], "lock_key is compared against 0 somewhere"


def test_the_fallback_still_runs_the_body(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'locks.sqlite3'}")
    ran = []
    try:
        with job_lock(engine, "a" * 64, single_process_fallback=True):
            ran.append(True)
    finally:
        engine.dispose()
    assert ran == [True]


# --- the metadata the helper may expose ------------------------------------


def test_the_handle_describes_itself_without_disclosing_anything() -> None:
    """A logical job key names a job; it does not reveal its configuration.

    It is a SHA-256 over the job's identity, so it is safe in a log line -
    unlike the configuration it was derived from, which is the thing that
    would actually be worth redacting.
    """
    handle = LockHandle(
        logical_job_key="a" * 64, lock_key=lock_key("a" * 64), connection=None
    )
    assert handle.describe() == {
        "logical_job_key": "a" * 64,
        "lock_key": lock_key("a" * 64),
        "backend": BACKEND_POSTGRESQL,
        "exclusion_guaranteed": True,
    }
