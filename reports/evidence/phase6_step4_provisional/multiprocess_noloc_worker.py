"""Claim the same key from many processes with the LOCK DELIBERATELY BYPASSED.

This is the only way to test what the brief actually asks about: whether the
INSERT ... ON CONFLICT DO NOTHING is atomic. With the advisory lock in place
the lock serialises everything and the conflict path is never reached, so a
green result there says nothing about the statement itself.

Each process passes a synthetic LockHandle naming the right job, so the
precondition check passes and every process arrives at the INSERT at once.
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.database.identity import canonical_config_identity, logical_job_key
from app.database.models import JobType
from app.scheduler.claims import claim_scheduled_job
from app.scheduler.locks import BACKEND_POSTGRESQL, LockHandle, lock_key

url, start_at = sys.argv[1], float(sys.argv[2])
FIRE = datetime(2026, 5, 1, 9, 0, tzinfo=UTC)
CONFIG = {"cadence": "hourly", "symbols": ["BTC/USDT"]}
key = logical_job_key(
    job_type=JobType.COLLECT_MARKET_DATA.value,
    scheduled_for=FIRE,
    config_identity=canonical_config_identity(CONFIG),
)
handle = LockHandle(
    logical_job_key=key,
    lock_key=lock_key(key),
    connection=None,
    backend=BACKEND_POSTGRESQL,
    exclusion_guaranteed=True,
)

while time.time() < start_at:
    time.sleep(0.001)

engine = create_engine(url, poolclass=NullPool)
record: dict[str, object] = {"pid": os.getpid()}
try:
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        result = claim_scheduled_job(
            session,
            job_type=JobType.COLLECT_MARKET_DATA,
            scheduled_for=FIRE,
            config=CONFIG,
            lock=handle,
        )
        session.commit()
        record["outcome"] = result.outcome.value
        record["scheduled_job_id"] = result.scheduled_job.scheduled_job_id
    finally:
        session.close()
except BaseException as exc:  # noqa: BLE001
    record["outcome"] = "error"
    record["error"] = type(exc).__name__
    record["message"] = str(exc)[:200]
finally:
    engine.dispose()

print(json.dumps(record), flush=True)
