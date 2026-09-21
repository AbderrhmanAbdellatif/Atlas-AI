"""The compiler: deterministic, blind to the future, and not an interpreter.

Two themes. First, that a compiled specification behaves like any other
Phase 3 strategy - same protocol, same engine, same look-ahead boundary.
Second, that its *identity* travels with it: the canonical document is the
strategy's parameters, so an experiment's config hash covers the rules.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.backtest.bars import BarHistory, LookAheadError, PositionView
from app.backtest.config import BacktestConfig, config_hash
from app.backtest.engine import run_backtest
from app.strategies.base import Signal, Strategy, describe
from app.strategies.compiler import (
    COMPILER_VERSION,
    CompilationError,
    compile_specification,
)
from app.strategies.spec import StrategySpecification
from app.strategies.validator import VALIDATOR_VERSION
from tests.phase3_helpers import PRICES, bars, dataset
from tests.phase4_helpers import specification, threshold_payload

CONFIG = BacktestConfig(
    initial_capital=Decimal(1000),
    fee_bps=Decimal(10),
    slippage_bps=Decimal(5),
    min_order_quote=Decimal(1),
)
FLAT = PositionView.flat()
LONG = PositionView(quantity=Decimal(1), average_entry_price=Decimal(100), bars_held=1)


def history(prices: tuple[str, ...], cursor: int) -> BarHistory:
    return BarHistory(bars(prices), cursor)


# --- the Phase 3 contract -------------------------------------------------


def test_a_compiled_specification_is_a_strategy() -> None:
    strategy = compile_specification(specification())
    assert isinstance(strategy, Strategy)
    assert strategy.name == "sma_2_4_cross"
    assert strategy.version == "1.0.0"
    assert strategy.warmup_bars == 5


def test_the_parameters_carry_the_document_and_the_versions() -> None:
    strategy = compile_specification(specification())
    parameters = strategy.parameters()
    assert parameters["specification"] == specification().canonical()
    assert parameters["specification_hash"] == specification().specification_hash
    assert parameters["validator_version"] == VALIDATOR_VERSION
    assert parameters["compiler_version"] == COMPILER_VERSION


def test_the_identity_of_a_run_covers_the_rules() -> None:
    """Different rules must produce a different experiment identity."""
    first = describe(compile_specification(specification()))
    other = describe(
        compile_specification(
            specification(
                entry={
                    "kind": "crosses_above",
                    "left": {"kind": "sma", "period": 3},
                    "right": {"kind": "sma", "period": 4},
                }
            )
        )
    )
    assert config_hash(CONFIG, first) != config_hash(CONFIG, other)


def test_an_invalid_specification_cannot_be_compiled() -> None:
    with pytest.raises(CompilationError):
        compile_specification(specification(warmup_bars=1))


# --- determinism ----------------------------------------------------------


def test_compiling_twice_gives_the_same_behaviour() -> None:
    data = dataset(PRICES)
    first = run_backtest(data, compile_specification(specification()), CONFIG)
    second = run_backtest(data, compile_specification(specification()), CONFIG)
    assert first.orders == second.orders
    assert first.trades == second.trades
    assert first.decisions == second.decisions
    assert first.final_equity == second.final_equity


def test_a_reloaded_specification_reproduces_the_same_signals() -> None:
    """Store the document, rebuild from it, and get identical decisions."""
    spec = specification()
    stored = spec.canonical()
    rebuilt = StrategySpecification.from_canonical(stored)

    data = dataset(PRICES)
    original = run_backtest(data, compile_specification(spec), CONFIG)
    replayed = run_backtest(data, compile_specification(rebuilt), CONFIG)

    assert replayed.decisions == original.decisions
    assert replayed.orders == original.orders
    assert replayed.final_equity == original.final_equity


# --- look-ahead -----------------------------------------------------------


def test_a_compiled_strategy_sees_only_closed_bars() -> None:
    strategy = compile_specification(specification())
    view = history(PRICES, 6)
    assert strategy.decide(view, FLAT) in set(Signal)
    with pytest.raises(LookAheadError):
        view[7]


def test_changing_a_future_bar_cannot_change_an_earlier_decision() -> None:
    altered = list(PRICES)
    altered[-1] = "9999"
    strategy = compile_specification(specification())

    last = len(PRICES) - 1
    before = [strategy.decide(history(PRICES, index), FLAT) for index in range(last)]
    after = [strategy.decide(history(tuple(altered), index), FLAT) for index in range(last)]
    assert before == after

    # Non-vacuity: the altered bar *is* visible once the cursor reaches it.
    # Shown with a threshold rule, because a crossing can legitimately give
    # the same signal either side of a large jump.
    threshold = compile_specification(
        StrategySpecification.model_validate(
            threshold_payload(
                entry={
                    "kind": "compare",
                    "left": {"kind": "price", "field": "close"},
                    "op": "gt",
                    "right": {"kind": "constant", "value": "1000"},
                },
                exit={"kind": "never"},
            )
        )
    )
    assert threshold.decide(history(PRICES, last), FLAT) is Signal.HOLD
    assert threshold.decide(history(tuple(altered), last), FLAT) is Signal.ENTER


def test_a_shifted_operand_reads_backwards_only() -> None:
    """``shift`` is bars *back*; the same rule shifted is the earlier answer."""
    spec = StrategySpecification.model_validate(
        threshold_payload(
            entry={
                "kind": "compare",
                "left": {"kind": "price", "field": "close", "shift": 1},
                "op": "gt",
                "right": {"kind": "constant", "value": "105"},
            },
            exit={"kind": "never"},
        )
    )
    shifted = compile_specification(spec)
    unshifted = compile_specification(
        StrategySpecification.model_validate(
            threshold_payload(
                entry={
                    "kind": "compare",
                    "left": {"kind": "price", "field": "close"},
                    "op": "gt",
                    "right": {"kind": "constant", "value": "105"},
                },
                exit={"kind": "never"},
            )
        )
    )
    for cursor in range(1, len(PRICES)):
        assert shifted.decide(history(PRICES, cursor), FLAT) == unshifted.decide(
            history(PRICES, cursor - 1), FLAT
        )


def test_a_rule_holds_while_its_window_is_incomplete() -> None:
    """Unavailable data is never treated as zero."""
    strategy = compile_specification(specification())
    for cursor in range(4):
        assert strategy.decide(history(PRICES, cursor), FLAT) is Signal.HOLD


# --- the indicators -------------------------------------------------------


def condition_strategy(entry: dict[str, object]):  # noqa: ANN201
    return compile_specification(
        StrategySpecification.model_validate(
            threshold_payload(entry=entry, exit={"kind": "never"})
        )
    )


def test_the_moving_average_is_the_exact_mean() -> None:
    prices = ("10", "20", "30", "40")
    strategy = condition_strategy(
        {
            "kind": "compare",
            "left": {"kind": "sma", "period": 4},
            "op": "eq",
            "right": {"kind": "constant", "value": "25"},
        }
    )
    assert strategy.decide(history(prices, 3), FLAT) is Signal.ENTER


def test_highest_and_lowest_read_the_window() -> None:
    prices = ("10", "50", "30", "20")
    highest = condition_strategy(
        {
            "kind": "compare",
            "left": {"kind": "highest", "period": 4, "source": "close"},
            "op": "eq",
            "right": {"kind": "constant", "value": "50"},
        }
    )
    lowest = condition_strategy(
        {
            "kind": "compare",
            "left": {"kind": "lowest", "period": 4, "source": "close"},
            "op": "eq",
            "right": {"kind": "constant", "value": "10"},
        }
    )
    assert highest.decide(history(prices, 3), FLAT) is Signal.ENTER
    assert lowest.decide(history(prices, 3), FLAT) is Signal.ENTER


def test_the_sum_and_stdev_are_exact_decimals() -> None:
    prices = ("10", "10", "10", "10")
    total = condition_strategy(
        {
            "kind": "compare",
            "left": {"kind": "sum", "period": 4},
            "op": "eq",
            "right": {"kind": "constant", "value": "40"},
        }
    )
    spread = condition_strategy(
        {
            "kind": "compare",
            "left": {"kind": "stdev", "period": 4},
            "op": "eq",
            "right": {"kind": "constant", "value": "0"},
        }
    )
    assert total.decide(history(prices, 3), FLAT) is Signal.ENTER
    assert spread.decide(history(prices, 3), FLAT) is Signal.ENTER


def test_a_crossing_fires_once_when_it_actually_crosses() -> None:
    """Down then up, so the fast mean is genuinely below and then above."""
    series = ("5", "4", "3", "2", "3", "5", "7", "9")
    strategy = compile_specification(
        specification(
            entry={
                "kind": "crosses_above",
                "left": {"kind": "sma", "period": 2},
                "right": {"kind": "sma", "period": 4},
            },
            exit={"kind": "never"},
        )
    )
    signals = [strategy.decide(history(series, cursor), FLAT) for cursor in range(len(series))]
    assert signals.count(Signal.ENTER) == 1


def test_a_crossing_that_predates_a_full_window_is_not_reported() -> None:
    """A strategy may not claim a crossing it could not have observed.

    On a monotonically rising series the fast mean is above the slow one from
    the first bar on which both exist, so there is no bar where "it was below
    and is now above" is visible. Reporting an ENTER there would be a
    crossing inferred from data the rule never saw.
    """
    rising = ("1", "2", "3", "4", "5", "6")
    strategy = compile_specification(
        specification(
            entry={
                "kind": "crosses_above",
                "left": {"kind": "sma", "period": 2},
                "right": {"kind": "sma", "period": 4},
            },
            exit={"kind": "never"},
        )
    )
    signals = [strategy.decide(history(rising, cursor), FLAT) for cursor in range(len(rising))]
    assert Signal.ENTER not in signals


def test_boolean_operators_combine_conditions() -> None:
    prices = ("100", "100", "100", "110")
    above = {
        "kind": "compare",
        "left": {"kind": "price", "field": "close"},
        "op": "gt",
        "right": {"kind": "constant", "value": "105"},
    }
    below = {
        "kind": "compare",
        "left": {"kind": "price", "field": "close"},
        "op": "lt",
        "right": {"kind": "constant", "value": "105"},
    }
    assert condition_strategy({"kind": "any", "operands": [above, below]}).decide(
        history(prices, 3), FLAT
    ) is Signal.ENTER
    assert condition_strategy({"kind": "all", "operands": [above, below]}).decide(
        history(prices, 3), FLAT
    ) is Signal.HOLD
    assert condition_strategy({"kind": "not", "operands": [below]}).decide(
        history(prices, 3), FLAT
    ) is Signal.ENTER


def test_an_exit_rule_only_applies_while_open() -> None:
    spec = StrategySpecification.model_validate(threshold_payload())
    strategy = compile_specification(spec)
    # close = 100 on bar 0 -> below the threshold, so: no entry while flat,
    # and an exit while open.
    assert strategy.decide(history(PRICES, 0), FLAT) is Signal.HOLD
    assert strategy.decide(history(PRICES, 0), LONG) is Signal.EXIT


def test_a_compiled_run_goes_through_the_engine_end_to_end() -> None:
    result = run_backtest(dataset(PRICES), compile_specification(specification()), CONFIG)
    assert result.orders
    assert result.strategy["parameters"]["specification_hash"] == (
        specification().specification_hash
    )
    assert result.bars == len(PRICES)


def test_the_compiler_performs_no_io(monkeypatch: pytest.MonkeyPatch) -> None:
    """No socket, no subprocess, no eval - asserted by breaking them first."""
    import builtins
    import socket
    import subprocess

    def refuse(*_args: object, **_kwargs: object):  # noqa: ANN202
        raise AssertionError("the compiler must not reach outside the process")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(builtins, "eval", refuse)
    monkeypatch.setattr(builtins, "exec", refuse)
    monkeypatch.setattr(builtins, "compile", refuse)

    result = run_backtest(dataset(PRICES), compile_specification(specification()), CONFIG)
    assert result.orders
