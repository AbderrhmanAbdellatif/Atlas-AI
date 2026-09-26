"""Synthetic durable attempts shared by Step 7 tests only."""
from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.database.identity import canonical_config_identity, logical_job_key
from app.database.models import JobType
from app.scheduler.claims import claim_scheduled_job, create_next_attempt
from app.scheduler.locks import job_lock
from app.scheduler.reconciliation import AttemptLease

NOW = datetime(2026, 9, 27, 12, tzinfo=UTC)
OLD = NOW - timedelta(hours=2)
LEASE = AttemptLease(3600, 1800)
CONFIG = {"symbols": ["BTC/USDT"], "password": "SYNTHETIC-STEP7-PRIVATE"}


def key_for(fire=OLD):
    return logical_job_key(job_type=JobType.COLLECT_MARKET_DATA.value, scheduled_for=fire,
                           config_identity=canonical_config_identity(CONFIG))


def seed(engine, *, started_at=OLD, fire=OLD):
    lock_engine = create_engine(engine.url, poolclass=NullPool)
    try:
        with (
            job_lock(lock_engine, key_for(fire), single_process_fallback=True) as handle,
            Session(engine) as session,
        ):
            claim = claim_scheduled_job(session, job_type=JobType.COLLECT_MARKET_DATA,
                                        scheduled_for=fire, config=CONFIG, lock=handle)
            row = create_next_attempt(session, claim.scheduled_job, lock=handle,
                                      started_at=started_at, correlation_id="step7-correlation")
            attempt_id = row.id
            session.commit()
    finally:
        lock_engine.dispose()
    return attempt_id
