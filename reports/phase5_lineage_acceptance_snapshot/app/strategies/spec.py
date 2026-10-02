"""The strategy specification language: a *description* of rules, never code.

Phase 4 lets a research model propose strategies. The single most dangerous
thing it could produce is something executable, so the specification is a
closed, typed data structure: a small set of indicators, comparisons and
boolean combinators, parsed by Pydantic with ``extra="forbid"``. There is no
expression string to parse, no ``eval``, no ``exec``, no callable, no import
name, no path and no URL anywhere in the schema - a model cannot express
those things here, which is a stronger guarantee than filtering them out
afterwards.

Two properties the rest of Phase 4 rests on:

* **Determinism.** A specification canonicalises to one JSON document, and
  that document's SHA-256 is its identity. Same rules, same hash; changed
  rules, changed hash. Decimals are spelled with
  :func:`~app.backtest.config.canonical_decimal_text`, the lossless
  canonical form from P3A-01.
* **No future data.** Every indicator reads a window that ends at the
  current bar. ``shift`` counts bars *backwards* and is non-negative by
  construction, so "the value two bars ago" is expressible and "the value
  next bar" is not.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.backtest.config import canonical_decimal_text
from app.collectors.timeframes import SUPPORTED_TIMEFRAMES

#: Bumped when the schema changes shape. Stored on every specification so an
#: old record stays interpretable after the language grows.
SPEC_SCHEMA_VERSION = "1.0"

#: Hard ceilings. They exist so a generated specification cannot become a
#: denial-of-service or an unreadable wall of nesting; they are part of the
#: documented domain, not a heuristic.
MAX_PERIOD = 5_000
MAX_SHIFT = 5_000
MAX_NODES = 200
MAX_DEPTH = 8


class SpecModel(BaseModel):
    """Base for every node: strict, frozen, and closed to unknown fields.

    ``extra="forbid"`` is the load-bearing setting. A model that invents
    ``{"kind": "sma", "period": 20, "command": "rm -rf /"}`` is rejected at
    parse time with a structured error rather than having the extra field
    silently ignored.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, strict=False)


# --- price sources ---------------------------------------------------------


PriceField = Literal["open", "high", "low", "close", "volume"]


class PriceSource(SpecModel):
    """A raw series value, optionally some bars back."""

    kind: Literal["price"] = "price"
    field: PriceField = "close"
    #: Bars back from the current one. 0 is the current (closed) bar.
    shift: int = Field(default=0, ge=0, le=MAX_SHIFT)

    @property
    def lookback(self) -> int:
        return self.shift + 1


class Constant(SpecModel):
    """A fixed number. Decimal, so a threshold is exact."""

    kind: Literal["constant"] = "constant"
    value: Decimal

    @field_validator("value")
    @classmethod
    def _finite(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("a constant must be a finite number")
        return value

    @property
    def lookback(self) -> int:
        return 0


class Window(SpecModel):
    """A rolling function over ``period`` bars ending ``shift`` bars back."""

    kind: Literal["sma", "stdev", "highest", "lowest", "sum"]
    period: int = Field(ge=1, le=MAX_PERIOD)
    source: PriceField = "close"
    shift: int = Field(default=0, ge=0, le=MAX_SHIFT)

    @model_validator(mode="after")
    def _stdev_needs_two(self) -> Window:
        if self.kind == "stdev" and self.period < 2:
            raise ValueError("stdev needs a period of at least 2")
        return self

    @property
    def lookback(self) -> int:
        return self.period + self.shift


Operand = Annotated[PriceSource | Constant | Window, Field(discriminator="kind")]


# --- conditions ------------------------------------------------------------


class Comparison(SpecModel):
    """``left <op> right`` on the current bar."""

    kind: Literal["compare"] = "compare"
    left: Operand
    op: Literal["gt", "gte", "lt", "lte", "eq", "neq"]
    right: Operand

    @property
    def lookback(self) -> int:
        return max(self.left.lookback, self.right.lookback)


class Cross(SpecModel):
    """``left`` crossing ``right``, measured between the last two bars.

    A crossing is a *change*, so it needs one bar of history beyond whatever
    its operands need. That extra bar is included in ``lookback``; nothing
    downstream has to remember to add it.
    """

    kind: Literal["crosses_above", "crosses_below"]
    left: Operand
    right: Operand

    @property
    def lookback(self) -> int:
        return max(self.left.lookback, self.right.lookback) + 1


class BooleanOp(SpecModel):
    """``all`` / ``any`` / ``not`` over sub-conditions."""

    kind: Literal["all", "any", "not"]
    operands: tuple[Condition, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _arity(self) -> BooleanOp:
        if self.kind == "not" and len(self.operands) != 1:
            raise ValueError("'not' takes exactly one operand")
        if self.kind in {"all", "any"} and len(self.operands) < 2:
            raise ValueError(f"'{self.kind}' takes at least two operands")
        return self

    @property
    def lookback(self) -> int:
        return max(operand.lookback for operand in self.operands)


class AlwaysFalse(SpecModel):
    """An explicit "never" - the only way to say "no exit rule".

    Spelling it out beats allowing ``None``: a missing exit and a deliberate
    hold-forever read identically in JSON, and only one of them is a
    hypothesis.
    """

    kind: Literal["never"] = "never"

    @property
    def lookback(self) -> int:
        return 0


Condition = Annotated[
    Comparison | Cross | BooleanOp | AlwaysFalse, Field(discriminator="kind")
]

BooleanOp.model_rebuild()


# --- the specification -----------------------------------------------------


class StrategySpecification(SpecModel):
    """A complete, validated-by-construction description of a strategy.

    It says what to compute and when to enter and exit. It says nothing
    about money: capital, fees, slippage and sizing stay in
    :class:`~app.backtest.config.BacktestConfig`, because those are the
    *experiment's* assumptions, not the hypothesis's, and mixing them would
    make one specification mean different things in different runs.
    """

    schema_version: Literal["1.0"] = SPEC_SCHEMA_VERSION
    name: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_\-]*$")
    #: Author-assigned label. The machine identity is the hash, not this.
    version: str = Field(default="1.0.0", max_length=32, pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    timeframe: str
    symbols: tuple[str, ...] = Field(min_length=1, max_length=16)
    entry: Condition
    exit: Condition = AlwaysFalse()
    #: Extra bars required before the first decision, on top of what the
    #: rules themselves need. Declared, never inferred silently.
    warmup_bars: int | None = Field(default=None, ge=0, le=MAX_PERIOD)
    #: Which sizing rule of the *config* this specification assumes. A
    #: reference, not an amount: the specification cannot set capital.
    position_sizing: Literal["config_default"] = "config_default"
    description: str = Field(default="", max_length=2_000)

    @field_validator("timeframe")
    @classmethod
    def _known_timeframe(cls, value: str) -> str:
        if value not in SUPPORTED_TIMEFRAMES:
            raise ValueError(
                f"unsupported timeframe {value!r}; supported: "
                f"{', '.join(sorted(SUPPORTED_TIMEFRAMES))}"
            )
        return value

    @field_validator("symbols")
    @classmethod
    def _unified_symbols(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for symbol in value:
            if "/" not in symbol or len(symbol) > 32:
                raise ValueError(f"{symbol!r} is not a unified BASE/QUOTE symbol")
        return value

    @property
    def required_lookback(self) -> int:
        """Bars the rules themselves need before they mean anything."""
        return max(self.entry.lookback, self.exit.lookback)

    @property
    def effective_warmup(self) -> int:
        """What the engine is told to hold back.

        The declared warm-up when there is one, otherwise the rules' own
        requirement. Taking the maximum rather than trusting the declaration
        means an under-declared specification still cannot trade on a
        half-formed indicator.
        """
        required = self.required_lookback
        if self.warmup_bars is None:
            return required
        return max(self.warmup_bars, required)

    # --- identity ---------------------------------------------------------

    def canonical(self) -> dict[str, Any]:
        """The JSON document this specification *is*.

        Produced from the validated model, with decimals in the lossless
        canonical form and keys sorted at serialisation time, so two
        equivalent specifications - built in a different field order, or
        with ``10`` written as ``10.0`` - produce one document and one hash.
        """
        return _canonicalise(self.model_dump(mode="python"))

    def canonical_json(self) -> str:
        return json.dumps(self.canonical(), sort_keys=True, separators=(",", ":"))

    @property
    def specification_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    @classmethod
    def from_canonical(cls, payload: dict[str, Any]) -> StrategySpecification:
        """Rebuild from a stored document - the replay path."""
        return cls.model_validate(payload)


def _canonicalise(value: Any) -> Any:
    """Recursively make a dumped model JSON-safe and canonical."""
    if isinstance(value, Decimal):
        return canonical_decimal_text(value)
    if isinstance(value, dict):
        return {key: _canonicalise(item) for key, item in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_canonicalise(item) for item in value]
    return value


def specification_hash(payload: dict[str, Any]) -> str:
    """Hash a stored canonical document without rebuilding the model."""
    return hashlib.sha256(
        json.dumps(_canonicalise(payload), sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
