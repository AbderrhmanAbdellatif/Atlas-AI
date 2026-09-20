"""Deterministic backtesting and strategy research (Phase 3).

Simulation only. Nothing in this package can place, cancel or route an order,
and nothing in it takes a credential: it reads stored public candles from the
research database and computes what would have happened. The engine choice
and the execution model are documented in docs/phase-3.md.

**Why these re-exports are lazy.** They used to be plain imports, which meant
importing *any* submodule - ``from app.backtest.config import deterministic``,
say - executed this file and pulled in the engine, the service layer, the
metrics module and the strategy baselines. Those modules import each other in
the normal, one-way direction (``service`` needs ``metrics``, ``metrics``
needs ``config``), so the eager package import closed cycles that only
resolved when some *other* module happened to be imported first. Phase 4 hit
it twice: ``import app.strategies`` and ``import app.evaluation`` both failed
on a clean interpreter, at the accepted Phase 3 commit as well.

PEP 562 module ``__getattr__`` keeps the public surface - ``from app.backtest
import run_backtest`` still works - while importing a submodule stays a
submodule import. No behaviour changes; only the import graph does.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

#: Public name -> the submodule that defines it. One table, so the surface
#: and the lazy loader cannot drift apart.
_EXPORTS: dict[str, str] = {
    "ATLAS_NATIVE_ENGINE": "app.backtest.engine",
    "AtlasNativeEngine": "app.backtest.engine",
    "BacktestEngine": "app.backtest.engine",
    "BacktestResult": "app.backtest.engine",
    "run_backtest": "app.backtest.engine",
    "Bar": "app.backtest.bars",
    "BarHistory": "app.backtest.bars",
    "LookAheadError": "app.backtest.bars",
    "PositionView": "app.backtest.bars",
    "BacktestConfig": "app.backtest.config",
    "ExecutionConvention": "app.backtest.config",
    "SizingMode": "app.backtest.config",
    "SlippageModel": "app.backtest.config",
    "canonical_decimal_text": "app.backtest.config",
    "config_hash": "app.backtest.config",
    "deterministic": "app.backtest.config",
    "DataQualityPolicy": "app.backtest.dataset",
    "Dataset": "app.backtest.dataset",
    "InsufficientDataError": "app.backtest.dataset",
    "InvalidDatasetError": "app.backtest.dataset",
    "load_dataset": "app.backtest.dataset",
    "require_simulation_window": "app.backtest.dataset",
    "OrderSide": "app.backtest.execution",
    "OrderStatus": "app.backtest.execution",
    "ExperimentOutcome": "app.backtest.service",
    "run_experiment": "app.backtest.service",
    "run_walk_forward": "app.backtest.service",
    "SplitRole": "app.backtest.splits",
    "three_way_split": "app.backtest.splits",
    "walk_forward_windows": "app.backtest.splits",
}

if TYPE_CHECKING:  # pragma: no cover - for type checkers and editors only
    # Redundant aliases: these are explicit re-exports, which is also what
    # tells a linter they are not dead imports (__all__ is built from the
    # table above, so it cannot be read statically).
    from app.backtest.bars import Bar as Bar
    from app.backtest.bars import BarHistory as BarHistory
    from app.backtest.bars import LookAheadError as LookAheadError
    from app.backtest.bars import PositionView as PositionView
    from app.backtest.config import BacktestConfig as BacktestConfig
    from app.backtest.config import ExecutionConvention as ExecutionConvention
    from app.backtest.config import SizingMode as SizingMode
    from app.backtest.config import SlippageModel as SlippageModel
    from app.backtest.config import canonical_decimal_text as canonical_decimal_text
    from app.backtest.config import config_hash as config_hash
    from app.backtest.config import deterministic as deterministic
    from app.backtest.dataset import DataQualityPolicy as DataQualityPolicy
    from app.backtest.dataset import Dataset as Dataset
    from app.backtest.dataset import InsufficientDataError as InsufficientDataError
    from app.backtest.dataset import InvalidDatasetError as InvalidDatasetError
    from app.backtest.dataset import load_dataset as load_dataset
    from app.backtest.dataset import require_simulation_window as require_simulation_window
    from app.backtest.engine import ATLAS_NATIVE_ENGINE as ATLAS_NATIVE_ENGINE
    from app.backtest.engine import AtlasNativeEngine as AtlasNativeEngine
    from app.backtest.engine import BacktestEngine as BacktestEngine
    from app.backtest.engine import BacktestResult as BacktestResult
    from app.backtest.engine import run_backtest as run_backtest
    from app.backtest.execution import OrderSide as OrderSide
    from app.backtest.execution import OrderStatus as OrderStatus
    from app.backtest.service import ExperimentOutcome as ExperimentOutcome
    from app.backtest.service import run_experiment as run_experiment
    from app.backtest.service import run_walk_forward as run_walk_forward
    from app.backtest.splits import SplitRole as SplitRole
    from app.backtest.splits import three_way_split as three_way_split
    from app.backtest.splits import walk_forward_windows as walk_forward_windows


def __getattr__(name: str) -> Any:
    """Import the defining submodule on first access (PEP 562)."""
    module_name = _EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    return getattr(import_module(module_name), name)


def __dir__() -> list[str]:
    return sorted(_EXPORTS)


__all__ = sorted(_EXPORTS)
