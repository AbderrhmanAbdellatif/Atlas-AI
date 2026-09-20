"""Strategy contract and deterministic benchmark strategies (Phase 3).

A strategy here is a research hypothesis, not a trading system: it returns
ENTER / EXIT / HOLD and has no access to a database, a network, an exchange
or a clock. The baselines are engineering fixtures used to verify the
framework - they are not investment recommendations.
"""

from app.strategies.base import Signal, Strategy, describe
from app.strategies.baselines import BuyAndHold, MovingAverageCrossover, NoTrade
from app.strategies.compiler import (
    COMPILER_VERSION,
    CompilationError,
    CompiledStrategy,
    compile_specification,
)
from app.strategies.spec import SPEC_SCHEMA_VERSION, StrategySpecification
from app.strategies.validator import (
    VALIDATOR_VERSION,
    IssueCode,
    SpecificationRejected,
    ValidationIssue,
    ValidationReport,
    parse_specification,
    validate_specification,
)

__all__ = [
    "COMPILER_VERSION",
    "SPEC_SCHEMA_VERSION",
    "VALIDATOR_VERSION",
    "BuyAndHold",
    "CompilationError",
    "CompiledStrategy",
    "IssueCode",
    "MovingAverageCrossover",
    "NoTrade",
    "Signal",
    "SpecificationRejected",
    "Strategy",
    "StrategySpecification",
    "ValidationIssue",
    "ValidationReport",
    "compile_specification",
    "describe",
    "parse_specification",
    "validate_specification",
]
