"""One OS process that claims the same job. Stronger than threads: no GIL."""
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
from app.scheduler.claims import claim_scheduled_job, create_next_attempt
from app.scheduler.locks import job_lock

url, start_at = sys.argv[1], float(sys.argv[2])
FIRE = datetime(2026, 5, 1, 9, 0, tzinfo=UTC)
CONFIG = {"cadence": "hourly", "symbols": ["BTC/USDT"]}
key = logical_job_key(
    job_type=JobType.COLLECT_MARKET_DATA.value,
    scheduled_for=FIRE,
    config_identity=canonical_config_identity(CONFIG),
)

# Every process waits for the same wall-clock instant, so they genuinely race.
while time.time() < start_at:
    time.sleep(0.001)

engine = create_engine(url, poolclass=NullPool)
record: dict[str, object] = {"pid": os.getpid()}
try:
    with job_lock(engine, key) as lock:
        if lock is None:
            record["outcome"] = "lock_not_acquired"
        else:
            session = sessionmaker(bind=engine, expire_on_commit=False)()
            try:
                result = claim_scheduled_job(
                    session,
                    job_type=JobType.COLLECT_MARKET_DATA,
                    scheduled_for=FIRE,
                    config=CONFIG,
                    lock=lock,
                )
                attempt = create_next_attempt(
                    session,
                    result.scheduled_job,
                    correlation_id=str(uuid.uuid4()),
                    started_at=FIRE,
                    lock=lock,
                )
                session.commit()
                record["outcome"] = result.outcome.value
                record["attempt"] = attempt.attempt
            finally:
                session.close()
except BaseException as exc:  # noqa: BLE001
    record["outcome"] = "error"
    record["error"] = type(exc).__name__
    record["message"] = str(exc)[:160]
finally:
    engine.dispose()

print(json.dumps(record), flush=True)
