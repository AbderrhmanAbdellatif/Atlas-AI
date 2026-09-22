"""The specification language and its identity, and the validator's refusals.

The theme of this file is that a specification is *data*: a closed schema
whose identity is a hash of its canonical form. Most of the tests are
attempts to smuggle something else in.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.strategies.spec import (
    MAX_NODES,
    SPEC_SCHEMA_VERSION,
    StrategySpecification,
    specification_hash,
)
from app.strategies.validator import (
    VALIDATOR_VERSION,
    IssueCode,
    SpecificationRejected,
    parse_specification,
    validate_specification,
)
from tests.phase4_helpers import spec_payload, specification, threshold_payload

# --- identity -------------------------------------------------------------


def test_the_hash_is_over_the_canonical_document() -> None:
    spec = specification()
    assert spec.specification_hash == specification_hash(spec.canonical())
    assert len(spec.specification_hash) == 64


def test_two_identical_specifications_hash_the_same() -> None:
    assert specification().specification_hash == specification().specification_hash


def test_field_order_does_not_change_the_hash() -> None:
    """A model emits keys in whatever order it likes."""
    payload = spec_payload()
    shuffled = dict(reversed(list(payload.items())))
    assert (
        StrategySpecification.model_validate(shuffled).specification_hash
        == StrategySpecification.model_validate(payload).specification_hash
    )


def test_an_omitted_default_and_an_explicit_default_agree() -> None:
    explicit = spec_payload(
        entry={
            "kind": "crosses_above",
            "left": {"kind": "sma", "period": 2, "source": "close", "shift": 0},
            "right": {"kind": "sma", "period": 4, "source": "close", "shift": 0},
        }
    )
    assert (
        StrategySpecification.model_validate(explicit).specification_hash
        == specification().specification_hash
    )


def test_a_decimal_threshold_is_spelled_canonically() -> None:
    """The P3A-01 form: equal numbers, one string, so one hash."""
    first = StrategySpecification.model_validate(
        threshold_payload(
            entry={
                "kind": "compare",
                "left": {"kind": "price", "field": "close"},
                "op": "gt",
                "right": {"kind": "constant", "value": "1E+2"},
            }
        )
    )
    second = StrategySpecification.model_validate(
        threshold_payload(
            entry={
                "kind": "compare",
                "left": {"kind": "price", "field": "close"},
                "op": "gt",
                "right": {"kind": "constant", "value": "100.00"},
            }
        )
    )
    assert first.specification_hash == second.specification_hash
    assert first.canonical()["entry"]["right"]["value"] == "100"


@pytest.mark.parametrize(
    "change",
    [
        {"name": "other_name"},
        {"version": "1.0.1"},
        {"timeframe": "4h"},
        {"symbols": ["ETH/USDT"]},
        {"warmup_bars": 99},
        {"description": "different prose"},
    ],
)
def test_any_change_changes_the_hash(change: dict[str, object]) -> None:
    assert (
        StrategySpecification.model_validate(spec_payload(**change)).specification_hash
        != specification().specification_hash
    )


def test_changing_a_period_changes_the_hash() -> None:
    """Different logic, different identity - the §14 requirement."""
    other = spec_payload(
        entry={
            "kind": "crosses_above",
            "left": {"kind": "sma", "period": 3, "source": "close"},
            "right": {"kind": "sma", "period": 4, "source": "close"},
        }
    )
    assert (
        StrategySpecification.model_validate(other).specification_hash
        != specification().specification_hash
    )


def test_a_stored_document_round_trips() -> None:
    spec = specification()
    restored = StrategySpecification.from_canonical(spec.canonical())
    assert restored == spec
    assert restored.specification_hash == spec.specification_hash


def test_the_canonical_document_is_json_safe() -> None:
    import json

    payload = json.loads(specification().canonical_json())
    assert payload["schema_version"] == SPEC_SCHEMA_VERSION
    assert isinstance(payload["entry"], dict)


# --- warm-up --------------------------------------------------------------


def test_the_lookback_includes_the_crossing_bar() -> None:
    """A crossing compares two bars, so it needs one more than its windows."""
    spec = specification()
    assert spec.required_lookback == 5  # slow window 4, plus the previous bar
    assert spec.effective_warmup == 5


def test_a_declared_warm_up_below_the_requirement_is_raised_not_trusted() -> None:
    spec = specification(warmup_bars=2)
    assert spec.effective_warmup == spec.required_lookback
    report = validate_specification(spec)
    assert not report.valid
    assert [issue.code for issue in report.issues] == [IssueCode.INVALID_PARAMETER]


def test_a_shift_adds_to_the_lookback() -> None:
    spec = specification(
        entry={
            "kind": "compare",
            "left": {"kind": "sma", "period": 3, "shift": 5},
            "op": "gt",
            "right": {"kind": "constant", "value": "1"},
        },
        exit={"kind": "never"},
    )
    assert spec.required_lookback == 8


# --- the validator's refusals --------------------------------------------


def test_a_valid_document_is_accepted_with_its_versions() -> None:
    report = parse_specification(spec_payload())
    assert report.valid
    assert report.validator_version == VALIDATOR_VERSION
    assert report.specification is not None
    assert report.issues == ()
    assert report.node_count > 0 and report.depth > 0


@pytest.mark.parametrize(
    "payload,code",
    [
        ({"name": "x"}, IssueCode.MALFORMED_EXPRESSION),
        (spec_payload(command="rm -rf /"), IssueCode.UNKNOWN_FIELD),
        (spec_payload(entry={"kind": "sma", "period": 5}), IssueCode.MALFORMED_EXPRESSION),
        (spec_payload(timeframe="1M"), IssueCode.UNSUPPORTED_TIMEFRAME),
        (spec_payload(name="Bad Name!"), IssueCode.INVALID_PARAMETER),
        (spec_payload(symbols=[]), IssueCode.INVALID_PARAMETER),
        (spec_payload(symbols=["BTCUSDT"]), IssueCode.INVALID_PARAMETER),
        (spec_payload(schema_version="2.0"), IssueCode.UNSUPPORTED_SCHEMA_VERSION),
        (spec_payload(version="one"), IssueCode.INVALID_PARAMETER),
    ],
)
def test_bad_documents_are_refused_with_a_structured_reason(
    payload: dict[str, object], code: IssueCode
) -> None:
    report = parse_specification(payload)
    assert not report.valid
    assert code in {issue.code for issue in report.issues}, report.as_dict()
    assert all(issue.path for issue in report.issues)
    assert report.specification is None


@pytest.mark.parametrize(
    "entry",
    [
        {"kind": "eval", "code": "__import__('os').system('id')"},
        {"kind": "python", "expression": "close > 1"},
        {"kind": "compare", "left": {"kind": "shell", "cmd": "ls"}, "op": "gt",
         "right": {"kind": "constant", "value": "1"}},
        {"kind": "compare", "left": {"kind": "price", "field": "close"}, "op": "exec",
         "right": {"kind": "constant", "value": "1"}},
        {"kind": "compare", "left": {"kind": "price", "field": "os.system"}, "op": "gt",
         "right": {"kind": "constant", "value": "1"}},
    ],
)
def test_anything_resembling_code_is_not_expressible(entry: dict[str, object]) -> None:
    """There is no node type that carries an expression, a command or a path."""
    report = parse_specification(spec_payload(entry=entry))
    assert not report.valid
    assert report.specification is None


def test_a_negative_shift_cannot_be_written() -> None:
    """The only way to ask for the future, and the schema refuses it."""
    report = parse_specification(
        spec_payload(
            entry={
                "kind": "compare",
                "left": {"kind": "price", "field": "close", "shift": -1},
                "op": "gt",
                "right": {"kind": "constant", "value": "1"},
            }
        )
    )
    assert not report.valid
    assert IssueCode.INVALID_PARAMETER in {issue.code for issue in report.issues}


def test_an_entry_that_can_never_fire_is_refused() -> None:
    report = parse_specification(spec_payload(entry={"kind": "never"}))
    assert not report.valid
    assert IssueCode.AMBIGUOUS_TIMING in {issue.code for issue in report.issues}


def test_a_series_cannot_cross_itself() -> None:
    report = parse_specification(
        spec_payload(
            entry={
                "kind": "crosses_above",
                "left": {"kind": "sma", "period": 4},
                "right": {"kind": "sma", "period": 4},
            }
        )
    )
    assert not report.valid
    assert IssueCode.AMBIGUOUS_TIMING in {issue.code for issue in report.issues}


def test_comparing_two_constants_is_refused() -> None:
    report = parse_specification(
        spec_payload(
            entry={
                "kind": "compare",
                "left": {"kind": "constant", "value": "1"},
                "op": "gt",
                "right": {"kind": "constant", "value": "2"},
            }
        )
    )
    assert not report.valid
    assert IssueCode.MALFORMED_EXPRESSION in {issue.code for issue in report.issues}


def test_a_non_finite_constant_is_refused() -> None:
    for value in ("NaN", "Infinity"):
        report = parse_specification(
            spec_payload(
                entry={
                    "kind": "compare",
                    "left": {"kind": "price", "field": "close"},
                    "op": "gt",
                    "right": {"kind": "constant", "value": value},
                }
            )
        )
        assert not report.valid


def test_an_absurd_period_is_refused() -> None:
    report = parse_specification(
        spec_payload(
            entry={
                "kind": "compare",
                "left": {"kind": "sma", "period": 10_000_000},
                "op": "gt",
                "right": {"kind": "constant", "value": "1"},
            }
        )
    )
    assert not report.valid
    assert IssueCode.INVALID_PARAMETER in {issue.code for issue in report.issues}


def test_a_deeply_nested_document_is_refused() -> None:
    node: dict[str, object] = {
        "kind": "compare",
        "left": {"kind": "price", "field": "close"},
        "op": "gt",
        "right": {"kind": "constant", "value": "1"},
    }
    for _ in range(12):
        node = {"kind": "not", "operands": [node]}
    report = parse_specification(spec_payload(entry=node))
    assert not report.valid
    assert IssueCode.TOO_COMPLEX in {issue.code for issue in report.issues}


def test_a_huge_flat_document_is_refused() -> None:
    leaf = {
        "kind": "compare",
        "left": {"kind": "price", "field": "close"},
        "op": "gt",
        "right": {"kind": "constant", "value": "1"},
    }
    report = parse_specification(
        spec_payload(entry={"kind": "any", "operands": [leaf] * (MAX_NODES // 2)})
    )
    assert not report.valid
    assert IssueCode.TOO_COMPLEX in {issue.code for issue in report.issues}


def test_a_report_can_be_stored_and_read() -> None:
    report = parse_specification(spec_payload(command="whoami"))
    payload = report.as_dict()
    assert payload["valid"] is False
    assert payload["issues"][0]["code"] == IssueCode.UNKNOWN_FIELD.value
    assert payload["validator_version"] == VALIDATOR_VERSION


def test_demanding_a_refused_specification_raises() -> None:
    report = parse_specification({"nonsense": True})
    with pytest.raises(SpecificationRejected):
        report.raise_if_invalid()


def test_the_error_detail_does_not_echo_the_offending_value() -> None:
    """A hostile payload must not get its text into a log through an error.

    The value here is rejected by the name pattern; what matters is that the
    structured issue names the *field*, not the content.
    """
    secret = "SK-LIVE-0000000000000000-Bearer"
    report = parse_specification(spec_payload(name=secret))
    assert not report.valid
    assert all(secret not in issue.detail for issue in report.issues)
    assert {issue.path for issue in report.issues} == {"name"}


def test_a_non_dict_payload_is_refused() -> None:
    report = parse_specification(["not", "a", "document"])  # type: ignore[arg-type]
    assert not report.valid
    assert report.issues[0].code is IssueCode.MALFORMED_EXPRESSION


def test_a_specification_is_immutable() -> None:
    spec = specification()
    with pytest.raises(ValidationError):  # frozen models raise on assignment
        spec.name = "other"  # type: ignore[misc]


def test_a_boolean_operator_needs_the_right_arity() -> None:
    leaf = {
        "kind": "compare",
        "left": {"kind": "price", "field": "close"},
        "op": "gt",
        "right": {"kind": "constant", "value": "1"},
    }
    assert not parse_specification(spec_payload(entry={"kind": "all", "operands": [leaf]})).valid
    assert not parse_specification(
        spec_payload(entry={"kind": "not", "operands": [leaf, leaf]})
    ).valid
    assert parse_specification(
        spec_payload(entry={"kind": "all", "operands": [leaf, leaf]})
    ).valid


def test_stdev_needs_two_bars() -> None:
    report = parse_specification(
        spec_payload(
            entry={
                "kind": "compare",
                "left": {"kind": "stdev", "period": 1},
                "op": "gt",
                "right": {"kind": "constant", "value": "1"},
            }
        )
    )
    assert not report.valid


def test_a_constant_keeps_its_exact_value() -> None:
    spec = StrategySpecification.model_validate(
        threshold_payload(
            entry={
                "kind": "compare",
                "left": {"kind": "price", "field": "close"},
                "op": "gt",
                "right": {"kind": "constant", "value": "105.000000000000000001"},
            }
        )
    )
    assert spec.entry.right.value == Decimal("105.000000000000000001")  # type: ignore[union-attr]
    assert spec.canonical()["entry"]["right"]["value"] == "105.000000000000000001"
