"""§7: what happens when a *released* LockHandle is passed back in.

Observation only. Nothing in app/ is modified by this script; it records actual
behaviour so the finding can be classified as a defect or a caller
precondition on evidence rather than on reasoning.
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
from app.database.models import JobType
from app.scheduler import locks as locks_module
from app.scheduler.claims import claim_scheduled_job, create_next_attempt
from app.scheduler.locks import lock_key, release_job_lock, try_acquire_job_lock

URL = os.environ["ATLAS_TEST_DATABASE_URL"]
FIRE = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
CONFIG = {"cadence": "0 12 * * *", "symbols": ["BTC/USDT"]}
KEY = derive_key(
    job_type=JobType.COLLECT_MARKET_DATA.value,
    scheduled_for=FIRE,
    config_identity=canonical_config_identity(CONFIG),
)

findings: dict[str, object] = {"key": KEY, "lock_key": lock_key(KEY)}
engine = create_engine(URL, poolclass=NullPool)
observer = create_engine(URL, poolclass=NullPool)


def advisory_held(key: int) -> bool:
    with observer.connect() as c:
        return bool(
            c.execute(
                text(
                    "SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND granted "
                    "AND ((classid::bigint << 32) | objid::bigint) = :k"
                ),
                {"k": key},
            ).scalar_one()
        )


# --- 1-3: acquire, release, retain the handle -----------------------------
connection = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
handle = try_acquire_job_lock(connection, KEY)
assert handle is not None
findings["acquired"] = True
findings["server_holds_after_acquire"] = advisory_held(handle.lock_key)

released = release_job_lock(handle)
findings["release_confirmed"] = released
findings["server_holds_after_release"] = advisory_held(handle.lock_key)

# What does the handle itself now say? This is the question §7 asks: does the
# object expose enough state to reject itself?
findings["handle_fields_after_release"] = {
    "logical_job_key": handle.logical_job_key,
    "lock_key": handle.lock_key,
    "backend": handle.backend,
    "exclusion_guaranteed": handle.exclusion_guaranteed,
    "connection_is_none": handle.connection is None,
}
findings["handle_describe_after_release"] = handle.describe()
# The module's private registry is the only place the release is recorded.
findings["private_HELD_still_lists_key"] = handle.lock_key in locks_module._HELD.get(
    handle.connection, set()
)

# --- 4: pass the stale handle into the Step 4 helpers ---------------------
Session = sessionmaker(bind=engine, expire_on_commit=False)
session = Session()
try:
    result = claim_scheduled_job(
        session,
        job_type=JobType.COLLECT_MARKET_DATA,
        scheduled_for=FIRE,
        config=CONFIG,
        lock=handle,
    )
    findings["claim_with_stale_handle"] = {
        "raised": None,
        "outcome": result.outcome.value,
    }
    attempt = create_next_attempt(
        session,
        result.scheduled_job,
        correlation_id=str(uuid.uuid4()),
        started_at=FIRE,
        lock=handle,
    )
    findings["allocate_with_stale_handle"] = {"raised": None, "attempt": attempt.attempt}
    session.commit()
    findings["committed"] = True
except BaseException as exc:  # noqa: BLE001 - recording, not handling
    session.rollback()
    findings["claim_with_stale_handle"] = findings.get(
        "claim_with_stale_handle", {"raised": type(exc).__name__, "message": str(exc)}
    )
    findings["allocate_with_stale_handle"] = {
        "raised": type(exc).__name__,
        "message": str(exc),
    }
    findings["committed"] = False
finally:
    session.close()

# --- 5: the risk this creates - someone else legitimately holds the lock --
other = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
legit = try_acquire_job_lock(other, KEY)
findings["another_session_acquired_while_stale_handle_in_use"] = legit is not None

second = Session()
try:
    # The stale-handle holder allocates again while the legitimate owner also
    # would. Does the database stop a duplicate?
    stored = second.execute(
        text("SELECT id FROM scheduled_jobs WHERE logical_job_key = :k"), {"k": KEY}
    ).scalar_one()
    second.execute(
        text(
            "INSERT INTO job_attempts (job_attempt_id, scheduled_job_fk, attempt, "
            "status, correlation_id, started_at) "
            "VALUES (:i, :j, 1, 'RUNNING', 'dup', :t)"
        ),
        {"i": str(uuid.uuid4()), "j": stored, "t": FIRE},
    )
    second.commit()
    findings["duplicate_attempt_1_accepted"] = True
except BaseException as exc:  # noqa: BLE001
    second.rollback()
    findings["duplicate_attempt_1_accepted"] = False
    findings["duplicate_attempt_1_error"] = type(exc).__name__
finally:
    second.close()

if legit is not None:
    release_job_lock(legit)
other.close()
connection.close()

with observer.connect() as c:
    findings["final_scheduled_jobs"] = c.execute(
        text("SELECT count(*) FROM scheduled_jobs")
    ).scalar_one()
    findings["final_job_attempts"] = c.execute(
        text("SELECT count(*) FROM job_attempts")
    ).scalar_one()

engine.dispose()
observer.dispose()
json.dump(findings, sys.stdout, indent=2, default=str)
print()
