"""Adversarial probes against b4fa31f's claim layer. Observation only.

Each probe tries to make the implementation do something wrong, rather than to
confirm it does something right. Failures here are findings, not errors.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import UTC, datetime

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.database.identity import canonical_config_identity
from app.database.identity import logical_job_key as derive_key
from app.database.models import JobType, ScheduledJob
from app.scheduler.claims import claim_scheduled_job, create_next_attempt
from app.scheduler.locks import BACKEND_POSTGRESQL, LockHandle, lock_key

URL = os.environ["ATLAS_TEST_DATABASE_URL"]
FIRE = datetime(2026, 5, 1, 9, 0, tzinfo=UTC)
CONFIG = {"cadence": "hourly", "symbols": ["BTC/USDT"]}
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

engine = create_engine(URL, poolclass=NullPool)
Session = sessionmaker(bind=engine, expire_on_commit=False)
out: dict[str, object] = {}


def wipe() -> None:
    # TRUNCATE, not DELETE: job_attempts carries the Step 2 append-only trigger,
    # which refuses row deletes - correctly. TRUNCATE does not fire row triggers.
    with engine.begin() as c:
        c.execute(text("TRUNCATE job_attempts, scheduled_jobs CASCADE"))


def do_claim(session, **kw):
    return claim_scheduled_job(
        session,
        job_type=kw.get("job_type", JobType.COLLECT_MARKET_DATA),
        scheduled_for=kw.get("scheduled_for", FIRE),
        config=kw.get("config", CONFIG),
        lock=kw.get("lock", HANDLE),
    )


# --- PROBE 1: a row committed by someone else, under REPEATABLE READ ------
# The claim does INSERT ... ON CONFLICT DO NOTHING and then SELECT ... .scalar_one().
# That second statement assumes the row is visible to THIS transaction. Under a
# snapshot taken before the other session committed, is it?
wipe()
a = Session()
try:
    a.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    a.execute(text("SELECT 1"))  # pin the snapshot

    b = Session()
    try:
        do_claim(b)
        b.commit()
    finally:
        b.close()

    try:
        result = do_claim(a)
        out["probe1_repeatable_read"] = {
            "raised": None,
            "outcome": result.outcome.value,
        }
        a.commit()
    except BaseException as exc:  # noqa: BLE001
        a.rollback()
        out["probe1_repeatable_read"] = {
            "raised": type(exc).__name__,
            "message": str(exc)[:200],
        }
finally:
    a.close()

# --- PROBE 2: the same, under the project's default READ COMMITTED --------
wipe()
a = Session()
try:
    a.execute(text("SELECT 1"))
    b = Session()
    try:
        do_claim(b)
        b.commit()
    finally:
        b.close()
    try:
        result = do_claim(a)
        out["probe2_read_committed"] = {"raised": None, "outcome": result.outcome.value}
        a.commit()
    except BaseException as exc:  # noqa: BLE001
        a.rollback()
        out["probe2_read_committed"] = {
            "raised": type(exc).__name__,
            "message": str(exc)[:200],
        }
finally:
    a.close()

# --- PROBE 3: claiming twice inside one transaction ----------------------
wipe()
s = Session()
try:
    first = do_claim(s)
    second = do_claim(s)
    out["probe3_twice_in_one_transaction"] = {
        "first": first.outcome.value,
        "second": second.outcome.value,
        "rows": s.execute(text("SELECT count(*) FROM scheduled_jobs")).scalar_one(),
    }
    s.commit()
except BaseException as exc:  # noqa: BLE001
    s.rollback()
    out["probe3_twice_in_one_transaction"] = {"raised": type(exc).__name__}
finally:
    s.close()

# --- PROBE 4: the contention result fed straight back in -----------------
# claim returns scheduled_job=None for LOCK_NOT_ACQUIRED. What does the
# allocator do if a caller passes that through without checking?
wipe()
s = Session()
try:
    contended = do_claim(s, lock=None)
    try:
        create_next_attempt(
            s,
            contended.scheduled_job,  # None
            correlation_id=str(uuid.uuid4()),
            started_at=FIRE,
            lock=HANDLE,
        )
        out["probe4_none_parent"] = {"raised": None, "wrote_row": True}
    except BaseException as exc:  # noqa: BLE001
        out["probe4_none_parent"] = {
            "raised": type(exc).__name__,
            "message": str(exc)[:160],
        }
    s.rollback()
finally:
    s.close()

# --- PROBE 5: a naive scheduled_for -------------------------------------
# canonical_utc() accepts a naive datetime (reads it as UTC); the UtcDateTime
# column rejects one. Does the claim compute a key it can never store?
wipe()
naive = datetime(2026, 5, 1, 9, 0)
naive_key = derive_key(
    job_type=JobType.COLLECT_MARKET_DATA.value,
    scheduled_for=naive,
    config_identity=canonical_config_identity(CONFIG),
)
s = Session()
try:
    handle = LockHandle(
        logical_job_key=naive_key,
        lock_key=lock_key(naive_key),
        connection=None,
        backend=BACKEND_POSTGRESQL,
        exclusion_guaranteed=True,
    )
    do_claim(s, scheduled_for=naive, lock=handle)
    s.commit()
    out["probe5_naive_scheduled_for"] = {"raised": None, "accepted": True}
except BaseException as exc:  # noqa: BLE001
    s.rollback()
    out["probe5_naive_scheduled_for"] = {
        "raised": type(exc).__name__,
        "key_equals_aware_key": naive_key == KEY,
    }
finally:
    s.close()

# --- PROBE 6: a second unique constraint must not be swallowed -----------
# ON CONFLICT names logical_job_key only. A scheduled_job_id collision must
# surface rather than being silently absorbed.
wipe()
s = Session()
try:
    first = do_claim(s)
    s.commit()
    duplicate_external = first.scheduled_job.scheduled_job_id
    s.execute(
        text(
            "INSERT INTO scheduled_jobs (scheduled_job_id, logical_job_key, job_type, "
            "scheduled_for, config_identity, created_at) "
            "VALUES (:e, :k, 'run_research', :t, '{}', :t)"
        ),
        {"e": duplicate_external, "k": "e" * 64, "t": FIRE},
    )
    s.commit()
    out["probe6_duplicate_external_id"] = {"raised": None, "accepted": True}
except BaseException as exc:  # noqa: BLE001
    s.rollback()
    out["probe6_duplicate_external_id"] = {"raised": type(exc).__name__}
finally:
    s.close()

# --- PROBE 7: does a rolled-back allocation leave a committed gap? -------
wipe()
s = Session()
try:
    job = do_claim(s).scheduled_job
    s.commit()
    create_next_attempt(s, job, correlation_id="a", started_at=FIRE, lock=HANDLE)
    s.rollback()
    again = create_next_attempt(s, job, correlation_id="b", started_at=FIRE, lock=HANDLE)
    s.commit()
    out["probe7_gap_after_rollback"] = {"attempt_after_rollback": again.attempt}
finally:
    s.close()

wipe()
engine.dispose()
json.dump(out, sys.stdout, indent=2, default=str)
print()
