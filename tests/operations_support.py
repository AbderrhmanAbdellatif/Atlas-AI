"""Row builders for the Phase 7 operational read API tests.

Rows are written through the ORM exactly as the accepted writers shape them:
an attempt is inserted ``RUNNING`` and closed once (the insert and close guards,
and on PostgreSQL the triggers, refuse anything else), identities come from
``app.database.identity``, and nothing here calls the scheduler or the delivery
code - the reads under test must not depend on them either.

The sentinels are planted where a leak would come from: a delivery job's
config names its recipient, attempt ``detail`` carries text, and a report's
payload and citations carry evidence. The tests then look for each sentinel in
the serialised response.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.database.identity import canonical_config_identity, logical_job_key, recipient_key
from app.database.models import (
    AnalysisReport,
    Delivery,
    DeliveryAttempt,
    JobAttempt,
    ScheduledJob,
)

T0 = datetime(2026, 10, 1, tzinfo=UTC)

RECIPIENT_NAME = "SENTINEL-RECIPIENT-NAME-ops-desk"
DETAIL_SENTINEL = "SENTINEL-ATTEMPT-DETAIL"
PAYLOAD_SENTINEL = "SENTINEL-REPORT-PAYLOAD"
CITED_SENTINEL = "SENTINEL-CITED-EXPERIMENT"

#: What each job type's config looks like, shaped like the accepted writers'.
CONFIGS: dict[str, dict[str, Any]] = {
    "collect_market_data": {
        "cadence_seconds": 3600, "exchange": "binance", "symbols": ["BTC/USDT"],
        "timeframes": ["1h"],
    },
    "run_research": {
        "cadence_seconds": 3600, "specification_id": "spec-1", "specification_version": 2,
        "split_role": "validation",
    },
    "build_report": {
        "cadence_seconds": 3600, "report_kind": "walk_forward_summary",
        "specification_hash": "a" * 64, "split_role": "validation",
    },
    "deliver_report": {
        "cadence_seconds": 3600, "recipient": RECIPIENT_NAME,
        "report": {"cadence_seconds": 3600, "report_kind": "walk_forward_summary",
                   "specification_hash": "a" * 64, "split_role": "validation"},
    },
}

ERROR_FOR = {"FAILED": "unhandled_error", "SKIPPED": "no_qualifying_evidence"}
DELIVERY_ERROR_FOR = {"FAILED": "transport_unavailable", "UNKNOWN": "transport_timeout"}


class Ops:
    """Builds rows in its own session and commits each one."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self._clock = T0

    def _tick(self) -> datetime:
        self._clock += timedelta(seconds=1)
        return self._clock

    def report(
        self,
        *,
        generated_at: datetime | None = None,
        kind: str = "walk_forward_summary",
        market: tuple[str, str, str] | None = ("binance", "BTC/USDT", "1h"),
        filters: dict[str, Any] | None = None,
    ) -> str:
        report_id = str(uuid.uuid4())
        payload = {"evidence": PAYLOAD_SENTINEL, "report_id": report_id}
        comparability = (
            None if market is None
            else {"exchange": market[0], "symbol": market[1], "timeframe": market[2],
                  "config_hash": "c" * 64}
        )
        row = AnalysisReport(
            report_id=report_id,
            report_kind=kind,
            schema_version="1",
            as_of=T0,
            filters=filters if filters is not None else {
                "specification_hash": "a" * 64, "split_role": "validation",
                "exchange": "binance",
            },
            comparability_key=comparability,
            payload=payload,
            report_hash=hashlib.sha256(json.dumps(payload).encode()).hexdigest(),
            aggregator_version="agg-1",
            code_version=None,
            cited_experiment_ids=[CITED_SENTINEL],
            cited_evaluation_ids=[CITED_SENTINEL],
            simulated=True,
            generated_at=generated_at or self._tick(),
        )
        self.session.add(row)
        self.session.commit()
        return report_id

    def job(
        self, job_type: str, scheduled_for: datetime, config: dict[str, Any] | None = None
    ) -> ScheduledJob:
        identity = canonical_config_identity(config if config is not None else CONFIGS[job_type])
        row = ScheduledJob(
            scheduled_job_id=str(uuid.uuid4()),
            logical_job_key=logical_job_key(
                job_type=job_type, scheduled_for=scheduled_for, config_identity=identity
            ),
            job_type=job_type,
            scheduled_for=scheduled_for,
            config_identity=identity,
        )
        self.session.add(row)
        self.session.commit()
        return row

    def attempt(
        self,
        job: ScheduledJob,
        status: str,
        *,
        attempt: int | None = None,
        report_id: str | None = None,
        error_class: str | None = None,
    ) -> JobAttempt:
        """Insert RUNNING, then close once - the only shape the guards allow."""
        if attempt is None:
            attempt = 1 + sum(
                1 for row in self.session.query(JobAttempt).filter_by(scheduled_job_fk=job.id)
            )
        started = self._tick()
        row = JobAttempt(
            job_attempt_id=str(uuid.uuid4()),
            scheduled_job_fk=job.id,
            attempt=attempt,
            status="RUNNING",
            correlation_id=str(uuid.uuid4()),
            started_at=started,
        )
        self.session.add(row)
        self.session.commit()
        if status != "RUNNING":
            row.status = status
            row.finished_at = started + timedelta(milliseconds=500)
            row.error_class = error_class or ERROR_FOR.get(status)
            row.report_id = report_id
            row.detail = {"note": DETAIL_SENTINEL, "recipient": RECIPIENT_NAME}
            self.session.commit()
        return row

    def delivery(self, report_id: str, *, reference: str = RECIPIENT_NAME) -> Delivery:
        row = Delivery(
            delivery_id=str(uuid.uuid4()),
            report_id=report_id,
            channel="telegram",
            recipient_key=recipient_key(channel="telegram", recipient_reference=reference),
            created_at=self._tick(),
        )
        self.session.add(row)
        self.session.commit()
        return row

    def delivery_attempt(self, delivery: Delivery, status: str) -> DeliveryAttempt:
        number = 1 + sum(
            1 for row in self.session.query(DeliveryAttempt).filter_by(delivery_fk=delivery.id)
        )
        started = self._tick()
        row = DeliveryAttempt(
            delivery_attempt_id=str(uuid.uuid4()),
            delivery_fk=delivery.id,
            attempt=number,
            status="RUNNING",
            correlation_id=str(uuid.uuid4()),
            started_at=started,
        )
        self.session.add(row)
        self.session.commit()
        if status != "RUNNING":
            row.status = status
            row.finished_at = started + timedelta(milliseconds=500)
            row.error_class = DELIVERY_ERROR_FOR.get(status)
            row.detail = {"note": DETAIL_SENTINEL, "recipient": RECIPIENT_NAME}
            self.session.commit()
        return row


def fire(minutes: int) -> datetime:
    """A scheduled_for on the hour grid, ``minutes`` after T0."""
    return T0 + timedelta(minutes=minutes)


def all_sentinels() -> tuple[str, ...]:
    return (RECIPIENT_NAME, DETAIL_SENTINEL, PAYLOAD_SENTINEL, CITED_SENTINEL)


def populate_everything(ops: Ops) -> dict[str, str]:
    """One full fire, with a sentinel wherever a leak could start."""
    when = fire(0)
    report_id = ops.report()
    ops.attempt(ops.job("collect_market_data", when), "SUCCEEDED")
    ops.attempt(ops.job("run_research", when), "SKIPPED")
    report_job = ops.job("build_report", when)
    ops.attempt(report_job, "SUCCEEDED", report_id=report_id)
    delivery_job = ops.job("deliver_report", when)
    ops.attempt(delivery_job, "SKIPPED", error_class="delivery_unconfirmed")
    delivery = ops.delivery(report_id)
    ops.delivery_attempt(delivery, "UNKNOWN")
    return {
        "recipient_key": delivery.recipient_key,
        "logical_job_key": delivery_job.logical_job_key,
        "config_identity": delivery_job.config_identity,
    }


def populate_many(ops: Ops, groups: int, *, start: int = 0) -> None:
    for index in range(start, start + groups):
        when = fire(index * 60)
        report_id = ops.report()
        ops.attempt(ops.job("collect_market_data", when), "SUCCEEDED")
        research = ops.job("run_research", when)
        ops.attempt(research, "FAILED")
        ops.attempt(research, "SUCCEEDED")
        ops.attempt(ops.job("build_report", when), "SUCCEEDED", report_id=report_id)
        ops.attempt(ops.job("deliver_report", when), "SUCCEEDED", report_id=report_id)
        delivery = ops.delivery(report_id)
        ops.delivery_attempt(delivery, "FAILED")
        ops.delivery_attempt(delivery, "CONFIRMED_SUCCESS")
