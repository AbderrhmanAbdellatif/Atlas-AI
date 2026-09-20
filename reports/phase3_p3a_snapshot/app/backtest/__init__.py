"""Deterministic backtesting and strategy research (Phase 3).

Simulation only. Nothing in this package can place, cancel or route an order,
and nothing in it takes a credential: it reads stored public candles from the
research database and computes what would have happened. The engine choice
and the execution model are documented in docs/phase-3.md.
"""

from app.backtest.bars import Bar, BarHistory, LookAheadError, PositionView
from app.backtest.config import (
    BacktestConfig,
    ExecutionConvention,
    SizingMode,
    SlippageModel,
    config_hash,
)
from app.backtest.dataset import (
    DataQualityPolicy,
    Dataset,
    InsufficientDataError,
    InvalidDatasetError,
    load_dataset,
)
from app.backtest.engine import (
    ATLAS_NATIVE_ENGINE,
    AtlasNativeEngine,
    BacktestEngine,
    BacktestResult,
    run_backtest,
)
from app.backtest.execution import OrderSide, OrderStatus
from app.backtest.service import ExperimentOutcome, run_experiment, run_walk_forward
from app.backtest.splits import SplitRole, three_way_split, walk_forward_windows

__all__ = [
    "ATLAS_NATIVE_ENGINE",
    "AtlasNativeEngine",
    "BacktestConfig",
    "BacktestEngine",
    "BacktestResult",
    "Bar",
    "BarHistory",
    "DataQualityPolicy",
    "Dataset",
    "ExecutionConvention",
    "ExperimentOutcome",
    "InsufficientDataError",
    "InvalidDatasetError",
    "LookAheadError",
    "OrderSide",
    "OrderStatus",
    "PositionView",
    "SizingMode",
    "SlippageModel",
    "SplitRole",
    "config_hash",
    "load_dataset",
    "run_backtest",
    "run_experiment",
    "run_walk_forward",
    "three_way_split",
    "walk_forward_windows",
]
