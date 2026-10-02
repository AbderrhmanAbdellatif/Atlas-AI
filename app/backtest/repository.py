"""Persistence for experiments. Insert-only, by construction.

There is no ``update_experiment`` in this module and there will not be one:
the ORM guard in :mod:`app.database.models` raises on any UPDATE or DELETE of
these rows, and PostgreSQL raises again from a trigger. So the only function
that writes is :func:`persist_experiment`, and it writes a complete row.

Re-running the same configuration is expected and produces a **new** row
with the same ``config_hash`` and ``dataset_fingerprint``. That is what makes
"reproducible" checkable: two runs can be compared instead of one silently
replacing the other.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backtest.config import BacktestConfig, config_hash
from app.backtest.dataset import Dataset
from app.backtest.engine import BacktestResult
from app.database.models import (
    Experiment,
    ExperimentStatus,
    SimulatedOrder,
    SimulatedTrade,
)
from app.observability import get_logger

logger = get_logger(__name__)


@lru_cache(maxsize=1)
def code_version() -> str | None:
    """What the code was, or ``None`` - never a guess.

    ``ATLAS_CODE_VERSION`` wins, because that is what a container build can
    stamp in. Failing that, the git SHA of the working tree, if this is a
    checkout and git is available. Failing that, nothing: a made-up version
    on an experiment is worse than an admitted gap, since it would make two
    different builds look identical.
    """
    from_env = os.getenv("ATLAS_CODE_VERSION")
    if from_env:
        return from_env[:64]
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - environment dependent
        return None
    if completed.returncode != 0:
        return None
    revision = completed.stdout.strip()
    return revision[:64] or None


@dataclass(frozen=True, slots=True)
class StoredExperiment:
    """What the caller gets back: the row's ids and what went with it."""

    id: int
    experiment_id: str
    status: ExperimentStatus
    orders: int
    trades: int


def _warning_payload(
    dataset: Dataset | None, result: BacktestResult | None
) -> dict[str, object] | None:
    """Data-quality warnings that applied to this run, or nothing.

    Taken from the result when there is one (it carries the dataset's
    warnings through), and from the dataset otherwise, so an INVALID
    experiment still records what was wrong with its input.
    """
    if result is not None and result.warnings:
        return {"warnings": list(result.warnings)}
    if dataset is not None and dataset.warnings:
        return {"warnings": [f"{w.kind}: {w.detail}" for w in dataset.warnings]}
    return None


def persist_experiment(
    session: Session,
    *,
    experiment_id: str,
    exchange: str,
    symbol: str,
    timeframe: str,
    config: BacktestConfig,
    strategy_identity: dict[str, object],
    engine_id: str,
    status: ExperimentStatus,
    requested_start: datetime | None = None,
    requested_end: datetime | None = None,
    dataset: Dataset | None = None,
    result: BacktestResult | None = None,
    metrics: dict[str, object] | None = None,
    invalid_reason: str | None = None,
    invalid_detail: str | None = None,
    executed_at: datetime | None = None,
) -> StoredExperiment:
    """Write one experiment, with its orders and trades, in one transaction.

    An INVALID or FAILED experiment is stored too, with its reason and
    without a result. Dropping it would mean the only record of "this
    hypothesis could not be evaluated on this data" lived in a log line.
    """
    identity = dataset.identity if dataset is not None else None
    experiment = Experiment(
        experiment_id=experiment_id,
        strategy_name=str(strategy_identity["name"]),
        strategy_version=str(strategy_identity["version"]),
        strategy_parameters=dict(strategy_identity.get("parameters") or {}),  # type: ignore[arg-type]
        engine=engine_id,
        code_version=code_version(),
        exchange=exchange,
        symbol=symbol,
        timeframe=timeframe,
        requested_start=requested_start,
        requested_end=requested_end,
        period_start=identity.first_open_time if identity else None,
        period_end=dataset.period_end if dataset else None,
        dataset_fingerprint=identity.fingerprint if identity else None,
        dataset_rows=identity.rows if identity else 0,
        dataset_parent_fingerprint=dataset.parent_fingerprint if dataset else None,
        split_role=dataset.split_role if dataset else None,
        split_index=dataset.split_index if dataset else None,
        initial_capital=config.initial_capital,
        fee_bps=config.fee_bps,
        slippage_bps=config.slippage_bps,
        config=config.canonical(),
        config_hash=config_hash(config, strategy_identity),
        status=status,
        invalid_reason=invalid_reason,
        invalid_detail=invalid_detail,
        data_quality_warnings=_warning_payload(dataset, result),
        trades_count=len(result.trades) if result else 0,
        orders_count=len(result.orders) if result else 0,
        metrics=metrics,
        simulated=True,
        # Passed only when the caller fixed it: leaving the keyword out lets
        # the column default (utcnow) apply, while passing None explicitly
        # would try to write NULL into a NOT NULL column.
        **({"executed_at": executed_at} if executed_at is not None else {}),
    )
    session.add(experiment)
    session.flush()  # assign the id the child rows reference

    if result is not None:
        for order in result.orders:
            session.add(
                SimulatedOrder(
                    experiment_id=experiment.id,
                    sequence=order.sequence,
                    side=order.side.value,
                    status=order.status.value,
                    signal_bar_open_time=order.signal_bar_open_time,
                    signal_bar_close_time=order.signal_bar_close_time,
                    execution_bar_open_time=order.execution_bar_open_time,
                    reference_price=order.reference_price,
                    fill_price=order.fill_price,
                    quantity=order.quantity,
                    notional=order.notional,
                    fee=order.fee,
                    detail=order.detail,
                )
            )
        for trade in result.trades:
            session.add(
                SimulatedTrade(
                    experiment_id=experiment.id,
                    sequence=trade.sequence,
                    entry_open_time=trade.entry_open_time,
                    entry_price=trade.entry_price,
                    entry_fee=trade.entry_fee,
                    exit_open_time=trade.exit_open_time,
                    exit_price=trade.exit_price,
                    exit_fee=trade.exit_fee,
                    quantity=trade.quantity,
                    pnl_quote=trade.pnl_quote,
                    return_fraction=trade.return_fraction,
                    open_at_end=trade.open_at_end,
                    exit_reason=trade.exit_reason,
                )
            )
        session.flush()

    logger.info(
        "experiment_recorded",
        component="backtest",
        event_type="experiment_recorded",
        experiment_id=experiment_id,
        status=str(status),
        strategy=str(strategy_identity["name"]),
        orders=len(result.orders) if result else 0,
        trades=len(result.trades) if result else 0,
    )
    return StoredExperiment(
        id=experiment.id,
        experiment_id=experiment_id,
        status=status,
        orders=len(result.orders) if result else 0,
        trades=len(result.trades) if result else 0,
    )


def load_experiment(session: Session, experiment_id: str) -> Experiment | None:
    return session.execute(
        select(Experiment).where(Experiment.experiment_id == experiment_id)
    ).scalar_one_or_none()


def list_experiments(
    session: Session,
    *,
    symbol: str | None = None,
    strategy_name: str | None = None,
    limit: int = 50,
) -> list[Experiment]:
    statement = select(Experiment).order_by(Experiment.executed_at.desc(), Experiment.id.desc())
    if symbol is not None:
        statement = statement.where(Experiment.symbol == symbol)
    if strategy_name is not None:
        statement = statement.where(Experiment.strategy_name == strategy_name)
    return list(session.execute(statement.limit(limit)).scalars())


def runs_of(session: Session, *, config_hash_value: str, fingerprint: str) -> list[Experiment]:
    """Every run of one exact experiment, oldest first.

    The reproducibility question - "did the same configuration on the same
    data give the same numbers?" - is answered by comparing these rows,
    which is only possible because none of them was overwritten.
    """
    return list(
        session.execute(
            select(Experiment)
            .where(
                Experiment.config_hash == config_hash_value,
                Experiment.dataset_fingerprint == fingerprint,
            )
            .order_by(Experiment.id)
        ).scalars()
    )


def orders_of(session: Session, experiment: Experiment) -> Sequence[SimulatedOrder]:
    return list(
        session.execute(
            select(SimulatedOrder)
            .where(SimulatedOrder.experiment_id == experiment.id)
            .order_by(SimulatedOrder.sequence)
        ).scalars()
    )


def trades_of(session: Session, experiment: Experiment) -> Sequence[SimulatedTrade]:
    return list(
        session.execute(
            select(SimulatedTrade)
            .where(SimulatedTrade.experiment_id == experiment.id)
            .order_by(SimulatedTrade.sequence)
        ).scalars()
    )


def total_fees(experiment: Experiment) -> Decimal:
    """Fees as the experiment recorded them, for a quick cross-check."""
    metrics = experiment.metrics or {}
    value = metrics.get("fees_paid")
    return Decimal(str(value)) if value is not None else Decimal(0)
