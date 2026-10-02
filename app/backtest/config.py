"""Backtest configuration, and the arithmetic conventions it fixes.

Two things have to be pinned down for a result to be reproducible: the
numbers (capital, fees, slippage, sizing) and the *rounding*. The second is
easy to forget and impossible to recover afterwards - if quantities round
differently on two machines, every later number differs and no fingerprint
will tell you why. So the decimal context, the scales and the rounding
directions are declared here, once, and the engine uses nothing else.

Fees and slippage are expressed in **basis points** (1 bp = 0.01%). An
integer-ish bp value avoids the "is 0.001 a tenth of a percent or a tenth of
a basis point" ambiguity that makes two people's backtests disagree.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import (
    ROUND_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from enum import StrEnum
from typing import Any

# Wide enough that no intermediate product of a price and a quantity loses a
# digit before it is quantised, and fixed so the result does not depend on
# whatever context the caller happens to have set.
ARITHMETIC_PRECISION = 60

#: The one decimal context every Phase 3 calculation runs in.
#:
#: ``localcontext()`` with no argument *copies the caller's* context and then
#: overrides only what you set, so raising ``prec`` still inherits the
#: caller's rounding, traps and exponent limits. That made two identical
#: backtests disagree depending on the ambient context a caller happened to
#: have set: an SMA computed under ``prec=28`` erased a difference in the
#: 18th decimal that ``prec=60`` kept, and the annualisation factor - taken
#: outside any managed context at all - changed volatility and Sharpe
#: (P3-01). A *complete* context, applied everywhere, is the fix: nothing in
#: the money or metric path may read ``decimal.getcontext()``.
#:
#: Rounding is ROUND_HALF_EVEN for intermediate arithmetic; the documented
#: final rounding rules are unchanged, because every quantisation that a
#: stored or reported number goes through names its own rounding explicitly
#: (ROUND_HALF_UP for amounts and metrics, ROUND_DOWN for quantities).
DETERMINISTIC_CONTEXT = Context(
    prec=ARITHMETIC_PRECISION,
    rounding=ROUND_HALF_EVEN,
    Emin=-999_999,
    Emax=999_999,
    capitals=1,
    clamp=0,
    flags=[],
    traps=[InvalidOperation, DivisionByZero, Overflow],
)


@contextmanager
def deterministic() -> Iterator[Context]:
    """Run a block in :data:`DETERMINISTIC_CONTEXT`, whatever the caller set.

    ``localcontext(ctx)`` installs a *copy*, so flags raised inside do not
    leak back out and the caller's own context is restored on exit.
    """
    with localcontext(DETERMINISTIC_CONTEXT) as context:
        yield context

# Quote-currency amounts (cash, fees, notionals) are carried at 18 decimal
# places - the scale ExactDecimal stores - so what the engine computed and
# what the database holds are the same number.
QUOTE_SCALE = 18
QUOTE_QUANTUM = Decimal(1).scaleb(-QUOTE_SCALE)

BASIS_POINTS = Decimal(10_000)


class SizingMode(StrEnum):
    """How much to buy when a strategy says ENTER."""

    #: A fraction of current equity (cash + marked position).
    FRACTION_OF_EQUITY = "fraction_of_equity"
    #: A fixed amount of quote currency per entry.
    FIXED_QUOTE = "fixed_quote"


class SlippageModel(StrEnum):
    """Only one model, named rather than implied.

    A proportional rate is a modelling *assumption*, not a measurement: it
    says nothing about depth or spread. Naming it leaves room for a
    volume-aware model later without silently changing what old experiments
    meant.
    """

    PROPORTIONAL = "proportional"


class ExecutionConvention(StrEnum):
    """When an order produced at bar T may execute.

    Only ``NEXT_BAR_OPEN`` exists, and it is the whole defence against
    same-candle leakage: a decision made from bar T's close is filled at bar
    T+1's open, a price the decision could not have known.
    """

    NEXT_BAR_OPEN = "next_bar_open"


def quantize_quote(value: Decimal) -> Decimal:
    """A quote-currency amount at the stored scale, half-up."""
    with deterministic():
        return value.quantize(QUOTE_QUANTUM, rounding=ROUND_HALF_UP)


def canonical_utc_text(value: datetime) -> str:
    """One canonical spelling for an instant that takes part in an identity.

    The sibling of :func:`canonical_decimal_text`, and it exists for the same
    reason: an identity must not depend on how its inputs were spelled.
    ``isoformat()`` preserves whatever offset it is handed, so one instant
    written ``+00:00`` and the same instant written ``+03:00`` produced two
    payloads, two ``selection_hash`` values and two ``report_hash`` values
    (P5-09 for the report's own ``as_of``, P5F-06 everywhere else - inside a
    nested ranking, in aggregate windows, in suitability windows and in
    provenance timestamps).

    A naive value is read as UTC rather than converted from the host's local
    zone. ``astimezone`` on a naive datetime assumes local time, which would
    make a hash depend on the machine that computed it - and SQLite hands
    back naive datetimes, so this is a real path, not a defensive one.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC).isoformat()
    return value.astimezone(UTC).isoformat()


def canonical_decimal_text(value: Decimal) -> str:
    """One canonical spelling for a Decimal that takes part in an identity.

    Two spellings had to be ruled out before this one.

    ``str(Decimal)`` is not it: its exponent marker follows the context's
    ``capitals`` flag, so the same ``Decimal("1E+3")`` renders as ``1E+3``
    for one caller and ``1e+3`` for another, and a SHA-256 over that text
    gave one configuration two identities (P3R-03).

    ``normalize()`` was not it either, and that mistake was worse. It is
    *arithmetic*: it rounds to the context's precision first. At 60 digits an
    accepted ``min_order_quote`` of ``10 + 10^-60`` - 62 significant digits,
    and a value the configuration model accepts - became ``10``. Two
    configurations that make the simulator decide differently collapsed to
    one ``config_hash``, and a stored configuration replayed as FILLED where
    the original was SKIPPED_MIN_NOTIONAL (P3A-01). Canonicalisation must
    never change the number it is describing.

    So this function performs **no Decimal arithmetic at all**. It reads the
    value's own exact representation with ``as_tuple()`` - which is a
    property of the object, not of any context - and rewrites it as text:

    ``sign``
        ``"-"`` for a negative **non-zero** value; nothing otherwise.
    ``coefficient digits``
        taken verbatim from the tuple.
    ``trailing zeros``
        removed by raising the exponent, digit by digit. This is exact by
        construction: dropping a trailing zero and adding one to the
        exponent is the same number, so ``10``, ``10.0`` and ``1E+1`` become
        one string while nothing is rounded away.
    ``leading zeros``
        none, except the single ``0`` before the point for ``|value| < 1``
        (``1E-8`` and ``0.00000001`` both give ``"0.00000001"``).
    ``signed zero``
        every spelling of zero - ``0``, ``-0``, ``0.0``, ``-0.0``, ``0E-12``
        - is ``"0"``. Zero has no sign as a number, and the sign is the
        only thing that could have differed.
    ``notation``
        always fixed-point, never scientific: an exponent marker is what
        made the previous spelling context-dependent, so there is none to
        get wrong. A value whose exponent is enormous therefore produces a
        proportionally long string; §10 of docs/phase-3.md records that.

    The result is exact, JSON-safe, identical on 3.11 and 3.12 (``as_tuple``
    and string slicing are specified behaviour, not implementation detail),
    and ``Decimal(canonical_decimal_text(v)) == v`` for every accepted value.
    Nothing here reads or writes the ambient context, so no flag or trap can
    change the output and none is raised as a side effect.

    Non-finite input is rejected rather than spelled: ``NaN`` and infinities
    are not configuration values, and hashing their names would hide that.
    """
    if not isinstance(value, Decimal):  # pragma: no cover - defensive
        raise TypeError(f"expected Decimal, got {type(value).__name__}")
    # is_finite/as_tuple inspect the value itself; neither consults a context.
    if not value.is_finite():
        raise ValueError(f"non-finite value {value} cannot take part in an identity")

    sign, digits, exponent = value.as_tuple()
    assert isinstance(exponent, int)  # guaranteed for a finite Decimal

    if not any(digits):
        # Zero in any spelling. No sign, no scale: one number, one string.
        return "0"

    # Drop trailing zeros exactly: "d0 * 10^e" is "d * 10^(e+1)".
    coefficient = list(digits)
    while len(coefficient) > 1 and coefficient[-1] == 0:
        coefficient.pop()
        exponent += 1
    text = "".join(str(digit) for digit in coefficient)

    if exponent >= 0:
        rendered = text + "0" * exponent
    elif len(text) > -exponent:
        point = len(text) + exponent
        rendered = f"{text[:point]}.{text[point:]}"
    else:
        rendered = f"0.{'0' * (-exponent - len(text))}{text}"

    return f"-{rendered}" if sign else rendered


@dataclass(frozen=True, slots=True)
class BacktestConfig:
    """Everything about the simulation that is not the data or the strategy."""

    initial_capital: Decimal = Decimal(10_000)
    fee_bps: Decimal = Decimal(10)
    slippage_bps: Decimal = Decimal(5)
    #: Orders below this notional are not placed. Real venues refuse them,
    #: and a backtest that fills them reports trades that could not happen.
    min_order_quote: Decimal = Decimal(10)
    sizing: SizingMode = SizingMode.FRACTION_OF_EQUITY
    position_fraction: Decimal = Decimal(1)
    fixed_quote_amount: Decimal | None = None
    #: Decimal places a quantity is floored to, standing in for a venue's
    #: lot size. Floored, never rounded up: rounding up could spend cash the
    #: portfolio does not have.
    quantity_precision: int = 8
    slippage_model: SlippageModel = SlippageModel.PROPORTIONAL
    execution: ExecutionConvention = ExecutionConvention.NEXT_BAR_OPEN

    def __post_init__(self) -> None:
        for name in ("initial_capital", "fee_bps", "slippage_bps", "min_order_quote"):
            value = getattr(self, name)
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValueError(f"{name} must be a finite Decimal, got {value!r}")
        if self.initial_capital <= 0:
            raise ValueError("initial_capital must be positive")
        if self.fee_bps < 0 or self.fee_bps >= BASIS_POINTS:
            raise ValueError("fee_bps must be within [0, 10000)")
        if self.slippage_bps < 0 or self.slippage_bps >= BASIS_POINTS:
            raise ValueError("slippage_bps must be within [0, 10000)")
        if self.min_order_quote < 0:
            raise ValueError("min_order_quote must not be negative")
        if not Decimal(0) < self.position_fraction <= Decimal(1):
            raise ValueError("position_fraction must be within (0, 1]")
        if not 0 <= self.quantity_precision <= 18:
            raise ValueError("quantity_precision must be within [0, 18]")
        if self.sizing is SizingMode.FIXED_QUOTE and (
            self.fixed_quote_amount is None or self.fixed_quote_amount <= 0
        ):
            raise ValueError("fixed_quote sizing needs a positive fixed_quote_amount")

    # --- derived rates ---------------------------------------------------

    @property
    def fee_rate(self) -> Decimal:
        return self.fee_bps / BASIS_POINTS

    @property
    def slippage_rate(self) -> Decimal:
        return self.slippage_bps / BASIS_POINTS

    @property
    def quantity_quantum(self) -> Decimal:
        return Decimal(1).scaleb(-self.quantity_precision)

    def quantize_quantity(self, value: Decimal) -> Decimal:
        """Floor a quantity to the configured precision."""
        with deterministic():
            return value.quantize(self.quantity_quantum, rounding=ROUND_DOWN)

    # --- identity --------------------------------------------------------

    def canonical(self) -> dict[str, Any]:
        """JSON-ready form, with decimals in canonical text.

        Exact text rather than float: ``float(Decimal("0.1"))`` is not 0.1,
        and a config stored that way cannot be replayed to the same result.
        Canonical rather than ``str()``: see :func:`canonical_decimal_text`
        for why the obvious spelling is context-dependent.
        """
        return {
            "initial_capital": canonical_decimal_text(self.initial_capital),
            "fee_bps": canonical_decimal_text(self.fee_bps),
            "slippage_bps": canonical_decimal_text(self.slippage_bps),
            "min_order_quote": canonical_decimal_text(self.min_order_quote),
            "sizing": self.sizing.value,
            "position_fraction": canonical_decimal_text(self.position_fraction),
            "fixed_quote_amount": (
                None
                if self.fixed_quote_amount is None
                else canonical_decimal_text(self.fixed_quote_amount)
            ),
            "quantity_precision": self.quantity_precision,
            "slippage_model": self.slippage_model.value,
            "execution": self.execution.value,
        }

    @classmethod
    def from_canonical(cls, payload: dict[str, Any]) -> BacktestConfig:
        """Rebuild a config from a stored one - the replay path."""
        fixed = payload.get("fixed_quote_amount")
        return cls(
            initial_capital=Decimal(str(payload["initial_capital"])),
            fee_bps=Decimal(str(payload["fee_bps"])),
            slippage_bps=Decimal(str(payload["slippage_bps"])),
            min_order_quote=Decimal(str(payload["min_order_quote"])),
            sizing=SizingMode(payload["sizing"]),
            position_fraction=Decimal(str(payload["position_fraction"])),
            fixed_quote_amount=None if fixed is None else Decimal(str(fixed)),
            quantity_precision=int(payload["quantity_precision"]),
            slippage_model=SlippageModel(payload["slippage_model"]),
            execution=ExecutionConvention(payload["execution"]),
        )


def config_hash(config: BacktestConfig, strategy_identity: dict[str, Any]) -> str:
    """SHA-256 over the config plus the strategy's identity.

    Sorted keys and no whitespace, so the hash depends on the values and not
    on dictionary insertion order or on how the JSON was formatted.
    """
    payload = {"config": config.canonical(), "strategy": strategy_identity}
    # ``default=str`` would reintroduce the capitals dependency for any
    # Decimal a strategy puts in its parameters, so Decimals are spelled
    # canonically here too. Everything else still falls back to str().
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), default=_json_default
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _json_default(value: Any) -> str:
    if isinstance(value, Decimal):
        return canonical_decimal_text(value)
    return str(value)
