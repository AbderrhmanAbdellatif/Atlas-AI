"""Research layer: hypotheses, evidence, the LLM boundary and the lifecycle (Phase 4).

Research and simulation only. Nothing here can place an order, and the model
boundary is one-way: a research model proposes text and a JSON specification,
which the validator either accepts or refuses. No model output is ever
executed, and no model is called while a backtest runs.
"""

from app.research.hypothesis import (
    ALLOWED_TRANSITIONS,
    AuthorType,
    EvidenceKind,
    EvidenceReference,
    EvidenceReferenceType,
    HypothesisDraft,
    HypothesisStatus,
    ModelProvenance,
    ResearchPeriod,
)
from app.research.model import (
    PROMPT_TEMPLATE_VERSION,
    DeterministicResearchModel,
    ResearchContext,
    ResearchModel,
    SpecificationProposal,
    context_from_periods,
    observations_from_series,
)
from app.research.service import (
    EvaluationResult,
    PeriodGuardError,
    ProposalResult,
    ResearchBoundaryError,
    ResearchRun,
    draft_hypothesis,
    evaluate_specification,
    propose_specification,
    replay_specification,
    run_research_cycle,
    submit_specification,
)

__all__ = [
    "ALLOWED_TRANSITIONS",
    "PROMPT_TEMPLATE_VERSION",
    "AuthorType",
    "DeterministicResearchModel",
    "EvaluationResult",
    "EvidenceKind",
    "EvidenceReference",
    "EvidenceReferenceType",
    "HypothesisDraft",
    "HypothesisStatus",
    "ModelProvenance",
    "PeriodGuardError",
    "ProposalResult",
    "ResearchBoundaryError",
    "ResearchContext",
    "ResearchModel",
    "ResearchPeriod",
    "ResearchRun",
    "SpecificationProposal",
    "context_from_periods",
    "draft_hypothesis",
    "evaluate_specification",
    "observations_from_series",
    "propose_specification",
    "replay_specification",
    "run_research_cycle",
    "submit_specification",
]
