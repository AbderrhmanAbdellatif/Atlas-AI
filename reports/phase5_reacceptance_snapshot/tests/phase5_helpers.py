"""Shared fixtures for the Phase 5 tests: research history to aggregate over.

Phase 5 reads what Phases 2-4 wrote, so its tests need real rows rather than
stubs: an experiment whose metrics were computed by ``compute_metrics``, an
evaluation that cites it, a collection run the candles point at. Building
them through the accepted service layers - rather than by hand - is what
makes a Phase 5 test a test of Phase 5 and not of a fixture.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.backtest.config import BacktestConfig
from app.database.models import (
    CollectionRun,
    CollectionStatus,
    DataQualityIssue,
    DataQualityKind,
    DataQualitySeverity,
    Experiment,
    ExperimentStatus,
    HypothesisEvaluation,
)
from app.research import repository
from app.research.hypothesis import HypothesisStatus, ResearchPeriod
from app.research.service import evaluate_specification, submit_specification
from tests.phase3_helpers import EXCHANGE, NOW, START, SYMBOL, TIMEFRAME, seed_candles
from tests.phase4_helpers import hypothesis_draft, threshold_payload

CONFIG = BacktestConfig(
    initial_capital=Decimal(1000),
    fee_bps=Decimal(10),
    slippage_bps=Decimal(5),
    min_order_quote=Decimal(1),
)

#: Six-hour roles, so every role can produce a real evaluation with the
#: threshold rule's warm-up plus the data-quality policy minimum.
PERIODS = (
    ResearchPeriod(role="development", start=START, end=START + timedelta(hours=6)),
    ResearchPeriod(
        role="validation", start=START + timedelta(hours=6), end=START + timedelta(hours=12)
    ),
    ResearchPeriod(role="test", start=START + timedelta(hours=12), end=START + timedelta(hours=18)),
)

#: An ``as_of`` comfortably after every window, so a report is not refused
#: for claiming knowledge before its evidence existed.
AS_OF = START + timedelta(days=365)


def research_history(
    session: Session, *, roles: tuple[str, ...] = ("development", "validation")
) -> dict[str, Any]:
    """Seed candles, a validated hypothesis, an accepted rule, and evaluations.

    Returns the handles and the rows, so a test can assert against either.
    """
    seed_candles(session)
    draft = hypothesis_draft(periods=PERIODS)
    stored = repository.record_hypothesis(session, draft)
    proposal = submit_specification(session, threshold_payload(), stored)
    validated = repository.transition_hypothesis(
        session, stored.hypothesis_id, to=HypothesisStatus.VALIDATED, reason="reviewed"
    )
    session.commit()

    results = []
    for role in roles:
        results.append(
            evaluate_specification(
                session,
                draft=draft,
                stored_hypothesis=validated,
                stored_specification=proposal.stored,
                split_role=role,
                exchange=EXCHANGE,
                config=CONFIG,
                now=NOW,
            )
        )
    session.commit()
    return {
        "draft": draft,
        "hypothesis": validated,
        "proposal": proposal,
        "specification_hash": proposal.stored.specification_hash,
        "results": results,
    }


def pairs_for(
    session: Session, specification_hash: str, role: str
) -> list[tuple[Experiment, HypothesisEvaluation | None]]:
    """The (experiment, evaluation) pairs for one research role.

    The role is read from the *evaluation* row: ``experiments.split_role`` is
    the Phase 3 walk-forward role and is null for a research-driven run.
    """
    from app.tracking import repository as tracking

    evaluations = tracking.evaluations(
        session,
        tracking.EvaluationFilter(specification_hash=specification_hash, split_role=role),
    )
    pairs: list[tuple[Experiment, HypothesisEvaluation | None]] = []
    for evaluation in evaluations:
        if not evaluation.experiment_id:
            continue
        experiment = tracking.experiment_by_id(session, evaluation.experiment_id)
        if experiment is not None:
            pairs.append((experiment, evaluation))
    return pairs


def add_collection_run(
    session: Session,
    *,
    status: CollectionStatus = CollectionStatus.SUCCEEDED,
    exchange: str = EXCHANGE,
    symbol: str = SYMBOL,
    timeframe: str = TIMEFRAME,
) -> CollectionRun:
    """A Phase 2 run row, so suitability has collection evidence to read."""
    run = CollectionRun(
        exchange=exchange,
        symbol=symbol,
        timeframe=timeframe,
        status=status,
        requested_since=START,
        candles_fetched=20,
        candles_stored=20,
        started_at=START,
        finished_at=START + timedelta(minutes=1),
    )
    session.add(run)
    session.flush()
    return run


def add_issue(
    session: Session,
    *,
    severity: DataQualitySeverity,
    kind: DataQualityKind = DataQualityKind.MISSING_INTERVAL,
    open_time: datetime | None = None,
    exchange: str = EXCHANGE,
    symbol: str = SYMBOL,
    timeframe: str = TIMEFRAME,
    run: CollectionRun | None = None,
) -> DataQualityIssue:
    """A recorded defect. Never a repair - Phase 2's rule, and Phase 5 reads it."""
    issue = DataQualityIssue(
        exchange=exchange,
        symbol=symbol,
        timeframe=timeframe,
        kind=kind,
        severity=severity,
        open_time=open_time,
        detail="seeded by the Phase 5 tests",
        collection_run_id=None if run is None else run.id,
    )
    session.add(issue)
    session.flush()
    return issue


def transient_experiment(source: Experiment, **overrides: Any) -> Experiment:
    """A copy of an experiment, never added to a session.

    Used to exercise the comparability gate without writing a row: the
    refusal has to come from the aggregator, not from the fixture.
    """
    fields: dict[str, Any] = {
        "experiment_id": str(uuid.uuid4()),
        "strategy_name": source.strategy_name,
        "strategy_version": source.strategy_version,
        "strategy_parameters": source.strategy_parameters,
        "engine": source.engine,
        "code_version": source.code_version,
        "exchange": source.exchange,
        "symbol": source.symbol,
        "timeframe": source.timeframe,
        "initial_capital": source.initial_capital,
        "fee_bps": source.fee_bps,
        "slippage_bps": source.slippage_bps,
        "config": dict(source.config),
        "config_hash": source.config_hash,
        "status": source.status,
        "metrics": source.metrics,
        "period_start": source.period_start,
        "period_end": source.period_end,
        "dataset_fingerprint": source.dataset_fingerprint,
        "dataset_parent_fingerprint": source.dataset_parent_fingerprint,
        "dataset_rows": source.dataset_rows,
        "split_role": source.split_role,
        "split_index": source.split_index,
    }
    fields.update(overrides)
    return Experiment(**fields)


def incomplete_experiment(source: Experiment, **overrides: Any) -> Experiment:
    """A transient experiment that did not complete."""
    return transient_experiment(source, status=ExperimentStatus.INVALID.value, **overrides)
