"""Turning a validated specification into a Phase 3 strategy. Deterministically.

The compiler is the only thing that converts research output into something
the simulator runs, and it is deliberately dull: it walks the specification's
tree and evaluates it against the visible history. There is no code
generation, no ``eval``, no template rendering into Python, nothing to
import and nothing to execute - a specification the validator accepted can
only ever become arithmetic over bars this module already knows how to do.

Three properties, each tested:

* **Deterministic.** The same specification compiles to a strategy whose
  ``parameters()`` are the specification's canonical document, so the
  Phase 3 ``config_hash`` covers the rules themselves. Same document, same
  hash, same signals.
* **No look-ahead.** Every operand reads through the ``BarHistory`` the
  engine hands in, which refuses any bar after the current one. A window of
  ``n`` bars ending ``shift`` bars back is taken from the visible tail; when
  the history is too short the condition is simply false, never guessed.
* **No I/O.** Nothing here touches a session, a socket or a model. A
  backtest never calls an LLM, which is what makes replaying one meaningful.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from app.backtest.config import deterministic
from app.strategies.base import Signal
from app.strategies.spec import (
    AlwaysFalse,
    BooleanOp,
    Comparison,
    Constant,
    Cross,
    PriceSource,
    StrategySpecification,
    Window,
)
from app.strategies.validator import validate_specification

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.backtest.bars import Bar, BarHistory, PositionView

#: Bumped when compiled behaviour changes for an unchanged specification.
#: Stored next to the validator version on every record, so a result can be
#: attributed to the code that produced it.
COMPILER_VERSION = "1.0.0"


class CompilationError(ValueError):
    """The specification could not be compiled. Always the validator's verdict."""


@dataclass(frozen=True, slots=True)
class _Unavailable:
    """Marker for "not enough visible history yet".

    Distinct from a value *and* from ``False``, so a missing indicator can
    neither be compared as if it were zero nor negated into a signal.
    """

    def __bool__(self) -> bool:  # pragma: no cover - defensive
        raise TypeError(
            "UNAVAILABLE is not a boolean: an unknown condition must be "
            "propagated, not coerced. Compare against UNAVAILABLE explicitly."
        )


#: "Not known yet" - the third truth value.
#:
#: Collapsing it to ``False`` was defect P4-06: ``not(unavailable)`` became
#: ``True``, so a rule whose indicator window had not filled produced an
#: ENTER during its own warm-up. Boolean composition now follows **Kleene
#: three-valued logic**, the only reading that keeps "unknown" unknown:
#:
#:   NOT U  ->  U
#:   ALL    ->  FALSE if any operand is FALSE; else U if any is U; else TRUE
#:   ANY    ->  TRUE  if any operand is TRUE;  else U if any is U; else FALSE
#:
#: ALL and ANY settle on the decisive value - one FALSE settles ALL, one TRUE
#: settles ANY - because an unknown operand beside a decisive one does not
#: make the answer unknown.
#:
#: Only an exact ``True`` produces ENTER or EXIT. Phase 3's warm-up hold is a
#: second, independent layer and is unchanged.
UNAVAILABLE = _Unavailable()

#: What a compiled condition evaluates to.
Truth = bool | _Unavailable


class CompiledStrategy:
    """A :class:`~app.strategies.base.Strategy` built from a specification.

    Satisfies the Phase 3 protocol exactly, so the engine cannot tell the
    difference between this and a hand-written baseline - which is the point:
    research strategies get no special path through the simulator.
    """

    def __init__(self, specification: StrategySpecification) -> None:
        report = validate_specification(specification)
        if not report.valid:
            raise CompilationError(
                "refusing to compile an invalid specification: "
                + ", ".join(f"{issue.code}@{issue.path}" for issue in report.issues)
            )
        self._specification = specification
        self._canonical = specification.canonical()
        self.name = specification.name
        self.version = specification.version
        self.warmup_bars = specification.effective_warmup
        self.specification_hash = specification.specification_hash
        self.compiler_version = COMPILER_VERSION
        self.validator_version = report.validator_version

    @property
    def specification(self) -> StrategySpecification:
        return self._specification

    def parameters(self) -> Mapping[str, Any]:
        """The canonical specification, so the rules are part of the identity.

        Phase 3 hashes ``describe(strategy)`` into ``config_hash``. Returning
        the document here means two experiments differ in identity exactly
        when their rules differ - the property §14 of the brief asks for.
        """
        return {
            "specification": self._canonical,
            "specification_hash": self.specification_hash,
            "compiler_version": self.compiler_version,
            "validator_version": self.validator_version,
        }

    def decide(self, history: BarHistory, position: PositionView) -> Signal:
        """Entry when flat, exit when open. Pure, and blind to the future.

        A rule must be *exactly* true to act. UNAVAILABLE - not enough
        visible history - holds, and so does False; they are different
        answers, but neither is a signal.
        """
        with deterministic():
            if position.is_open:
                if _evaluate(self._specification.exit, history) is True:
                    return Signal.EXIT
                return Signal.HOLD
            if _evaluate(self._specification.entry, history) is True:
                return Signal.ENTER
            return Signal.HOLD

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<CompiledStrategy {self.name}@{self.version} {self.specification_hash[:12]}>"


def compile_specification(specification: StrategySpecification) -> CompiledStrategy:
    """Compile a validated specification. The only entry point."""
    return CompiledStrategy(specification)


# --- evaluation ------------------------------------------------------------


def _evaluate(condition: Any, history: BarHistory) -> Truth:
    """A condition's truth at the current bar: True, False or UNAVAILABLE.

    Three-valued on purpose - see :data:`UNAVAILABLE`. "I cannot tell yet"
    is a different answer from "no", and only the first may not be negated
    into a yes.
    """
    if isinstance(condition, AlwaysFalse):
        return False

    if isinstance(condition, BooleanOp):
        if condition.kind == "not":
            inner = _evaluate(condition.operands[0], history)
            # The P4-06 rule: the negation of an unknown is unknown.
            if inner is UNAVAILABLE:
                return UNAVAILABLE
            return not inner
        results = [_evaluate(operand, history) for operand in condition.operands]
        if condition.kind == "all":
            if any(result is False for result in results):
                return False
            if any(result is UNAVAILABLE for result in results):
                return UNAVAILABLE
            return True
        if any(result is True for result in results):
            return True
        if any(result is UNAVAILABLE for result in results):
            return UNAVAILABLE
        return False

    if isinstance(condition, Comparison):
        left = _value(condition.left, history, offset=0)
        right = _value(condition.right, history, offset=0)
        if isinstance(left, _Unavailable) or isinstance(right, _Unavailable):
            return UNAVAILABLE
        return _compare(left, condition.op, right)

    if isinstance(condition, Cross):
        # A crossing needs *both* bars: the one before and the current one.
        # Missing either leaves the answer unknown, not false.
        previous_left = _value(condition.left, history, offset=1)
        previous_right = _value(condition.right, history, offset=1)
        current_left = _value(condition.left, history, offset=0)
        current_right = _value(condition.right, history, offset=0)
        if any(
            isinstance(value, _Unavailable)
            for value in (previous_left, previous_right, current_left, current_right)
        ):
            return UNAVAILABLE
        if condition.kind == "crosses_above":
            return previous_left <= previous_right and current_left > current_right
        return previous_left >= previous_right and current_left < current_right

    raise CompilationError(  # pragma: no cover - the schema forbids it
        f"unsupported condition {type(condition).__name__}"
    )


def _compare(left: Decimal, op: str, right: Decimal) -> bool:
    if op == "gt":
        return left > right
    if op == "gte":
        return left >= right
    if op == "lt":
        return left < right
    if op == "lte":
        return left <= right
    if op == "eq":
        return left == right
    return left != right


def _value(operand: Any, history: BarHistory, *, offset: int) -> Decimal | _Unavailable:
    """One operand's value, ``offset`` bars before the current one.

    ``offset`` is how a crossing looks back one bar; it is added to the
    operand's own ``shift``. Both count *backwards*, and neither can be
    negative, so no arrangement of them reaches a bar the history would
    refuse to show.
    """
    if isinstance(operand, Constant):
        return operand.value

    if isinstance(operand, PriceSource):
        bar = _bar_at(history, operand.shift + offset)
        if bar is None:
            return UNAVAILABLE
        return _field(bar, operand.field)

    if isinstance(operand, Window):
        window = _window(history, operand.period, operand.shift + offset)
        if window is None:
            return UNAVAILABLE
        values = [_field(bar, operand.source) for bar in window]
        return _aggregate(operand.kind, values)

    raise CompilationError(  # pragma: no cover - the schema forbids it
        f"unsupported operand {type(operand).__name__}"
    )


def _bar_at(history: BarHistory, back: int) -> Bar | None:
    visible = len(history)
    index = visible - 1 - back
    if index < 0:
        return None
    return history[index]  # type: ignore[return-value]


def _window(history: BarHistory, period: int, back: int) -> Sequence[Bar] | None:
    """``period`` bars ending ``back`` bars before the current one."""
    visible = len(history)
    stop = visible - back
    start = stop - period
    if start < 0 or stop <= 0:
        return None
    return history[start:stop]  # type: ignore[return-value]


def _field(bar: Bar, field: str) -> Decimal:
    return getattr(bar, field)  # the schema restricts field to OHLCV names


def _aggregate(kind: str, values: Sequence[Decimal]) -> Decimal:
    """Rolling aggregates, in the deterministic context.

    ``sum`` and ``/`` round to the current context, which is why every caller
    of this module's arithmetic runs inside ``deterministic()`` (P3-01).
    """
    with deterministic():
        if kind == "sma":
            return sum(values, start=Decimal(0)) / Decimal(len(values))
        if kind == "sum":
            return sum(values, start=Decimal(0))
        if kind == "highest":
            return max(values)
        if kind == "lowest":
            return min(values)
        # Sample standard deviation (n - 1), matching app.evaluation.metrics.
        mean = sum(values, start=Decimal(0)) / Decimal(len(values))
        variance = sum(((value - mean) ** 2 for value in values), start=Decimal(0)) / Decimal(
            len(values) - 1
        )
        return variance.sqrt()
