"""The research domain: hypotheses, evidence and research periods.

A hypothesis here is **research metadata**, not a trading instruction. It
records what someone (or some model) believed, why, what would falsify it,
and which stretch of history may be used to examine it. Nothing in this
module can trade; the only thing that reaches the simulator is a
specification that passed the validator.

Everything is a Pydantic model with ``extra="forbid"``, for the same reason
the specification language is: a research record is written from untrusted
output, and a field nobody declared is a field nobody reviewed.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.collectors.timeframes import SUPPORTED_TIMEFRAMES


class HypothesisStatus(StrEnum):
    """Where a hypothesis is in its life.

    A transition never edits a row: it writes a new version (see
    :mod:`app.research.repository`), so the history of what was believed
    when is itself evidence.
    """

    DRAFT = "draft"
    VALIDATED = "validated"
    REJECTED = "rejected"
    TESTED = "tested"
    ARCHIVED = "archived"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


#: Which transitions are allowed. Written out rather than inferred, because
#: "any status may follow any status" is how a TESTED hypothesis quietly
#: becomes a DRAFT again and loses its result.
ALLOWED_TRANSITIONS: dict[HypothesisStatus, frozenset[HypothesisStatus]] = {
    HypothesisStatus.DRAFT: frozenset(
        {HypothesisStatus.VALIDATED, HypothesisStatus.REJECTED, HypothesisStatus.ARCHIVED}
    ),
    HypothesisStatus.VALIDATED: frozenset(
        {HypothesisStatus.TESTED, HypothesisStatus.REJECTED, HypothesisStatus.ARCHIVED}
    ),
    HypothesisStatus.TESTED: frozenset(
        {HypothesisStatus.ARCHIVED, HypothesisStatus.REJECTED}
    ),
    HypothesisStatus.REJECTED: frozenset({HypothesisStatus.ARCHIVED}),
    HypothesisStatus.ARCHIVED: frozenset(),
}


class AuthorType(StrEnum):
    """Who proposed it. A model's proposal is not a human's, and vice versa."""

    HUMAN = "human"
    MODEL = "model"
    #: Produced by code in this repository (a baseline, a fixture, a sweep).
    SYSTEM = "system"


class EvidenceKind(StrEnum):
    """What *kind* of claim a reference supports.

    The distinction is the point of the evidence layer. A measurement this
    system computed is not the same thing as a sentence a model wrote, and
    flattening them into "evidence" is how a research record starts citing
    itself.
    """

    #: Something measured from data this system holds, reproducibly.
    FACT = "fact"
    #: Something an external source asserts. The source is recorded; the
    #: claim is not thereby true.
    SOURCE_CLAIM = "source_claim"
    #: A conjecture. Explicitly not support for itself.
    HYPOTHESIS = "hypothesis"
    #: A conclusion drawn from other entries, including by a model.
    INFERENCE = "inference"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


class EvidenceReferenceType(StrEnum):
    MARKET_STATISTIC = "market_statistic"
    ATLAS_EXPERIMENT = "atlas_experiment"
    PUBLIC_URL = "public_url"
    ACADEMIC_PAPER = "academic_paper"
    RESEARCH_NOTE = "research_note"


class ResearchModel(BaseModel):
    """Base: strict and closed."""

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class ModelProvenance(ResearchModel):
    """Which model said it, under which prompt, and what exactly came back.

    ``output_sha256`` is over the raw output as received. It is what lets a
    reviewer ask "is this the text the model actually produced?" without
    trusting the summary stored beside it.
    """

    provider: str = Field(max_length=64)
    model: str = Field(max_length=128)
    prompt_template_version: str = Field(max_length=32)
    output_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    #: Optional, and never a secret: no API key, token or URL with
    #: credentials may be stored here. The settings layer holds the key as a
    #: SecretStr and nothing copies it out.
    parameters: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @field_validator("parameters")
    @classmethod
    def _no_credentials(cls, value: dict[str, Any]) -> dict[str, Any]:
        from app.redaction import is_sensitive_key

        for key in value:
            if is_sensitive_key(key):
                raise ValueError(f"{key!r} looks like a credential; provenance is not a keystore")
        return value

    @staticmethod
    def digest(raw_output: str) -> str:
        return hashlib.sha256(raw_output.encode("utf-8")).hexdigest()


class EvidenceReference(ResearchModel):
    """One citation, with its epistemic status attached."""

    kind: EvidenceKind
    reference_type: EvidenceReferenceType
    #: A URL, an experiment id, a paper DOI, a statistic name. Stored as
    #: text and never fetched, opened or executed by this system.
    locator: str = Field(min_length=1, max_length=512)
    summary: str = Field(min_length=1, max_length=1_000)
    #: Free-form, small, and JSON-safe.
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _model_text_is_not_a_fact(self) -> EvidenceReference:
        """A model's own sentence cannot be filed as a measurement.

        §7 of the brief: an LLM statement is not evidence by itself. The
        schema enforces the part it can - a RESEARCH_NOTE whose locator is a
        model output may be an INFERENCE or a HYPOTHESIS, never a FACT.
        """
        if self.kind is EvidenceKind.FACT and self.reference_type in {
            EvidenceReferenceType.RESEARCH_NOTE,
            EvidenceReferenceType.PUBLIC_URL,
            EvidenceReferenceType.ACADEMIC_PAPER,
        }:
            raise ValueError(
                "a FACT must cite something measured in this system "
                "(market_statistic or atlas_experiment); an external note or "
                "paper is a source_claim"
            )
        return self

    @field_validator("locator")
    @classmethod
    def _plain_locator(cls, value: str) -> str:
        if any(character in value for character in "\n\r\t"):
            raise ValueError("a locator is a single line of text")
        return value


class ResearchPeriod(ResearchModel):
    """One half-open window of history, with the role it may play.

    Roles exist to stop the test period being used while a strategy is still
    being shaped. The guard is in the service layer
    (:func:`app.research.service.period_for`), and it is a refusal, not a
    warning.
    """

    role: Literal["development", "validation", "test"]
    start: datetime
    end: datetime

    @field_validator("start", "end")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("naive datetime rejected: research periods are UTC")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _ordered(self) -> ResearchPeriod:
        if self.end <= self.start:
            raise ValueError(f"{self.role} period ends before it starts")
        return self

    def contains(self, start: datetime, end: datetime) -> bool:
        return self.start <= start and end <= self.end


class HypothesisDraft(ResearchModel):
    """A complete research hypothesis, before it is stored.

    The fields are the brief's list. Several are deliberately mandatory:
    a hypothesis with no falsification condition and no risk assumption is
    an opinion, and this system is not built to record opinions.
    """

    title: str = Field(min_length=3, max_length=200)
    statement: str = Field(min_length=10, max_length=2_000)
    rationale: str = Field(min_length=10, max_length=4_000)
    market_assumptions: tuple[str, ...] = Field(min_length=1, max_length=20)
    symbols: tuple[str, ...] = Field(min_length=1, max_length=16)
    timeframe: str
    required_features: tuple[str, ...] = Field(min_length=1, max_length=20)
    entry_logic: str = Field(min_length=5, max_length=2_000)
    exit_logic: str = Field(min_length=5, max_length=2_000)
    risk_assumptions: tuple[str, ...] = Field(min_length=1, max_length=20)
    expected_failure_conditions: tuple[str, ...] = Field(min_length=1, max_length=20)
    evidence: tuple[EvidenceReference, ...] = ()
    periods: tuple[ResearchPeriod, ...] = Field(min_length=1, max_length=3)
    author_type: AuthorType = AuthorType.HUMAN
    provenance: ModelProvenance | None = None

    @field_validator("timeframe")
    @classmethod
    def _known_timeframe(cls, value: str) -> str:
        if value not in SUPPORTED_TIMEFRAMES:
            raise ValueError(f"unsupported timeframe {value!r}")
        return value

    @field_validator("symbols")
    @classmethod
    def _unified_symbols(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for symbol in value:
            if "/" not in symbol:
                raise ValueError(f"{symbol!r} is not a unified BASE/QUOTE symbol")
        return value

    @model_validator(mode="after")
    def _roles_are_distinct_and_ordered(self) -> HypothesisDraft:
        roles = [period.role for period in self.periods]
        if len(set(roles)) != len(roles):
            raise ValueError("each research period role may appear at most once")
        order = {"development": 0, "validation": 1, "test": 2}
        ranked = sorted(self.periods, key=lambda period: order[period.role])
        for earlier, later in zip(ranked, ranked[1:], strict=False):
            if later.start < earlier.end:
                raise ValueError(
                    f"the {later.role} period starts before the {earlier.role} "
                    "period ends; research windows must not overlap"
                )
        return self

    @model_validator(mode="after")
    def _a_model_author_declares_its_model(self) -> HypothesisDraft:
        if self.author_type is AuthorType.MODEL and self.provenance is None:
            raise ValueError("a model-authored hypothesis must carry its provenance")
        return self

    def period(self, role: str) -> ResearchPeriod | None:
        for candidate in self.periods:
            if candidate.role == role:
                return candidate
        return None

    def canonical(self) -> dict[str, Any]:
        """JSON-ready, sorted, with instants as ISO-8601 UTC."""
        return _canonicalise(self.model_dump(mode="python"))

    @property
    def content_hash(self) -> str:
        """Identity of the *content*, independent of when it was stored."""
        return hashlib.sha256(
            json.dumps(self.canonical(), sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()


def _canonicalise(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, dict):
        return {key: _canonicalise(item) for key, item in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_canonicalise(item) for item in value]
    return value
