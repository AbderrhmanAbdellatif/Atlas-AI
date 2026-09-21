"""The gate between anything a model produced and the simulator.

The specification schema already refuses most of what could go wrong - an
unknown field, a string where a number belongs, an operator that does not
exist. This layer exists for the rest: the things that parse cleanly and are
still not a runnable, honest research question.

Everything it reports is **structured**: a stable code, the path inside the
document, and a human sentence. A validation failure has to be auditable
years later, and "ValidationError: 3 validation errors for
StrategySpecification" is not an audit trail.

Two rules about where this sits:

* Nothing may reach the compiler without passing through
  :func:`validate_specification`. The service layer calls it; the compiler
  calls it again rather than trusting its caller.
* It is a *validator*, not a sanitiser. It never edits a specification to
  make it acceptable - a repaired hypothesis is a different hypothesis, and
  silently substituting one for the other is how a research record starts
  lying.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pydantic import ValidationError

from app.collectors.timeframes import SUPPORTED_TIMEFRAMES
from app.strategies.spec import (
    MAX_DEPTH,
    MAX_NODES,
    SPEC_SCHEMA_VERSION,
    BooleanOp,
    Comparison,
    Constant,
    Cross,
    StrategySpecification,
    Window,
)

#: Bumped whenever a rule here changes. Stored on every specification record,
#: because "this passed validation" only means something alongside *which*
#: validator said so.
VALIDATOR_VERSION = "1.0.0"


class IssueCode(StrEnum):
    """Stable, greppable reasons. Safe to store and to show."""

    SCHEMA_INVALID = "schema_invalid"
    UNKNOWN_FIELD = "unknown_field"
    UNSUPPORTED_INDICATOR = "unsupported_indicator"
    INVALID_PARAMETER = "invalid_parameter"
    IMPOSSIBLE_LOOKBACK = "impossible_lookback"
    UNSUPPORTED_TIMEFRAME = "unsupported_timeframe"
    FUTURE_DATA = "future_data"
    AMBIGUOUS_TIMING = "ambiguous_timing"
    MALFORMED_EXPRESSION = "malformed_expression"
    ARBITRARY_CODE = "arbitrary_code"
    TOO_COMPLEX = "too_complex"
    UNSUPPORTED_SCHEMA_VERSION = "unsupported_schema_version"


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """One reason a specification was refused."""

    code: IssueCode
    path: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code.value, "path": self.path, "detail": self.detail}


@dataclass(frozen=True, slots=True)
class ValidationReport:
    """The verdict, with everything needed to act on it."""

    valid: bool
    validator_version: str
    issues: tuple[ValidationIssue, ...] = ()
    specification: StrategySpecification | None = None
    #: What the rules need before the first decision, for the record.
    required_lookback: int = 0
    effective_warmup: int = 0
    node_count: int = 0
    depth: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "validator_version": self.validator_version,
            "issues": [issue.as_dict() for issue in self.issues],
            "required_lookback": self.required_lookback,
            "effective_warmup": self.effective_warmup,
            "node_count": self.node_count,
            "depth": self.depth,
        }

    def raise_if_invalid(self) -> StrategySpecification:
        if not self.valid or self.specification is None:
            raise SpecificationRejected(self)
        return self.specification


class SpecificationRejected(ValueError):
    """Raised when a caller demands a specification the validator refused."""

    def __init__(self, report: ValidationReport) -> None:
        reasons = ", ".join(f"{issue.code}@{issue.path}" for issue in report.issues)
        super().__init__(f"specification rejected: {reasons or 'no reason recorded'}")
        self.report = report


#: Pydantic error types that mean "the document had a field we do not know".
_UNKNOWN_FIELD_ERRORS = {"extra_forbidden"}
#: ... and the ones that mean "this is not the shape of a rule at all".
_SHAPE_ERRORS = {
    "union_tag_invalid",
    "union_tag_not_found",
    "model_type",
    "missing",
    "literal_error",
}

#: One fixed sentence per issue code. Nothing from the rejected document
#: reaches a report, a stored row or a log.
#:
#: The previous version reused Pydantic's ``msg``, which quotes the offending
#: value ("unsupported timeframe 'QA_RAW_HOSTILE'"), and built the ``path``
#: from Pydantic's ``loc``, whose last element for an unknown field *is* the
#: hostile key. So a rejected payload wrote its own text into
#: ``validation_issues`` and into the JSON logs (defect P4-01). A refusal
#: must say what was wrong, not repeat what was sent.
_SAFE_DETAIL: dict[IssueCode, str] = {
    IssueCode.SCHEMA_INVALID: (
        "the value at this location does not satisfy the schema; the rejected "
        "value is not repeated here"
    ),
    IssueCode.UNKNOWN_FIELD: (
        "an unknown field was present at this location; the closed schema "
        "accepts only declared fields"
    ),
    IssueCode.UNSUPPORTED_INDICATOR: "the indicator at this location is not supported",
    IssueCode.INVALID_PARAMETER: (
        "the parameter at this location is outside its documented domain"
    ),
    IssueCode.IMPOSSIBLE_LOOKBACK: "the rules require no data at all",
    IssueCode.UNSUPPORTED_TIMEFRAME: (
        "the timeframe is not one this project supports; the rejected value is "
        "not repeated here"
    ),
    IssueCode.FUTURE_DATA: "this operand would read data later than the current bar",
    IssueCode.AMBIGUOUS_TIMING: "this rule cannot be placed on the execution timeline",
    IssueCode.MALFORMED_EXPRESSION: (
        "this node is not a rule of the specification language"
    ),
    IssueCode.ARBITRARY_CODE: "executable content is not expressible in this schema",
    IssueCode.TOO_COMPLEX: "the document exceeds a documented complexity limit",
    IssueCode.UNSUPPORTED_SCHEMA_VERSION: (
        "the declared schema version is not the one this validator reads; the "
        "declared value is not repeated here"
    ),
}

#: Every field name the schema declares, plus the structural keys. A path
#: segment outside this set is replaced rather than echoed, so an unknown
#: field's own name never leaves the parser.
_KNOWN_SEGMENTS: frozenset[str] = frozenset(
    {
        "schema_version",
        "name",
        "version",
        "timeframe",
        "symbols",
        "entry",
        "exit",
        "warmup_bars",
        "position_sizing",
        "description",
        "kind",
        "left",
        "right",
        "op",
        "operands",
        "field",
        "shift",
        "period",
        "source",
        "value",
        # Pydantic adds the chosen union member's class name to a location
        # inside a discriminated union; those are ours, not the payload's.
        "PriceSource",
        "Constant",
        "Window",
        "Comparison",
        "Cross",
        "BooleanOp",
        "AlwaysFalse",
        "function-after",
        "literal",
    }
)

#: What an unknown segment becomes.
_REDACTED_SEGMENT = "<unknown>"


def _safe_segment(part: Any) -> str:
    """One path element, or a placeholder if it came from the payload."""
    if isinstance(part, int):
        return str(part)
    text = str(part)
    return text if text in _KNOWN_SEGMENTS else _REDACTED_SEGMENT


def _path_of(location: tuple[Any, ...]) -> str:
    """A location built only from names this schema declares.

    Indices are kept (they are positions, not content); anything else is
    replaced, because for an unknown field Pydantic's last path element is
    the attacker-supplied key itself.
    """
    return "/".join(_safe_segment(part) for part in location) or "<root>"


def _classify(error: dict[str, Any]) -> IssueCode:
    """Map one Pydantic error to a stable, storable reason.

    The mapping is coarse on purpose: a reviewer needs "which *kind* of
    thing was wrong", and the exact Pydantic error type is an implementation
    detail that would change under us.
    """
    kind = str(error.get("type", ""))
    path = _path_of(error.get("loc", ()))
    if kind in _UNKNOWN_FIELD_ERRORS:
        return IssueCode.UNKNOWN_FIELD
    if kind in _SHAPE_ERRORS:
        return IssueCode.MALFORMED_EXPRESSION
    # A field validator raising ValueError arrives as "value_error"; the
    # timeframe's is worth naming precisely, since it is a documented domain
    # limit rather than a typo.
    if kind == "value_error" and path == "timeframe":
        return IssueCode.UNSUPPORTED_TIMEFRAME
    if kind == "value_error":
        return IssueCode.INVALID_PARAMETER
    if any(
        marker in kind
        for marker in ("greater_than", "less_than", "too_short", "too_long", "decimal")
    ):
        return IssueCode.INVALID_PARAMETER
    if kind in {"string_pattern_mismatch", "int_parsing", "int_type"}:
        return IssueCode.INVALID_PARAMETER
    return IssueCode.SCHEMA_INVALID


def safe_detail(code: IssueCode) -> str:
    """The fixed sentence for a code. Never derived from the payload."""
    return _SAFE_DETAIL[code]


def _issue_from(error: dict[str, Any]) -> ValidationIssue:
    """One structured issue, built without reading the rejected value."""
    code = _classify(error)
    return ValidationIssue(code=code, path=_path_of(error.get("loc", ())), detail=safe_detail(code))


def _walk(node: Any, depth: int = 1) -> tuple[int, int]:
    """Count nodes and measure depth, so complexity limits are checkable."""
    if isinstance(node, BooleanOp):
        counts = [_walk(operand, depth + 1) for operand in node.operands]
        return 1 + sum(count for count, _ in counts), max(deep for _, deep in counts)
    if isinstance(node, (Comparison, Cross)):
        return 3, depth + 1
    return 1, depth


def parse_specification(payload: dict[str, Any]) -> ValidationReport:
    """Parse an untrusted document into a specification, or explain why not.

    Takes a plain ``dict`` - what a model, an HTTP body or a stored row
    gives you - never a constructed object, because the point is to test the
    parsing boundary rather than to assume it was crossed safely.
    """
    if not isinstance(payload, dict):
        return ValidationReport(
            valid=False,
            validator_version=VALIDATOR_VERSION,
            issues=(
                ValidationIssue(
                    code=IssueCode.MALFORMED_EXPRESSION,
                    path="<root>",
                    # The *type* is safe to name; the value is not.
                    detail=(
                        safe_detail(IssueCode.MALFORMED_EXPRESSION)
                        + f" (expected an object, got {type(payload).__name__})"
                    ),
                ),
            ),
        )

    declared = payload.get("schema_version", SPEC_SCHEMA_VERSION)
    if declared != SPEC_SCHEMA_VERSION:
        return ValidationReport(
            valid=False,
            validator_version=VALIDATOR_VERSION,
            issues=(
                ValidationIssue(
                    code=IssueCode.UNSUPPORTED_SCHEMA_VERSION,
                    path="schema_version",
                    # The expected version is ours and safe to name; the
                    # declared one came from the payload and is not repeated.
                    detail=(
                        safe_detail(IssueCode.UNSUPPORTED_SCHEMA_VERSION)
                        + f" (expected {SPEC_SCHEMA_VERSION})"
                    ),
                ),
            ),
        )

    try:
        specification = StrategySpecification.model_validate(payload)
    except ValidationError as exc:
        issues = tuple(_issue_from(error) for error in exc.errors())
        return ValidationReport(
            valid=False, validator_version=VALIDATOR_VERSION, issues=issues
        )

    return validate_specification(specification)


def validate_specification(specification: StrategySpecification) -> ValidationReport:
    """The semantic rules, on an already-parsed specification."""
    issues: list[ValidationIssue] = []

    if specification.timeframe not in SUPPORTED_TIMEFRAMES:  # pragma: no cover
        issues.append(
            ValidationIssue(
                code=IssueCode.UNSUPPORTED_TIMEFRAME,
                path="timeframe",
                detail=safe_detail(IssueCode.UNSUPPORTED_TIMEFRAME),
            )
        )

    entry_nodes, entry_depth = _walk(specification.entry)
    exit_nodes, exit_depth = _walk(specification.exit)
    node_count = entry_nodes + exit_nodes
    depth = max(entry_depth, exit_depth)

    if node_count > MAX_NODES:
        issues.append(
            ValidationIssue(
                code=IssueCode.TOO_COMPLEX,
                path="<root>",
                detail=f"{node_count} nodes exceeds the limit of {MAX_NODES}",
            )
        )
    if depth > MAX_DEPTH:
        issues.append(
            ValidationIssue(
                code=IssueCode.TOO_COMPLEX,
                path="<root>",
                detail=f"nesting depth {depth} exceeds the limit of {MAX_DEPTH}",
            )
        )

    # An entry rule that can never fire is not a hypothesis; it is a typo
    # that would otherwise be reported as "no trades, not supported".
    if specification.entry.kind == "never":
        issues.append(
            ValidationIssue(
                code=IssueCode.AMBIGUOUS_TIMING,
                path="entry",
                detail="an entry rule of 'never' can never open a position",
            )
        )

    lookback = specification.required_lookback
    if lookback <= 0:  # pragma: no cover - every condition needs a bar
        issues.append(
            ValidationIssue(
                code=IssueCode.IMPOSSIBLE_LOOKBACK,
                path="<root>",
                detail="the rules require no data at all",
            )
        )
    if specification.warmup_bars is not None and specification.warmup_bars < lookback:
        # Not fatal - the engine takes the maximum - but the record must say
        # the declaration was wrong rather than quietly disagreeing with it.
        issues.append(
            ValidationIssue(
                code=IssueCode.INVALID_PARAMETER,
                path="warmup_bars",
                detail=(
                    f"declared warm-up {specification.warmup_bars} is below the "
                    f"{lookback} bars the rules need; the engine will use "
                    f"{specification.effective_warmup}"
                ),
            )
        )

    issues.extend(_operand_issues(specification))

    return ValidationReport(
        valid=not issues,
        validator_version=VALIDATOR_VERSION,
        issues=tuple(issues),
        specification=specification if not issues else None,
        required_lookback=lookback,
        effective_warmup=specification.effective_warmup,
        node_count=node_count,
        depth=depth,
    )


def _operand_issues(specification: StrategySpecification) -> list[ValidationIssue]:
    """Per-node checks the schema cannot express."""
    issues: list[ValidationIssue] = []

    def visit(node: Any, path: str) -> None:
        if isinstance(node, BooleanOp):
            for index, operand in enumerate(node.operands):
                visit(operand, f"{path}/operands/{index}")
            return
        if isinstance(node, (Comparison, Cross)):
            visit_operand(node.left, f"{path}/left")
            visit_operand(node.right, f"{path}/right")
            if isinstance(node, Cross) and _same_operand(node.left, node.right):
                issues.append(
                    ValidationIssue(
                        code=IssueCode.AMBIGUOUS_TIMING,
                        path=path,
                        detail="a series cannot cross itself",
                    )
                )
            if isinstance(node, Comparison) and _constant_pair(node.left, node.right):
                issues.append(
                    ValidationIssue(
                        code=IssueCode.MALFORMED_EXPRESSION,
                        path=path,
                        detail="comparing two constants does not depend on the market",
                    )
                )

    def visit_operand(node: Any, path: str) -> None:
        if isinstance(node, Window) and node.kind in {"highest", "lowest"} and node.period == 1:
            issues.append(
                ValidationIssue(
                    code=IssueCode.INVALID_PARAMETER,
                    path=path,
                    detail=(
                    safe_detail(IssueCode.INVALID_PARAMETER)
                    + ": a one-bar highest/lowest is just that bar's value"
                ),
                )
            )
        if isinstance(node, Constant) and not node.value.is_finite():  # pragma: no cover
            issues.append(
                ValidationIssue(
                    code=IssueCode.INVALID_PARAMETER,
                    path=path,
                    detail="a constant must be finite",
                )
            )

    visit(specification.entry, "entry")
    visit(specification.exit, "exit")
    return issues


def _same_operand(left: Any, right: Any) -> bool:
    return left == right


def _constant_pair(left: Any, right: Any) -> bool:
    return isinstance(left, Constant) and isinstance(right, Constant)


@dataclass(frozen=True, slots=True)
class RejectedPayload:
    """A refused document, kept for the audit trail.

    The payload itself is stored as received. It is data under review, never
    something to execute, and discarding it would leave "the model produced
    something invalid" with no way to see what.
    """

    payload: dict[str, Any]
    report: ValidationReport
    issues: tuple[ValidationIssue, ...] = field(default=())
