"""Read-only operational views for the dashboard (Phase 7 step 2B).

Every route here reads, through ``app.database.operations_read``. There is no
POST, PUT, PATCH or DELETE, and nothing a caller sends can name a job, a fire
time, a recipient or a report to act on: the only inputs are filters from fixed
vocabularies, a page size, and a cursor this API issued.

Like ``/info`` and ``/research``, these routes are unauthenticated behind the
loopback binding - a limitation stated in docs/phase-5.md S13, not changed
here.

Response models are explicit and closed (``extra="forbid"``). The allowlisted
projections - :class:`JobSubjectView` and, in ``research``, the report scope -
are typed models rather than dictionaries, so the allowlist is the schema and
OpenAPI shows it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Generic, Literal, TypeVar

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.dependencies import get_db, settings_from_request
from app.config import Settings
from app.database import manual_research_read as manual_reads
from app.database import market_data_read as market_reads
from app.database import operations_read as reads
from app.database.models import DeliveryChannel, JobAttemptStatus, JobType

router = APIRouter(prefix="/operations", tags=["operations"])

T = TypeVar("T")


class ClosedModel(BaseModel):
    """A response model that serialises its declared fields and nothing else."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)


class Page(ClosedModel, Generic[T]):
    """One page of a newest-first list. Follow ``next_cursor`` for the next."""

    items: list[T]
    next_cursor: str | None = Field(
        description="Opaque. Pass back unchanged as `cursor`; null on the last page."
    )
    limit: int = Field(description="The page size that was applied.")


JobTypeName = Literal["collect_market_data", "run_research", "build_report", "deliver_report"]
JobStatusName = Literal["RUNNING", "SUCCEEDED", "FAILED", "SKIPPED"]


class AttemptView(ClosedModel):
    job_attempt_id: str
    scheduled_job_id: str
    job_type: JobTypeName
    scheduled_for: datetime
    attempt: int = Field(description="1-based, per logical job.")
    status: JobStatusName
    error_class: str | None = Field(
        description="A JobErrorClass code; null exactly when RUNNING or SUCCEEDED."
    )
    started_at: datetime
    finished_at: datetime | None
    report_id: str | None
    correlation_id: str
    trigger: Literal["scheduled", "manual"] = Field(description=(
        "`manual` when the job is a manual research run (a run request names it), "
        "otherwise `scheduled`. Derived from the run-request record, never stored."
    ))
    run_request_id: str | None = Field(
        description="The manual run request this job came from; null for a scheduled job."
    )


class AttemptSummaryView(ClosedModel):
    attempt: int
    status: JobStatusName
    error_class: str | None
    started_at: datetime
    finished_at: datetime | None
    report_id: str | None


class JobSubjectView(ClosedModel):
    """The allowlisted projection of a job's configuration. Exactly these fields.

    Everything else in the stored configuration - including a delivery job's
    recipient - is never serialised.
    """

    specification_id: str | None
    specification_version: int | None
    specification_hash: str | None
    split_role: str | None
    report_kind: str | None


class GroupJobView(ClosedModel):
    scheduled_job_id: str
    job_type: JobTypeName
    subject: JobSubjectView
    attempt_count: int
    latest_attempt: AttemptSummaryView | None = Field(
        description="The highest-numbered attempt; null if the job has none."
    )


class StageCountsView(ClosedModel):
    """Counts over each job's latest attempt, so a mixed stage stays inspectable."""

    failed: int
    running: int
    no_attempt: int
    skipped: int
    succeeded: int


class StageView(ClosedModel):
    stage: Literal["collection", "research", "report", "delivery"]
    state: Literal["not_scheduled", "failed", "running", "no_attempt", "skipped", "succeeded"] = (
        Field(description=(
            "First match wins: no jobs -> not_scheduled; any latest FAILED -> failed; "
            "any RUNNING -> running; any job with no attempt -> no_attempt; "
            "any SKIPPED -> skipped; otherwise succeeded."
        ))
    )
    counts: StageCountsView
    jobs: list[GroupJobView]


SCHEDULED_FOR_KEY_DESCRIPTION = (
    "Presentation grouping key ONLY: the canonical UTC spelling of the exact "
    "`scheduled_for` the group's jobs share. It is NOT a persisted run ID, NOT a "
    "fire ID and NOT a pipeline identity - Atlas persists no fire-level identity - "
    "and it is never accepted as request input."
)


class ScheduledGroupView(ClosedModel):
    """Jobs whose `scheduled_for` is exactly equal, shown as pipeline stages."""

    scheduled_for_key: str = Field(description=SCHEDULED_FOR_KEY_DESCRIPTION)
    scheduled_for: datetime
    stages: list[StageView] = Field(
        description="Always collection, research, report, delivery, in that order."
    )
    report_ids: list[str] = Field(description=(
        "Reports recorded on SUCCEEDED build_report attempts of this group's jobs "
        "(each job's highest such attempt). Never the newest report."
    ))


DeliveryStateName = Literal["confirmed", "unknown", "failed", "in_progress", "no_attempt"]


class DeliveryAttemptSummaryView(ClosedModel):
    attempt: int
    status: Literal["RUNNING", "CONFIRMED_SUCCESS", "FAILED", "UNKNOWN"]
    error_class: str | None = Field(description="A DeliveryErrorClass code.")
    started_at: datetime
    finished_at: datetime | None


class DeliveryView(ClosedModel):
    """One intended delivery. No recipient, recipient key, token or transport text."""

    delivery_id: str
    report_id: str
    channel: Literal["telegram"]
    created_at: datetime
    attempt_count: int
    state: DeliveryStateName = Field(description=(
        "confirmed if any attempt was CONFIRMED_SUCCESS; otherwise the latest attempt: "
        "UNKNOWN -> unknown, FAILED -> failed, RUNNING -> in_progress; none -> no_attempt."
    ))
    latest_attempt: DeliveryAttemptSummaryView | None
    last_activity_at: datetime | None = Field(
        description="Latest finished_at (or started_at while running) over all attempts."
    )


class OperationsErrorView(ClosedModel):
    """The 422 body of a refused read, at the top level: ``{reason, detail}``."""

    reason: Literal["invalid_limit", "invalid_cursor", "invalid_filter"]
    detail: str


#: Declared on each Step 2B route, so OpenAPI documents this body for 422.
#: Every parameter of these routes is received as text and validated here, so
#: FastAPI's own validation error cannot occur on them and is not documented.
REFUSAL_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        "model": OperationsErrorView,
        "description": "The read was refused: invalid limit, cursor or filter.",
    }
}


def refuse(error: reads.OperationsReadError) -> JSONResponse:
    """A refused read: 422 with ``{"reason": ..., "detail": ...}`` at the top level.

    Returned rather than raised. An ``HTTPException`` would be wrapped by
    FastAPI as ``{"detail": {...}}``, and a global handler would change every
    other route; a response returned by these four routes changes only them.
    """
    body = OperationsErrorView(reason=error.reason, detail=error.detail)  # type: ignore[arg-type]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, content=body.model_dump()
    )


def _enum_list(description: str, values: tuple[str, ...]) -> object:
    return Query(
        description=f"{description} Repeatable.",
        json_schema_extra={"items": {"type": "string", "enum": list(values)}},
    )


def limit_query(maximum: int, default: int) -> object:
    """``limit`` as OpenAPI documents it: one integer in range.

    The declared parameter is documentation only. The value used is parsed by
    :func:`page_limit` from the raw query, so that every malformed form gets
    the ``invalid_limit`` refusal rather than FastAPI's own validation shape -
    locally, for these routes, with no global handler.
    """
    return Query(
        description=f"Page size, 1-{maximum}; default {default}.",
        json_schema_extra={"type": "integer", "minimum": 1, "maximum": maximum},
    )


def page_limit(request: Request, *, default: int, maximum: int) -> int:
    """The page size from every raw ``limit`` value, or ``invalid_limit``."""
    return reads.parse_limit(
        request.query_params.getlist("limit"), default=default, maximum=maximum
    )


LimitQuery = Annotated[str | None, limit_query(reads.LIST_MAX_LIMIT, reads.LIST_DEFAULT_LIMIT)]
CursorQuery = Annotated[
    str | None, Query(description="The `next_cursor` of the previous page, unchanged.")
]


@router.get(
    "/attempts",
    response_model=Page[AttemptView],
    responses=REFUSAL_RESPONSES,
    summary="Job attempts, newest first",
)
def list_attempts(
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    job_type: Annotated[
        list[str] | None, _enum_list("Only these job types.", JobType.values())
    ] = None,
    status_filter: Annotated[
        list[str] | None,
        Query(
            alias="status",
            description="Only attempts with these statuses. Repeatable.",
            json_schema_extra={
                "items": {"type": "string", "enum": list(JobAttemptStatus.values())}
            },
        ),
    ] = None,
    limit: LimitQuery = None,
    cursor: CursorQuery = None,
) -> Page[AttemptView] | JSONResponse:
    del limit  # documented above; parsed from the raw query by page_limit
    try:
        size = page_limit(request, default=reads.LIST_DEFAULT_LIMIT, maximum=reads.LIST_MAX_LIMIT)
        page = reads.read_attempts(
            session, job_types=job_type, statuses=status_filter, limit=size, cursor=cursor
        )
    except reads.OperationsReadError as error:
        return refuse(error)
    return Page[AttemptView].model_validate(page)


@router.get(
    "/scheduled-groups",
    response_model=Page[ScheduledGroupView],
    responses=REFUSAL_RESPONSES,
    summary="Jobs grouped by exact scheduled_for, newest first",
    description=(
        "Groups jobs by exact `scheduled_for` equality for presentation. "
        + SCHEDULED_FOR_KEY_DESCRIPTION
    ),
)
def list_scheduled_groups(
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    limit: Annotated[
        str | None, limit_query(reads.GROUPS_MAX_LIMIT, reads.GROUPS_DEFAULT_LIMIT)
    ] = None,
    cursor: CursorQuery = None,
) -> Page[ScheduledGroupView] | JSONResponse:
    del limit  # documented above; parsed from the raw query by page_limit
    try:
        size = page_limit(
            request, default=reads.GROUPS_DEFAULT_LIMIT, maximum=reads.GROUPS_MAX_LIMIT
        )
        page = reads.read_scheduled_groups(session, limit=size, cursor=cursor)
    except reads.OperationsReadError as error:
        return refuse(error)
    return Page[ScheduledGroupView].model_validate(page)


@router.get(
    "/deliveries",
    response_model=Page[DeliveryView],
    responses=REFUSAL_RESPONSES,
    summary="Deliveries, newest first",
)
def list_deliveries(
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    report_id: Annotated[str | None, Query(description="Only this report's deliveries.")] = None,
    channel: Annotated[
        str | None,
        Query(
            description="Only this channel.",
            json_schema_extra={"enum": list(DeliveryChannel.values())},
        ),
    ] = None,
    limit: LimitQuery = None,
    cursor: CursorQuery = None,
) -> Page[DeliveryView] | JSONResponse:
    del limit  # documented above; parsed from the raw query by page_limit
    try:
        size = page_limit(request, default=reads.LIST_DEFAULT_LIMIT, maximum=reads.LIST_MAX_LIMIT)
        page = reads.read_deliveries(
            session, report_id=report_id, channel=channel, limit=size, cursor=cursor
        )
    except reads.OperationsReadError as error:
        return refuse(error)
    return Page[DeliveryView].model_validate(page)


# ==========================================================================
# Phase 7 step 3B: Assets and Market Data (app/database/market_data_read.py)
#
# Configured series come from THIS API process's settings, as one exact-string
# set. The scheduler runs as its own process; these settings are not proof of
# its configuration. Nothing here says "tracked", "healthy", "open" or
# "resolved", and no coverage or gap judgement is computed.
# ==========================================================================

Outcome = Literal["succeeded", "partial", "failed", "unfinished"]

OUTCOME_DESCRIPTION = (
    "`unfinished` when the run has no finished_at, whatever its provisional stored status; "
    "otherwise the stored status."
)


class SeriesRefView(ClosedModel):
    exchange: str
    symbol: str
    timeframe: str


class LatestOutcomeCountsView(ClosedModel):
    succeeded: int
    partial: int
    failed: int
    unfinished: int


class MarketSummaryView(ClosedModel):
    """Counts of configured and stored facts. No tracked count, no health score."""

    configured_series: int = Field(
        description="Distinct exact (exchange_id, symbol, timeframe) triples in the API settings."
    )
    series_with_candles: int
    series_with_collection_runs: int
    persisted_markets: int
    latest_collection_outcomes: LatestOutcomeCountsView = Field(
        description="Each series' highest-id collection run, by outcome. " + OUTCOME_DESCRIPTION
    )
    configuration_source: Literal["api_settings"] = Field(
        description=(
            "Configured series are read from the API process's settings. They are not proof "
            "of the scheduler process's configuration."
        )
    )


class StoredMarketView(ClosedModel):
    base: str
    quote: str
    market_type: str
    active_on_exchange: bool = Field(
        description="The exchange's own flag when the market was last read. Not a tracking flag."
    )
    retrieved_at: datetime


class CandleCoverageView(ClosedModel):
    """Stored candle aggregates only; no coverage or gap judgement."""

    count: int
    oldest_open_time: datetime | None
    newest_open_time: datetime | None


class CollectionOutcomeView(ClosedModel):
    outcome: Outcome = Field(description=OUTCOME_DESCRIPTION)
    started_at: datetime
    finished_at: datetime | None
    candles_fetched: int
    candles_stored: int
    duplicates_skipped: int
    pages_fetched: int
    error_code: str | None = Field(description="A stable error code; never exception text.")


class LatestIssueView(ClosedModel):
    kind: str
    severity: Literal["rejected", "warning"]
    detected_at: datetime
    open_time: datetime | None


LATEST_RECORDED_ISSUE_DESCRIPTION = (
    "The series' most recently RECORDED issue: the highest insertion id. It is not "
    "necessarily the issue with the latest detected_at. Issues have no open/resolved state."
)


class MarketSeriesView(ClosedModel):
    series: SeriesRefView
    configured: bool = Field(
        description="Whether this exact series is in the API process's configured set."
    )
    market: StoredMarketView | None = Field(
        description="Stored market metadata for (exchange, symbol); null when none is stored."
    )
    candles: CandleCoverageView
    latest_collection: CollectionOutcomeView | None = Field(
        description="The series' highest-id collection run; null when it was never collected."
    )
    latest_recorded_issue: LatestIssueView | None = Field(
        description=LATEST_RECORDED_ISSUE_DESCRIPTION
    )


class CollectionRunView(ClosedModel):
    series: SeriesRefView
    outcome: Outcome = Field(description=OUTCOME_DESCRIPTION)
    started_at: datetime
    finished_at: datetime | None
    requested_since: datetime | None
    candles_fetched: int
    candles_stored: int
    duplicates_skipped: int
    pages_fetched: int
    error_code: str | None = Field(description="A stable error code; never exception text.")
    source: str = Field(description="The data source the collector used (the literal `ccxt`).")


class QualityIssueView(ClosedModel):
    """A recorded issue. No detail text, no context, no open/resolved state."""

    series: SeriesRefView
    kind: str
    severity: Literal["rejected", "warning"]
    detected_at: datetime
    open_time: datetime | None
    collection_started_at: datetime | None = Field(
        description="When the run that recorded the issue started; null when none is linked."
    )


def configured_from(settings: Settings) -> frozenset[tuple[str, str, str]]:
    """The one configured set for this request: exact settings strings."""
    return market_reads.configured_series(
        settings.exchange_id, settings.market_symbols, settings.market_timeframes
    )


SeriesFilter = Annotated[str | None, Query(description="Exact match.")]


@router.get(
    "/market-summary",
    response_model=MarketSummaryView,
    responses=REFUSAL_RESPONSES,
    summary="Market data counts for the dashboard",
)
def market_summary(
    session: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(settings_from_request)],
) -> MarketSummaryView:
    summary = market_reads.read_market_summary(session, configured=configured_from(settings))
    return MarketSummaryView.model_validate(summary)


@router.get(
    "/market-series",
    response_model=Page[MarketSeriesView],
    responses=REFUSAL_RESPONSES,
    summary="Market series, ordered by exchange, symbol, timeframe",
)
def list_market_series(
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(settings_from_request)],
    exchange: SeriesFilter = None,
    symbol: SeriesFilter = None,
    timeframe: SeriesFilter = None,
    configured: Annotated[
        str | None,
        Query(
            description="Only configured (true) or only unconfigured (false) series.",
            json_schema_extra={"enum": ["true", "false"]},
        ),
    ] = None,
    limit: LimitQuery = None,
    cursor: CursorQuery = None,
) -> Page[MarketSeriesView] | JSONResponse:
    del limit  # documented by LimitQuery; parsed from the raw query by page_limit
    try:
        size = page_limit(request, default=reads.LIST_DEFAULT_LIMIT, maximum=reads.LIST_MAX_LIMIT)
        page = market_reads.read_market_series(
            session,
            configured=configured_from(settings),
            exchange=exchange,
            symbol=symbol,
            timeframe=timeframe,
            configured_filter=configured,
            limit=size,
            cursor=cursor,
        )
    except reads.OperationsReadError as error:
        return refuse(error)
    return Page[MarketSeriesView].model_validate(page)


@router.get(
    "/collection-runs",
    response_model=Page[CollectionRunView],
    responses=REFUSAL_RESPONSES,
    summary="Collection runs, newest first",
)
def list_collection_runs(
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    exchange: SeriesFilter = None,
    symbol: SeriesFilter = None,
    timeframe: SeriesFilter = None,
    outcome: Annotated[
        list[str] | None,
        Query(
            description="Only runs with these outcomes. Repeatable.",
            json_schema_extra={"items": {"type": "string", "enum": list(market_reads.OUTCOMES)}},
        ),
    ] = None,
    limit: LimitQuery = None,
    cursor: CursorQuery = None,
) -> Page[CollectionRunView] | JSONResponse:
    del limit  # documented by LimitQuery; parsed from the raw query by page_limit
    try:
        size = page_limit(request, default=reads.LIST_DEFAULT_LIMIT, maximum=reads.LIST_MAX_LIMIT)
        page = market_reads.read_collection_runs(
            session, exchange=exchange, symbol=symbol, timeframe=timeframe,
            outcomes=outcome, limit=size, cursor=cursor,
        )
    except reads.OperationsReadError as error:
        return refuse(error)
    return Page[CollectionRunView].model_validate(page)


@router.get(
    "/quality-issues",
    response_model=Page[QualityIssueView],
    responses=REFUSAL_RESPONSES,
    summary="Recorded data-quality issues, newest first",
)
def list_quality_issues(
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    exchange: SeriesFilter = None,
    symbol: SeriesFilter = None,
    timeframe: SeriesFilter = None,
    kind: Annotated[
        list[str] | None,
        Query(
            description="Only these issue kinds. Repeatable.",
            json_schema_extra={"items": {"type": "string", "enum": list(market_reads.ISSUE_KINDS)}},
        ),
    ] = None,
    severity: Annotated[
        list[str] | None,
        Query(
            description="Only these severities. Repeatable.",
            json_schema_extra={
                "items": {"type": "string", "enum": list(market_reads.ISSUE_SEVERITIES)}
            },
        ),
    ] = None,
    limit: LimitQuery = None,
    cursor: CursorQuery = None,
) -> Page[QualityIssueView] | JSONResponse:
    del limit  # documented by LimitQuery; parsed from the raw query by page_limit
    try:
        size = page_limit(request, default=reads.LIST_DEFAULT_LIMIT, maximum=reads.LIST_MAX_LIMIT)
        page = market_reads.read_quality_issues(
            session, exchange=exchange, symbol=symbol, timeframe=timeframe,
            kinds=kind, severities=severity, limit=size, cursor=cursor,
        )
    except reads.OperationsReadError as error:
        return refuse(error)
    return Page[QualityIssueView].model_validate(page)


# --- Phase 7 step 5B1a: manual research run requests (read only) -----------

RunRequestStatusName = Literal["queued", "running", "succeeded", "skipped", "failed"]


class ResearchRequestView(ClosedModel):
    """One manual research run request and its derived status.

    The request row is append-only and holds no status; ``status`` is read off
    the job it became. Nothing that identifies the request internally - serial
    id, idempotency key, body fingerprint, job key - is served.
    """

    run_request_id: str
    requested_at: datetime
    specification_id: str
    specification_version: int
    split_role: Literal["development", "validation"]
    status: RunRequestStatusName = Field(description=(
        "Derived: `queued` until the scheduler claims it, then the latest attempt's "
        "status (`running`, `succeeded`, `skipped` or `failed`)."
    ))
    job_attempt_id: str | None = Field(
        description="The public id of the latest attempt; null while queued."
    )


@router.get(
    "/research-requests",
    response_model=Page[ResearchRequestView],
    responses=REFUSAL_RESPONSES,
    summary="Manual research run requests, newest first",
)
def list_research_requests(
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    limit: LimitQuery = None,
    cursor: CursorQuery = None,
) -> Page[ResearchRequestView] | JSONResponse:
    """Newest first by ``requested_at``, then insertion order. Read only."""
    del limit  # documented above; parsed from the raw query by page_limit
    try:
        size = page_limit(request, default=reads.LIST_DEFAULT_LIMIT, maximum=reads.LIST_MAX_LIMIT)
        page = manual_reads.read_run_requests(session, limit=size, cursor=cursor)
    except reads.OperationsReadError as error:
        return refuse(error)
    return Page[ResearchRequestView].model_validate(page)
