"""Shared fixtures for the Step 12 jobs: research history, report evidence, a crash child.

Everything is built through the accepted service layers (``research_history``
from the Phase 5 helpers), so a Step 12 test exercises the real Phase 4/5
authorities rather than a fixture shaped to pass.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import create_engine, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.database.identity import canonical_config_identity, logical_job_key
from app.database.models import JobType, OhlcvCandle
from tests.phase3_helpers import EXCHANGE, NOW
from tests.phase5_helpers import AS_OF, add_collection_run, research_history

#: The report job's as_of is its fire time; this one is after every window.
REPORT_FIRE = AS_OF
#: A research fire time; evaluate_specification's clock is NOW (after the candles).
RESEARCH_FIRE = NOW + timedelta(hours=1)


def step12_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = dict(exchange_id=EXCHANGE)
    values.update(overrides)
    return Settings(_env_file=None, **values)


def seed_rule(session: Session, *, roles: tuple[str, ...] = ()) -> dict[str, Any]:
    """A validated hypothesis and an accepted rule, with evaluations for ``roles``."""
    return research_history(session, roles=roles)


def seed_report_evidence(
    session: Session, *, roles: tuple[str, ...] = ("development", "validation")
) -> dict[str, Any]:
    """Research history plus the Phase 2 collection lineage suitability reads."""
    history = research_history(session, roles=roles)
    run = add_collection_run(session)
    session.execute(update(OhlcvCandle).values(collection_run_id=run.id))
    session.commit()
    return history


def job_key(job_type: JobType, fire: datetime, config: dict[str, Any]) -> str:
    return logical_job_key(job_type=job_type.value, scheduled_for=fire,
                           config_identity=canonical_config_identity(config))


def crash_mid_report(url: str, conn, specification_hash: str, fire_iso: str) -> None:
    """Child process: RUNNING committed, then block inside the Phase 5 façade."""
    from app.evaluation import report as phase5_report
    from app.scheduler.research_jobs import ReportJob, run_report_job

    engine = create_engine(url)

    def block(*args, **kwargs):  # noqa: ARG001
        with engine.connect() as c:
            lock_pid = c.scalar(text(
                "SELECT pid FROM pg_locks WHERE locktype='advisory' AND granted "
                "AND database=(SELECT oid FROM pg_database WHERE datname=current_database())"))
        conn.send({"lock_pid": lock_pid})
        time.sleep(300)

    phase5_report.build_evaluation_report = block
    run_report_job(engine=engine, session_factory=sessionmaker(engine),
                   scheduled_for=datetime.fromisoformat(fire_iso),
                   job=ReportJob(specification_hash, "development", 86400),
                   settings=step12_settings(), correlation_id="step12-crash",
                   now=lambda: NOW)
