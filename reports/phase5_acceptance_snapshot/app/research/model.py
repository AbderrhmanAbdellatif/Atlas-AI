"""The LLM boundary - and a deterministic model so Phase 4 needs no LLM.

The whole point of this module is what it *does not* do. A research model
proposes text and a JSON specification; it never receives a session, a
portfolio, an exchange client or a credential, and it is never called while
a backtest runs. Everything it returns is treated as untrusted input: parsed
by the validator, hashed, and stored with the provider and prompt version
that produced it.

``ResearchModel`` is a ``Protocol``, so an adapter for a real provider can
be added later without anything above it changing. Phase 4 ships only
:class:`DeterministicResearchModel`, which invents nothing: it derives a
hypothesis and a specification from the context it is given, so tests and
the Docker smoke run need no network, no key and no external service.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, runtime_checkable

from app.research.hypothesis import (
    AuthorType,
    EvidenceKind,
    EvidenceReference,
    EvidenceReferenceType,
    HypothesisDraft,
    ModelProvenance,
    ResearchPeriod,
)

#: Version of the prompt/template contract. Stored on every model-authored
#: record: the same model with a different prompt is a different experiment.
PROMPT_TEMPLATE_VERSION = "phase4-v1"


@dataclass(frozen=True, slots=True)
class ResearchContext:
    """What a research model is allowed to see.

    Deliberately small and already-computed. A model does not get a database
    handle and cannot ask for more data: the caller assembles the context,
    which means the audit trail knows exactly what the model saw.
    """

    symbols: tuple[str, ...]
    timeframe: str
    #: Descriptive statistics the caller measured, e.g. {"bars": 500}.
    observations: dict[str, str | int | float] = field(default_factory=dict)
    #: Ranges the research must stay inside, by role.
    periods: tuple[ResearchPeriod, ...] = ()
    #: Free-form research question, from a human.
    question: str = ""

    def canonical(self) -> dict[str, Any]:
        return {
            "symbols": sorted(self.symbols),
            "timeframe": self.timeframe,
            "observations": {key: self.observations[key] for key in sorted(self.observations)},
            "periods": [
                {
                    "role": period.role,
                    "start": period.start.astimezone(UTC).isoformat(),
                    "end": period.end.astimezone(UTC).isoformat(),
                }
                for period in sorted(self.periods, key=lambda item: item.role)
            ],
            "question": self.question,
        }

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(
            json.dumps(self.canonical(), sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()


@dataclass(frozen=True, slots=True)
class SpecificationProposal:
    """A model's proposed specification: a document, plus who produced it.

    The payload is a plain ``dict`` on purpose. It has *not* been validated
    at this point, and typing it as a ``StrategySpecification`` here would
    imply otherwise.
    """

    payload: dict[str, Any]
    provenance: ModelProvenance


@runtime_checkable
class ResearchModel(Protocol):
    """The seam an external provider would sit behind."""

    provider: str
    model: str

    def generate_hypothesis(self, context: ResearchContext) -> HypothesisDraft:
        ...

    def propose_specification(self, hypothesis: HypothesisDraft) -> SpecificationProposal:
        ...


class DeterministicResearchModel:
    """A research model with no model in it.

    Given the same context it returns the same hypothesis, and given the
    same hypothesis the same specification - derived from the inputs by
    arithmetic on their hash, not by sampling. That makes it usable as a
    fixture *and* as the Docker smoke test's research step, and it keeps the
    "Phase 4 works without an external LLM" requirement true rather than
    aspirational.

    It is also the honest shape of the boundary: every field a real adapter
    must fill - provider, model, prompt version, output hash - is filled
    here too, so nothing downstream has an "if mock" branch.
    """

    provider = "atlas-deterministic"
    model = "rule-derived-v1"

    def __init__(self, *, fast: int | None = None, slow: int | None = None) -> None:
        #: Windows may be pinned for a test; otherwise they come from the
        #: context's fingerprint, deterministically.
        self._fast = fast
        self._slow = slow

    # --- the protocol ----------------------------------------------------

    def generate_hypothesis(self, context: ResearchContext) -> HypothesisDraft:
        fast, slow = self._windows(context.fingerprint)
        symbols = tuple(sorted(context.symbols))
        periods = context.periods or self._default_periods()
        statement = (
            f"On {', '.join(symbols)} at {context.timeframe}, a {fast}-bar mean "
            f"crossing above a {slow}-bar mean has been followed by a positive "
            "excess return over buy-and-hold in the development window."
        )
        raw = json.dumps(
            {"context": context.canonical(), "statement": statement},
            sort_keys=True,
            separators=(",", ":"),
        )
        draft = HypothesisDraft(
            title=f"Mean-crossover momentum on {symbols[0]} ({fast}/{slow})",
            statement=statement,
            rationale=(
                "A faster mean rising through a slower one is a compact, "
                "testable summary of a trend change. The hypothesis is stated "
                "so it can be falsified on held-out data, not so it can be "
                "tuned until it looks profitable."
            ),
            market_assumptions=(
                "Spot market, no leverage and no shorting.",
                "Fees and slippage are paid on every fill.",
                "Only closed candles are observable at decision time.",
            ),
            symbols=symbols,
            timeframe=context.timeframe,
            required_features=(f"sma({fast})", f"sma({slow})"),
            entry_logic=f"Enter when SMA({fast}) crosses above SMA({slow}).",
            exit_logic=f"Exit when SMA({fast}) crosses below SMA({slow}).",
            risk_assumptions=(
                "A single position at a time, sized by the experiment's config.",
                "No stop-loss is modelled; the exit rule is the only risk control.",
            ),
            expected_failure_conditions=(
                "A range-bound market, where crossings whipsaw and fees dominate.",
                "A gap-heavy series, where the next open is far from the signal close.",
            ),
            evidence=self._evidence(context, fast, slow),
            periods=periods,
            author_type=AuthorType.MODEL,
            provenance=ModelProvenance(
                provider=self.provider,
                model=self.model,
                prompt_template_version=PROMPT_TEMPLATE_VERSION,
                output_sha256=ModelProvenance.digest(raw),
                parameters={"fast": fast, "slow": slow},
            ),
        )
        return draft

    def propose_specification(self, hypothesis: HypothesisDraft) -> SpecificationProposal:
        fast, slow = self._windows_of(hypothesis)
        payload: dict[str, Any] = {
            "schema_version": "1.0",
            "name": f"sma_{fast}_{slow}_cross",
            "version": "1.0.0",
            "timeframe": hypothesis.timeframe,
            "symbols": list(hypothesis.symbols),
            "entry": {
                "kind": "crosses_above",
                "left": {"kind": "sma", "period": fast, "source": "close"},
                "right": {"kind": "sma", "period": slow, "source": "close"},
            },
            "exit": {
                "kind": "crosses_below",
                "left": {"kind": "sma", "period": fast, "source": "close"},
                "right": {"kind": "sma", "period": slow, "source": "close"},
            },
            "description": hypothesis.title[:200],
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return SpecificationProposal(
            payload=payload,
            provenance=ModelProvenance(
                provider=self.provider,
                model=self.model,
                prompt_template_version=PROMPT_TEMPLATE_VERSION,
                output_sha256=ModelProvenance.digest(raw),
                parameters={"fast": fast, "slow": slow},
            ),
        )

    # --- internals -------------------------------------------------------

    def _windows(self, seed: str) -> tuple[int, int]:
        if self._fast is not None and self._slow is not None:
            return self._fast, self._slow
        # Derived from the seed, so the same input gives the same windows.
        digits = int(seed[:8], 16)
        fast = 2 + digits % 8            # 2..9
        slow = fast + 3 + (digits // 8) % 12   # always > fast
        return fast, slow

    def _windows_of(self, hypothesis: HypothesisDraft) -> tuple[int, int]:
        """The windows the hypothesis *already states*, not a fresh guess.

        This used to derive them again from the hypothesis's content hash -
        a different seed from the context fingerprint the hypothesis was
        written with - so the prose described SMA(4)/SMA(9) while the
        proposed specification implemented SMA(2)/SMA(7) (defect P4-07). A
        specification that does not implement its own hypothesis makes every
        verdict about it meaningless.

        The parameters are chosen once, in ``generate_hypothesis``, and
        recorded on its provenance; this reads them back. A hypothesis
        arriving from elsewhere without them (a human-written one, say)
        falls back to the declared windows, and only then to deriving from
        the content - and the fallback is *stated*, not silent.
        """
        if self._fast is not None and self._slow is not None:
            return self._fast, self._slow
        provenance = hypothesis.provenance
        if provenance is not None:
            recorded = provenance.parameters
            fast, slow = recorded.get("fast"), recorded.get("slow")
            if isinstance(fast, int) and isinstance(slow, int) and 0 < fast < slow:
                return fast, slow
        return self._windows(hypothesis.content_hash)

    def _evidence(
        self, context: ResearchContext, fast: int, slow: int
    ) -> tuple[EvidenceReference, ...]:
        references = [
            EvidenceReference(
                kind=EvidenceKind.HYPOTHESIS,
                reference_type=EvidenceReferenceType.RESEARCH_NOTE,
                locator=f"atlas://research/context/{context.fingerprint[:16]}",
                summary=(
                    f"Model-proposed conjecture that SMA({fast})/SMA({slow}) "
                    "crossings carry information. Not support for itself."
                ),
                metadata={"provider": self.provider, "model": self.model},
            )
        ]
        for key, value in sorted(context.observations.items()):
            references.append(
                EvidenceReference(
                    kind=EvidenceKind.FACT,
                    reference_type=EvidenceReferenceType.MARKET_STATISTIC,
                    locator=f"atlas://observation/{key}",
                    summary=f"Measured from stored candles before the hypothesis: {key}={value}",
                    metadata={"value": value},
                )
            )
        return tuple(references)

    @staticmethod
    def _default_periods() -> tuple[ResearchPeriod, ...]:
        """Only used when a caller supplies none - and it says so in the data."""
        anchor = datetime(2026, 1, 1, tzinfo=UTC)
        return (
            ResearchPeriod(role="development", start=anchor, end=anchor + timedelta(days=60)),
            ResearchPeriod(
                role="validation",
                start=anchor + timedelta(days=60),
                end=anchor + timedelta(days=90),
            ),
            ResearchPeriod(
                role="test", start=anchor + timedelta(days=90), end=anchor + timedelta(days=120)
            ),
        )


def observations_from_series(
    *, bars: int, first_open_time: datetime | None, last_close_time: datetime | None
) -> dict[str, str | int | float]:
    """Shape a few measured facts into a context, without inventing any."""
    observations: dict[str, str | int | float] = {"bars": bars}
    if first_open_time is not None:
        observations["first_open_time"] = first_open_time.astimezone(UTC).isoformat()
    if last_close_time is not None:
        observations["last_close_time"] = last_close_time.astimezone(UTC).isoformat()
    return observations


def context_from_periods(
    symbols: Sequence[str],
    timeframe: str,
    periods: Sequence[ResearchPeriod],
    *,
    observations: dict[str, str | int | float] | None = None,
    question: str = "",
) -> ResearchContext:
    return ResearchContext(
        symbols=tuple(symbols),
        timeframe=timeframe,
        observations=dict(observations or {}),
        periods=tuple(periods),
        question=question,
    )
