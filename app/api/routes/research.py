"""Read-only endpoints over the research record (Phase 5).

Every route here reads. There is no POST, no PUT, no PATCH and no DELETE,
and that is the design rather than an omission: the append-only guards would
refuse a mutation anyway, and a surface that cannot express one is stronger
than a surface that is refused.

Two disclosure rules, both load-bearing:

* **No hostile document is ever served.** A rejected specification's
  ``document`` column holds the payload as received - that is the audit copy,
  and P4-01 was about exactly what happens when such a value escapes into a
  message. These routes serve structured validator issue *codes* and paths,
  never the stored document, and never free-text model output.
* **No secret can reach a payload.** Nothing here touches ``Settings``
  beyond the injected session; the redaction pipeline and ``safe_dump()``
  still apply to everything logged.

Loopback remains the default binding, and these routes are unauthenticated
like ``/info`` - a limitation carried over and stated in docs/phase-5.md §13
rather than papered over.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import get_db
from app.api.routes.operations import (
    REFUSAL_RESPONSES,
    ClosedModel,
    LimitQuery,
    Page,
    page_limit,
    refuse,
)
from app.database import manual_research_read, operations_read
from app.database.models import AnalysisReport, ReportKind, SelectionDecision
from app.evaluation.aggregate import AggregationError, aggregate_runs
from app.evaluation.report import verify_report
from app.evaluation.selection import consultation_budget
from app.evaluation.suitability import judge_suitability
from app.tracking import repository as tracking
from app.tracking.provenance import resolve_provenance

router = APIRouter(prefix="/research", tags=["research"])

#: A page of rows, never the whole table: an unbounded read is a denial of
#: service with extra steps.
DEFAULT_LIMIT = 100
MAX_LIMIT = 500


class ExperimentView(BaseModel):
    """One experiment, as a reader may see it."""

    experiment_id: str
    strategy_name: str
    strategy_version: str
    engine: str
    code_version: str | None
    exchange: str
    symbol: str
    timeframe: str
    status: str
    split_role: str | None
    split_index: int | None
    period_start: datetime | None
    period_end: datetime | None
    config_hash: str
    dataset_fingerprint: str | None
    dataset_parent_fingerprint: str | None
    dataset_rows: int
    specification_hash: str | None
    metrics: dict[str, Any] | None


class EvaluationView(BaseModel):
    """One research evaluation, without any free-text payload."""

    evaluation_id: str
    hypothesis_id: str
    hypothesis_version: int
    specification_id: str
    specification_version: int
    specification_hash: str
    split_role: str
    verdict: str
    validation_status: str
    data_quality_verdict: str
    experiment_id: str | None
    config_hash: str | None
    dataset_fingerprint: str | None
    period_start: datetime | None
    period_end: datetime | None
    trades: int
    metrics: dict[str, Any] | None


class ReportView(BaseModel):
    """A stored report, plus whether it still hashes to its payload."""

    report_id: str
    report_kind: str
    schema_version: str
    as_of: datetime
    report_hash: str
    hash_verified: bool
    aggregator_version: str
    code_version: str | None
    generated_at: datetime
    simulated: bool
    payload: dict[str, Any]


class DecisionView(BaseModel):
    """One selection decision, with its audit metadata."""

    decision_id: str
    specification_hash: str
    specification_id: str
    specification_version: int
    hypothesis_id: str
    hypothesis_version: int
    decision: str
    decided_by: str
    approver_id: str | None
    approved_at: datetime | None
    reason_code: str
    reason_note: str | None
    report_id: str | None
    candidates_compared: int
    test_consultations: int
    ranking_criterion: str
    as_of: datetime
    decided_at: datetime
    selection_hash: str
    evidence: dict[str, Any]


class BudgetView(BaseModel):
    """The derived test-consultation ledger reading for one rule."""

    specification_hash: str
    used: int
    budget: int
    remaining: int
    evaluation_ids: list[str]


class AggregateRequestError(BaseModel):
    reason: str = Field(description="A stable Phase 5 refusal code.")
    detail: str


def _experiment_view(row: Any) -> ExperimentView:
    parameters = row.strategy_parameters or {}
    return ExperimentView(
        experiment_id=row.experiment_id,
        strategy_name=row.strategy_name,
        strategy_version=row.strategy_version,
        engine=row.engine,
        code_version=row.code_version,
        exchange=row.exchange,
        symbol=row.symbol,
        timeframe=row.timeframe,
        status=row.status,
        split_role=row.split_role,
        split_index=row.split_index,
        period_start=row.period_start,
        period_end=row.period_end,
        config_hash=row.config_hash,
        dataset_fingerprint=row.dataset_fingerprint,
        dataset_parent_fingerprint=row.dataset_parent_fingerprint,
        dataset_rows=row.dataset_rows,
        # The canonical specification document is deliberately *not* served:
        # its hash identifies the rule, and the document is available through
        # the research tables to a reader who needs it.
        specification_hash=parameters.get("specification_hash"),
        metrics=row.metrics,
    )


def _evaluation_view(row: Any) -> EvaluationView:
    return EvaluationView(
        evaluation_id=row.evaluation_id,
        hypothesis_id=row.hypothesis_id,
        hypothesis_version=row.hypothesis_version,
        specification_id=row.specification_id,
        specification_version=row.specification_version,
        specification_hash=row.specification_hash,
        split_role=row.split_role,
        verdict=row.verdict,
        validation_status=row.validation_status,
        data_quality_verdict=row.data_quality_verdict,
        experiment_id=row.experiment_id,
        config_hash=row.config_hash,
        dataset_fingerprint=row.dataset_fingerprint,
        period_start=row.period_start,
        period_end=row.period_end,
        trades=row.trades,
        metrics=row.metrics,
    )


@router.get("/experiments", response_model=list[ExperimentView], summary="Experiments")
def list_experiments(
    session: Annotated[Session, Depends(get_db)],
    exchange: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    split_role: str | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    config_hash: str | None = None,
    specification_hash: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> list[ExperimentView]:
    rows = tracking.experiments(
        session,
        tracking.ExperimentFilter(
            exchange=exchange,
            symbol=symbol,
            timeframe=timeframe,
            split_role=split_role,
            status=status_filter,
            config_hash=config_hash,
            specification_hash=specification_hash,
        ),
        limit=limit,
    )
    return [_experiment_view(row) for row in rows]


@router.get("/evaluations", response_model=list[EvaluationView], summary="Evaluations")
def list_evaluations(
    session: Annotated[Session, Depends(get_db)],
    hypothesis_id: str | None = None,
    specification_hash: str | None = None,
    split_role: str | None = None,
    verdict: str | None = None,
    validation_status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> list[EvaluationView]:
    rows = tracking.evaluations(
        session,
        tracking.EvaluationFilter(
            hypothesis_id=hypothesis_id,
            specification_hash=specification_hash,
            split_role=split_role,
            verdict=verdict,
            validation_status=validation_status,
        ),
        limit=limit,
    )
    return [_evaluation_view(row) for row in rows]


@router.get("/aggregates", summary="Aggregate one comparability group")
def get_aggregate(
    session: Annotated[Session, Depends(get_db)],
    specification_hash: str,
    split_role: Annotated[str, Query(pattern="^(development|validation|full)$")] = "validation",
    exchange: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
) -> dict[str, Any]:
    """Compute an aggregate. Nothing is persisted by a GET.

    The query starts from **every** matching evaluation and accounts for all
    of them. P5-08 was that this path filtered first and counted second: an
    evaluation with no experiment (INVALID_DATA is a verdict) was dropped
    before the aggregate saw it, so ``candidate_count`` under-reported the
    evidence, and a window Phase 2 records as unusable was aggregated as
    though it were fine. An exclusion nobody can see is indistinguishable
    from a number that was never there.

    ``split_role`` cannot be ``test``: an aggregate served over the held-out
    window through an unauthenticated read would be a way to spend the
    consultation budget without the budget noticing. The held-out figure is
    available through a report, which goes through
    ``authorise_test_consultation``.
    """
    # The role is selected on the *evaluation* row, because that is where the
    # research role is recorded; the experiment's own split_role is the
    # Phase 3 walk-forward role and is null for research-driven runs.
    evaluations = tracking.evaluations(
        session,
        tracking.EvaluationFilter(
            specification_hash=specification_hash, split_role=split_role
        ),
    )

    # Nothing is filtered away here. An evaluation with no experiment - or
    # one whose experiment is gone - is passed through as ``(None,
    # evaluation)`` so the aggregate records it as an accounted exclusion
    # rather than a silence.
    pairs: list[tuple[Any, Any]] = []
    unusable: set[str] = set()
    for evaluation in evaluations:
        experiment = (
            tracking.experiment_by_id(session, evaluation.experiment_id)
            if evaluation.experiment_id
            else None
        )
        if experiment is not None:
            if exchange is not None and experiment.exchange != exchange:
                continue
            if symbol is not None and experiment.symbol != symbol:
                continue
            if timeframe is not None and experiment.timeframe != timeframe:
                continue
            # Phase 2's verdict on the window this run used. UNUSABLE
            # evidence must not enter the numbers, and must be visible as an
            # exclusion when it does not.
            if experiment.period_start is not None and experiment.period_end is not None:
                judgement = judge_suitability(
                    session,
                    exchange=experiment.exchange,
                    symbol=experiment.symbol,
                    timeframe=experiment.timeframe,
                    window_start=experiment.period_start,
                    # The experiment's period is already half-open - [start,
                    # end) - and so is the window suitability judges, so the
                    # end is passed exactly. Adding one timeframe here asked
                    # for a bar the experiment never claimed, which made a
                    # correctly covered window UNUSABLE for want of the next
                    # candle, and let an issue at the next window's first
                    # instant exclude this one (P5F-05).
                    window_end=experiment.period_end,
                )
                if judgement.blocks_analysis:
                    unusable.add(experiment.experiment_id)
        pairs.append((experiment, evaluation))
    try:
        aggregate = aggregate_runs(pairs, unusable_experiment_ids=frozenset(unusable))
    except AggregationError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"reason": error.reason, "detail": str(error)},
        ) from error
    return aggregate.as_dict()


@router.get("/suitability", summary="Data suitability for one window")
def get_suitability(
    session: Annotated[Session, Depends(get_db)],
    exchange: str,
    symbol: str,
    timeframe: str,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> dict[str, Any]:
    judgement = judge_suitability(
        session,
        exchange=exchange,
        symbol=symbol,
        timeframe=timeframe,
        window_start=window_start,
        window_end=window_end,
    )
    return judgement.as_dict()


@router.get("/provenance", summary="Where a number came from")
def get_provenance(
    session: Annotated[Session, Depends(get_db)],
    experiment_id: str | None = None,
    evaluation_id: str | None = None,
    metric: str | None = None,
) -> dict[str, Any]:
    """The chain, complete or not. An incomplete chain is returned, not hidden."""
    if experiment_id is None and evaluation_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"reason": "subject_required", "detail": "name an experiment or an evaluation"},
        )
    chain = resolve_provenance(
        session,
        experiment_id=experiment_id,
        evaluation_id=evaluation_id,
        metric=metric,
    )
    return chain.as_dict()


@router.get("/budget/{specification_hash}", response_model=BudgetView, summary="Test budget")
def get_budget(
    session: Annotated[Session, Depends(get_db)], specification_hash: str
) -> BudgetView:
    reading = consultation_budget(session, specification_hash)
    return BudgetView(**reading.as_dict())


@router.get("/reports", response_model=list[ReportView], summary="Analysis reports")
def list_reports(
    session: Annotated[Session, Depends(get_db)],
    report_kind: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> list[ReportView]:
    statement = select(AnalysisReport)
    if report_kind is not None:
        statement = statement.where(AnalysisReport.report_kind == report_kind)
    rows = list(
        session.execute(
            statement.order_by(AnalysisReport.generated_at, AnalysisReport.id).limit(limit)
        ).scalars()
    )
    return [_report_view(row) for row in rows]


def _report_view(row: AnalysisReport) -> ReportView:
    return ReportView(
        report_id=row.report_id,
        report_kind=row.report_kind,
        schema_version=row.schema_version,
        as_of=row.as_of,
        report_hash=row.report_hash,
        hash_verified=verify_report(row),
        aggregator_version=row.aggregator_version,
        code_version=row.code_version,
        generated_at=row.generated_at,
        simulated=row.simulated,
        payload=dict(row.payload),
    )


class ReportScopeView(ClosedModel):
    """The allowlisted projection of a report's ``filters``. Exactly these fields."""

    specification_hash: str | None
    split_role: str | None
    exchange: str | None
    symbol: str | None
    timeframe: str | None


class MarketRefView(ClosedModel):
    exchange: str
    symbol: str
    timeframe: str


class DeliveryRollupView(ClosedModel):
    """Per-delivery states (see /operations/deliveries), counted for one report."""

    total: int
    confirmed: int
    unknown: int
    failed: int
    in_progress: int
    no_attempt: int


class ReportSummaryView(ClosedModel):
    """A stored report without its payload, evidence or verification.

    The full payload and hash verification stay with ``/research/reports/{id}``.
    """

    report_id: str
    report_kind: str
    schema_version: str
    as_of: datetime
    generated_at: datetime
    report_hash: str
    simulated: bool
    aggregator_version: str
    code_version: str | None
    market: MarketRefView | None = Field(
        description="The series in the stored comparability key; null when it names none."
    )
    scope: ReportScopeView
    produced_by_fire_count: int = Field(description=(
        "Distinct scheduled_for values of SUCCEEDED build_report attempts that "
        "recorded this report. 0 for a report made outside the scheduler."
    ))
    latest_produced_for: datetime | None = Field(
        description="The latest of those scheduled_for values; null when there are none."
    )
    deliveries: DeliveryRollupView


@router.get(
    "/report-summaries",
    response_model=Page[ReportSummaryView],
    responses=REFUSAL_RESPONSES,
    summary="Report summaries, newest first",
)
def list_report_summaries(
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    report_kind: Annotated[
        list[str] | None,
        Query(
            description="Only these report kinds. Repeatable.",
            json_schema_extra={"items": {"type": "string", "enum": list(ReportKind.values())}},
        ),
    ] = None,
    limit: LimitQuery = None,
    cursor: Annotated[
        str | None, Query(description="The `next_cursor` of the previous page, unchanged.")
    ] = None,
) -> Page[ReportSummaryView] | JSONResponse:
    """Newest first by ``generated_at``. Never selects the payload column."""
    del limit  # documented by LimitQuery; parsed from the raw query by page_limit
    try:
        size = page_limit(
            request,
            default=operations_read.LIST_DEFAULT_LIMIT,
            maximum=operations_read.LIST_MAX_LIMIT,
        )
        page = operations_read.read_report_summaries(
            session, report_kinds=report_kind, limit=size, cursor=cursor
        )
    except operations_read.OperationsReadError as error:
        return refuse(error)
    return Page[ReportSummaryView].model_validate(page)


class SpecificationView(ClosedModel):
    """An accepted specification, as much as choosing one needs (Phase 7 step 5B1a).

    Not served: the document, the name (a model may have written it), the
    declared version, validation issues, provenance, the hash, the hypothesis
    and every serial id.
    """

    specification_id: str
    specification_version: int
    timeframe: str
    symbols: list[str]
    created_at: datetime


@router.get(
    "/specifications",
    response_model=Page[SpecificationView],
    responses=REFUSAL_RESPONSES,
    summary="Accepted specifications, newest first",
)
def list_specifications(
    request: Request,
    session: Annotated[Session, Depends(get_db)],
    limit: LimitQuery = None,
    cursor: Annotated[
        str | None, Query(description="The `next_cursor` of the previous page, unchanged.")
    ] = None,
) -> Page[SpecificationView] | JSONResponse:
    """Accepted only, newest first by ``created_at`` then insertion order."""
    del limit  # documented by LimitQuery; parsed from the raw query by page_limit
    try:
        size = page_limit(
            request,
            default=operations_read.LIST_DEFAULT_LIMIT,
            maximum=operations_read.LIST_MAX_LIMIT,
        )
        page = manual_research_read.read_specifications(session, limit=size, cursor=cursor)
    except operations_read.OperationsReadError as error:
        return refuse(error)
    return Page[SpecificationView].model_validate(page)


@router.get("/reports/{report_id}", response_model=ReportView, summary="One report")
def get_report(
    session: Annotated[Session, Depends(get_db)], report_id: str
) -> ReportView:
    row = session.execute(
        select(AnalysisReport).where(AnalysisReport.report_id == report_id)
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"reason": "report_absent", "detail": "no such report"},
        )
    return _report_view(row)


@router.get("/selections", response_model=list[DecisionView], summary="Selection decisions")
def list_selections(
    session: Annotated[Session, Depends(get_db)],
    specification_hash: str | None = None,
    decision: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> list[DecisionView]:
    statement = select(SelectionDecision)
    if specification_hash is not None:
        statement = statement.where(
            SelectionDecision.specification_hash == specification_hash
        )
    if decision is not None:
        statement = statement.where(SelectionDecision.decision == decision)
    rows = list(
        session.execute(
            statement.order_by(SelectionDecision.decided_at, SelectionDecision.id).limit(limit)
        ).scalars()
    )
    return [
        DecisionView(
            decision_id=row.decision_id,
            specification_hash=row.specification_hash,
            specification_id=row.specification_id,
            specification_version=row.specification_version,
            hypothesis_id=row.hypothesis_id,
            hypothesis_version=row.hypothesis_version,
            decision=row.decision,
            decided_by=row.decided_by,
            approver_id=row.approver_id,
            approved_at=row.approved_at,
            reason_code=row.reason_code,
            reason_note=row.reason_note,
            report_id=row.report_id,
            candidates_compared=row.candidates_compared,
            test_consultations=row.test_consultations,
            ranking_criterion=row.ranking_criterion,
            as_of=row.as_of,
            decided_at=row.decided_at,
            selection_hash=row.selection_hash,
            evidence=dict(row.evidence),
        )
        for row in rows
    ]


def utcnow_hint() -> datetime:  # pragma: no cover - documentation helper
    """There is deliberately no "report as of now" endpoint.

    ``as_of`` is part of a report's identity, so it is always supplied by the
    caller. A route that defaulted it to the clock would make two otherwise
    identical requests produce two different hashes.
    """
    return datetime.now(tz=UTC)
