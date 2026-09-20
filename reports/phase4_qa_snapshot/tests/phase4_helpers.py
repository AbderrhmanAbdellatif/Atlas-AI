"""Builders shared by the Phase 4 suites.

The specification and hypothesis documents are built as **plain dicts** where
the point is to test the parsing boundary, and as models where the point is
to test behaviour. Keeping both here stops each suite from inventing its own
almost-identical fixture, which is how two tests come to disagree about what
a valid document looks like.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.research.hypothesis import (
    AuthorType,
    EvidenceKind,
    EvidenceReference,
    EvidenceReferenceType,
    HypothesisDraft,
    ResearchPeriod,
)
from app.strategies.spec import StrategySpecification
from tests.phase3_helpers import START, SYMBOL, TIMEFRAME

#: Development / validation / test windows over the 20 bars phase3_helpers
#: seeds, so a research run has somewhere legitimate to go.
DEVELOPMENT = ResearchPeriod(
    role="development", start=START, end=START + timedelta(hours=12)
)
VALIDATION = ResearchPeriod(
    role="validation", start=START + timedelta(hours=12), end=START + timedelta(hours=16)
)
TEST = ResearchPeriod(
    role="test", start=START + timedelta(hours=16), end=START + timedelta(hours=20)
)
PERIODS = (DEVELOPMENT, VALIDATION, TEST)


def spec_payload(**overrides: Any) -> dict[str, Any]:
    """A valid specification document, as a model would hand it over."""
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "name": "sma_2_4_cross",
        "version": "1.0.0",
        "timeframe": TIMEFRAME,
        "symbols": [SYMBOL],
        "entry": {
            "kind": "crosses_above",
            "left": {"kind": "sma", "period": 2, "source": "close"},
            "right": {"kind": "sma", "period": 4, "source": "close"},
        },
        "exit": {
            "kind": "crosses_below",
            "left": {"kind": "sma", "period": 2, "source": "close"},
            "right": {"kind": "sma", "period": 4, "source": "close"},
        },
        "description": "fast mean crossing a slow mean",
    }
    payload.update(overrides)
    return payload


def specification(**overrides: Any) -> StrategySpecification:
    return StrategySpecification.model_validate(spec_payload(**overrides))


def threshold_payload(**overrides: Any) -> dict[str, Any]:
    """``close > constant`` - the simplest rule that still trades."""
    fields: dict[str, Any] = {
        "name": "close_above_threshold",
        "entry": {
            "kind": "compare",
            "left": {"kind": "price", "field": "close"},
            "op": "gt",
            "right": {"kind": "constant", "value": "105"},
        },
        "exit": {
            "kind": "compare",
            "left": {"kind": "price", "field": "close"},
            "op": "lt",
            "right": {"kind": "constant", "value": "105"},
        },
    }
    fields.update(overrides)
    return spec_payload(**fields)


def hypothesis_draft(**overrides: Any) -> HypothesisDraft:
    """A complete human-authored hypothesis."""
    fields: dict[str, Any] = {
        "title": "Fast mean crossing a slow mean carries information",
        "statement": (
            "On BTC/USDT at 1h, a 2-bar mean crossing above a 4-bar mean is "
            "followed by a positive excess return over buy-and-hold."
        ),
        "rationale": (
            "A compact, falsifiable summary of a trend change, chosen because "
            "it can be refuted on held-out data rather than tuned."
        ),
        "market_assumptions": ("Spot only, no leverage.", "Fees and slippage are paid."),
        "symbols": (SYMBOL,),
        "timeframe": TIMEFRAME,
        "required_features": ("sma(2)", "sma(4)"),
        "entry_logic": "Enter when SMA(2) crosses above SMA(4).",
        "exit_logic": "Exit when SMA(2) crosses below SMA(4).",
        "risk_assumptions": ("One position at a time.", "No stop-loss is modelled."),
        "expected_failure_conditions": (
            "A range-bound market where crossings whipsaw.",
            "A gap-heavy series.",
        ),
        "evidence": (
            EvidenceReference(
                kind=EvidenceKind.FACT,
                reference_type=EvidenceReferenceType.MARKET_STATISTIC,
                locator="atlas://observation/bars",
                summary="20 stored 1h candles were measured before the hypothesis.",
                metadata={"bars": 20},
            ),
        ),
        "periods": PERIODS,
        "author_type": AuthorType.HUMAN,
    }
    fields.update(overrides)
    return HypothesisDraft(**fields)


def naive_instant() -> datetime:
    """A naive datetime, for the rejection tests."""
    return datetime(2026, 1, 1)  # noqa: DTZ001 - deliberately naive


def utc(hours: int) -> datetime:
    return (START + timedelta(hours=hours)).astimezone(UTC)
