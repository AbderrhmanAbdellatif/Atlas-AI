"""Orchestration: load, simulate, benchmark, measure, persist.

The only module in Phase 3 that holds a ``Session``. Everything below it is
pure, which is what lets the reproducibility tests compare two runs without
a database in the way.

The shape mirrors Phase 2's collection service, including the property that
mattered most there: **a run always reaches a terminal record.** A dataset
that fails the quality policy is stored as INVALID with its reason, and an
unexpected exception is stored as FAILED with a stable error code, because a
research system that silently drops the runs it could not complete will
overstate how much it has actually tested.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.backtest import repository
from app.backtest.config import BacktestConfig, config_hash
from app.backtest.dataset import (
    DataQualityPolicy,
    Dataset,
    InvalidDatasetError,
    load_dataset,
    require_simulation_window,
)
from app.backtest.engine import ATLAS_NATIVE_ENGINE, BacktestResult, run_backtest
from app.backtest.splits import SplitBounds, materialise, walk_forward_windows
from app.config import Settings, get_settings
from app.database.models import ExperimentStatus
from app.errors import ErrorCode
from app.evaluation.metrics import Metrics, compute_metrics
from app.observability import get_logger
from app.strategies.base import Strategy, describe

logger = get_logger(__name__)

#: The benchmark's name, as a constant rather than an import: comparing
#: against it must not drag a strategy module into this one's import graph.
#: ``test_the_benchmark_name_constant_matches_the_strategy`` pins the two
#: together, so the constant cannot drift.
_BENCHMARK_STRATEGY_NAME = "buy_and_hold"


@dataclass(frozen=True, slots=True)
class ExperimentOutcome:
    """What one backtest produced, from the caller's point of view."""

    experiment_id: str
    status: ExperimentStatus
    strategy: str
    symbol: str
    timeframe: str
    metrics: Metrics | None = None
    result: BacktestResult | None = None
    dataset_fingerprint: str | None = None
    config_hash: str | None = None
    invalid_reason: str | None = None
    invalid_detail: str | None = None
    stored_id: int | None = None

    @property
    def completed(self) -> bool:
        return self.status is ExperimentStatus.COMPLETED


def config_from_settings(settings: Settings | None = None) -> BacktestConfig:
    """The configured defaults, so a run's assumptions come from the environment."""
    settings = settings or get_settings()
    # The settings fields are already Decimals; round-tripping them through
    # str() would spell them in the caller's ``capitals`` style for no
    # reason. Decimal(Decimal) is exact and context-free.
    return BacktestConfig(
        initial_capital=Decimal(settings.backtest_initial_capital),
        fee_bps=Decimal(settings.backtest_fee_bps),
        slippage_bps=Decimal(settings.backtest_slippage_bps),
        min_order_quote=Decimal(settings.backtest_min_order_quote),
        position_fraction=Decimal(settings.backtest_position_fraction),
        quantity_precision=settings.backtest_quantity_precision,
    )


def policy_from_settings(settings: Settings | None = None) -> DataQualityPolicy:
    settings = settings or get_settings()
    return DataQualityPolicy(
        max_missing_fraction=Decimal(settings.backtest_max_missing_fraction),
        freshness_tolerance_intervals=settings.freshness_tolerance_intervals,
    )


def benchmark_return(dataset: Dataset, config: BacktestConfig) -> Decimal | None:
    """Buy-and-hold on the same bars, through the same engine.

    Run rather than derived from first and last close: the benchmark has to
    pay the same fee and the same slippage as the strategy it is compared
    against, otherwise the comparison rewards trading less rather than
    trading better.
    """
    # Imported here rather than at module scope: app.backtest's package
    # __init__ pulls in this module, so a top-level import of a strategy
    # would make ``import app.strategies`` depend on app.backtest already
    # being loaded. The dependency is real but it is only needed when a
    # benchmark actually runs.
    from app.strategies.baselines import BuyAndHold

    reference = run_backtest(dataset, BuyAndHold(), config)
    if reference.initial_capital == 0:  # pragma: no cover - config forbids it
        return None
    return compute_metrics(reference, timeframe=dataset.timeframe).total_return


def run_experiment(
    session: Session,
    strategy: Strategy,
    *,
    exchange: str,
    symbol: str,
    timeframe: str,
    config: BacktestConfig | None = None,
    policy: DataQualityPolicy | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    now: datetime | None = None,
    dataset: Dataset | None = None,
    settings: Settings | None = None,
    engine_id: str = ATLAS_NATIVE_ENGINE,
    persist: bool = True,
    with_benchmark: bool = True,
) -> ExperimentOutcome:
    """Run one backtest end to end and record it.

    ``dataset`` may be supplied directly - that is how a walk-forward window
    is evaluated. Loading and the stored-data quality checks are then skipped
    (the parent series already went through them), but the **window** checks
    are not: every dataset that reaches the engine must independently satisfy
    the strategy's warm-up plus the minimum usable bars.
    """
    settings = settings or get_settings()
    config = config or config_from_settings(settings)
    policy = policy or policy_from_settings(settings)
    identity = describe(strategy)
    experiment_id = str(uuid.uuid4())
    now = now or datetime.now(tz=UTC)

    def store(
        status: ExperimentStatus,
        *,
        data: Dataset | None = None,
        result: BacktestResult | None = None,
        metrics: Metrics | None = None,
        reason: str | None = None,
        detail: str | None = None,
    ) -> ExperimentOutcome:
        stored_id: int | None = None
        if persist:
            stored = repository.persist_experiment(
                session,
                experiment_id=experiment_id,
                exchange=exchange,
                symbol=symbol,
                timeframe=timeframe,
                config=config,
                strategy_identity=identity,
                engine_id=engine_id,
                status=status,
                requested_start=start,
                requested_end=end,
                dataset=data,
                result=result,
                metrics=metrics.as_dict() if metrics is not None else None,
                invalid_reason=reason,
                invalid_detail=detail,
            )
            stored_id = stored.id
        return ExperimentOutcome(
            experiment_id=experiment_id,
            status=status,
            strategy=identity["name"],  # type: ignore[arg-type]
            symbol=symbol,
            timeframe=timeframe,
            metrics=metrics,
            result=result,
            dataset_fingerprint=data.identity.fingerprint if data else None,
            config_hash=config_hash(config, identity),
            invalid_reason=reason,
            invalid_detail=detail,
            stored_id=stored_id,
        )

    warmup = int(getattr(strategy, "warmup_bars", 0) or 0)
    if dataset is None:
        try:
            dataset = load_dataset(
                session,
                exchange,
                symbol,
                timeframe,
                start=start,
                end=end,
                policy=policy,
                warmup_bars=warmup,
                now=now,
            )
        except InvalidDatasetError as exc:
            # Not a crash and not a pass: the data was not good enough, and
            # that verdict is itself a result worth keeping.
            logger.warning(
                "experiment_invalid_dataset",
                component="backtest",
                event_type="experiment_invalid",
                experiment_id=experiment_id,
                symbol=symbol,
                timeframe=timeframe,
                reason=exc.reason,
            )
            return store(
                ExperimentStatus.INVALID, reason=exc.reason, detail=exc.detail
            )

    try:
        # Re-checked here, not only inside load_dataset, because a caller may
        # hand us a dataset directly - which is exactly how a walk-forward
        # window arrives. The parent series having passed is not evidence
        # about this window (P3-02).
        require_simulation_window(len(dataset), warmup_bars=warmup, policy=policy)
    except InvalidDatasetError as exc:
        logger.warning(
            "experiment_invalid_dataset",
            component="backtest",
            event_type="experiment_invalid",
            experiment_id=experiment_id,
            symbol=symbol,
            timeframe=timeframe,
            reason=exc.reason,
        )
        return store(
            ExperimentStatus.INVALID, data=dataset, reason=exc.reason, detail=exc.detail
        )

    try:
        result = run_backtest(dataset, strategy, config, engine_id=engine_id)
        reference = (
            benchmark_return(dataset, config)
            if with_benchmark and identity["name"] != _BENCHMARK_STRATEGY_NAME
            else None
        )
        metrics = compute_metrics(
            result, timeframe=timeframe, benchmark_return=reference
        )
    except Exception as exc:  # noqa: BLE001 - recorded, then re-raised context-free
        logger.error(
            "experiment_failed",
            component="backtest",
            event_type="experiment_failed",
            experiment_id=experiment_id,
            symbol=symbol,
            timeframe=timeframe,
            error_code=ErrorCode.INTERNAL_ERROR,
            error_type=type(exc).__name__,
        )
        return store(
            ExperimentStatus.FAILED,
            data=dataset,
            reason=ErrorCode.INTERNAL_ERROR,
            detail=f"{type(exc).__name__} while simulating",
        )

    logger.info(
        "experiment_completed",
        component="backtest",
        event_type="experiment_completed",
        experiment_id=experiment_id,
        symbol=symbol,
        timeframe=timeframe,
        strategy=identity["name"],
        bars=metrics.bars,
        trades=metrics.trades,
    )
    return store(
        ExperimentStatus.COMPLETED, data=dataset, result=result, metrics=metrics
    )


@dataclass(frozen=True, slots=True)
class WalkForwardOutcome:
    """One rolling window's three experiments."""

    index: int
    bounds: tuple[SplitBounds, SplitBounds, SplitBounds]
    outcomes: tuple[ExperimentOutcome, ...]


def run_walk_forward(
    session: Session,
    strategy: Strategy,
    dataset: Dataset,
    *,
    train: int,
    validation: int,
    test: int,
    step: int | None = None,
    config: BacktestConfig | None = None,
    settings: Settings | None = None,
    persist: bool = True,
    roles: tuple[str, ...] = ("train", "validation", "test"),
) -> list[WalkForwardOutcome]:
    """Evaluate ``strategy`` on rolling windows of one already-loaded dataset.

    Phase 3 does not optimise anything, so every window is simply evaluated
    and recorded with its role and index. What this buys is that a later
    phase can select on the validation windows and report on the test
    windows without reshaping the schema or re-deriving the splits.
    """
    config = config or config_from_settings(settings)
    windows: list[WalkForwardOutcome] = []
    for window in walk_forward_windows(
        dataset, train=train, validation=validation, test=test, step=step
    ):
        outcomes: list[ExperimentOutcome] = []
        for bounds in window:
            if bounds.role.value not in roles:
                continue
            slice_dataset = materialise(dataset, bounds)
            outcomes.append(
                run_experiment(
                    session,
                    strategy,
                    exchange=dataset.exchange,
                    symbol=dataset.symbol,
                    timeframe=dataset.timeframe,
                    config=config,
                    dataset=slice_dataset,
                    settings=settings,
                    persist=persist,
                )
            )
        windows.append(
            WalkForwardOutcome(
                index=window[0].index, bounds=window, outcomes=tuple(outcomes)
            )
        )
    return windows
