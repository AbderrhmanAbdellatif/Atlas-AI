"""Row builders for the Phase 7 step 5B1a manual-research read tests.

No HTTP route creates a run request in this step, so the tests write the rows
directly, shaped exactly as the step 5B1b submission route will: a server UUID,
an idempotency key, a body fingerprint, and the manual job's key from
``app.database.identity.manual_research_identity``. A "manual job" is then the
``scheduled_jobs`` row the scheduler will claim for that request - built from
the same trusted configuration, so its key matches the request's.

Specifications and their hypothesis are written as plain rows rather than
through the Phase 4 validator: the reads under test only need rows that
satisfy the schema. Sentinels are planted in every column the API must not
serve - a specification's name, document, provenance and validation issues,
and (through ``Ops.attempt``) an attempt's ``detail``.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.database.identity import (
    canonical_config_identity,
    manual_research_config,
    manual_research_identity,
)
from app.database.models import (
    HypothesisRecord,
    ResearchRunRequest,
    ScheduledJob,
    SpecificationRecord,
)
from tests.operations_support import T0, Ops

NAME_SENTINEL = "SENTINEL-SPEC-NAME"
DOCUMENT_SENTINEL = "SENTINEL-SPEC-DOCUMENT"
PROVENANCE_SENTINEL = "SENTINEL-SPEC-PROVENANCE"
ISSUES_SENTINEL = "SENTINEL-SPEC-ISSUES"
DECLARED_SENTINEL = "SENTINEL-DECLARED"
KEY_PREFIX = "idem-key-"

HYPOTHESIS_ID = "hyp-0001"


def fingerprint(specification_id: str, specification_version: int, split_role: str) -> str:
    """The canonical-body fingerprint the submission route will store."""
    body = canonical_config_identity({
        "specification_id": specification_id,
        "specification_version": specification_version,
        "split_role": split_role,
    })
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class ResearchOps(Ops):
    """``Ops`` plus specifications, run requests and the manual jobs they become."""

    def __init__(self, session: Session) -> None:
        super().__init__(session)
        self._hypothesis = False
        self._keys = 0

    def _ensure_hypothesis(self) -> None:
        if self._hypothesis:
            return
        self.session.add(HypothesisRecord(
            hypothesis_id=HYPOTHESIS_ID, version=1, content_hash="h" * 64,
            title="t", statement="s", rationale="r", content={"draft": True},
            symbol_list="BTC/USDT", timeframe="1h", status="validated",
            author_type="human", created_at=T0,
        ))
        self.session.commit()
        self._hypothesis = True

    def specification(
        self,
        specification_id: str,
        version: int = 1,
        *,
        status: str = "accepted",
        created_at: datetime | None = None,
        timeframe: str = "1h",
        symbols: tuple[str, ...] = ("BTC/USDT", "ETH/USDT"),
    ) -> SpecificationRecord:
        self._ensure_hypothesis()
        row = SpecificationRecord(
            specification_id=specification_id, version=version,
            specification_hash=hashlib.sha256(f"{specification_id}:{version}".encode()).hexdigest(),
            hypothesis_id=HYPOTHESIS_ID, hypothesis_version=1,
            name=NAME_SENTINEL, declared_version=DECLARED_SENTINEL, schema_version="1",
            timeframe=timeframe, symbol_list=",".join(symbols),
            document={"rules": DOCUMENT_SENTINEL}, status=status, validator_version="v1",
            compiler_version=None,
            validation_issues={"issues": [ISSUES_SENTINEL]} if status == "rejected" else None,
            author_type="model", provenance={"model_output": PROVENANCE_SENTINEL},
            created_at=created_at or self._tick(),
        )
        self.session.add(row)
        self.session.commit()
        return row

    def request(
        self,
        specification: SpecificationRecord,
        split_role: str = "validation",
        *,
        requested_at: datetime | None = None,
        idempotency_key: str | None = None,
    ) -> ResearchRunRequest:
        """A run request exactly as the submission route will record it."""
        self._keys += 1
        run_request_id = str(uuid.uuid4())
        at = requested_at or self._tick()
        identity = manual_research_identity(
            run_request_id=run_request_id,
            specification_id=specification.specification_id,
            specification_version=specification.version,
            split_role=split_role,
            requested_at=at,
        )
        row = ResearchRunRequest(
            run_request_id=run_request_id,
            idempotency_key=idempotency_key or f"{KEY_PREFIX}{self._keys:08d}",
            request_fingerprint=fingerprint(
                specification.specification_id, specification.version, split_role
            ),
            specification_id=specification.specification_id,
            specification_version=specification.version,
            split_role=split_role,
            requested_at=at,
            logical_job_key=identity.logical_job_key,
        )
        self.session.add(row)
        self.session.commit()
        return row

    def manual_job(self, request: ResearchRunRequest) -> ScheduledJob:
        """The job the scheduler will claim for ``request``, keyed identically."""
        config = manual_research_config(
            run_request_id=request.run_request_id,
            specification_id=request.specification_id,
            specification_version=request.specification_version,
            split_role=request.split_role,
        )
        job = self.job("run_research", request.requested_at, config)
        assert job.logical_job_key == request.logical_job_key
        return job

    def request_in_state(
        self, specification: SpecificationRecord, state: str, **kwargs: Any
    ) -> tuple[ResearchRunRequest, str | None]:
        """A request whose derived status will be ``state``; and its attempt id."""
        request = self.request(specification, **kwargs)
        if state == "queued":
            return request, None
        job = self.manual_job(request)
        if state == "claimed_without_attempt":
            return request, None
        attempt = self.attempt(job, {
            "running": "RUNNING", "succeeded": "SUCCEEDED",
            "skipped": "SKIPPED", "failed": "FAILED",
        }[state])
        return request, attempt.job_attempt_id


def fire(hours: int) -> datetime:
    return T0 + timedelta(hours=hours)
