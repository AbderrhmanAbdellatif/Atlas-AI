"""Regressions for the seven Phase 4 findings, P4-01 through P4-07.

One group per defect, named after it. Each asserts the property the defect
broke rather than the example that exposed it, and several assert the
*shape* of the fix - that a refusal happens before anything is written, that
a log carries a marker instead of a value - because that is what stops the
defect coming back in a different disguise.

The PostgreSQL halves (the composite foreign keys at the server, the
half-open boundary against real candles) are in
``tests/integration/test_research_postgres.py``.
"""

from __future__ import annotations

import io
import json
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.backtest.bars import BarHistory, PositionView
from app.backtest.config import BacktestConfig
from app.config import Settings
from app.database.models import (
    Experiment,
    HypothesisEvaluation,
    ResearchVerdict,
    SpecificationRecord,
)
from app.observability import configure_logging
from app.research import repository
from app.research.hypothesis import AuthorType, HypothesisStatus, ResearchPeriod
from app.research.model import DeterministicResearchModel, ResearchContext
from app.research.repository import OrphanReferenceError
from app.research.service import (
    LifecycleError,
    SpecificationIdentityError,
    evaluate_specification,
    query_bounds,
    run_research_cycle,
    submit_specification,
)
from app.strategies.base import Signal
from app.strategies.compiler import UNAVAILABLE, compile_specification
from app.strategies.spec import StrategySpecification
from app.strategies.validator import IssueCode, parse_specification, safe_detail
from tests.phase3_helpers import EXCHANGE, NOW, PRICES, START, SYMBOL, TIMEFRAME, bars, seed_candles
from tests.phase4_helpers import (
    DEVELOPMENT,
    PERIODS,
    hypothesis_draft,
    spec_payload,
    threshold_payload,
)

#: A value a hostile payload could carry. Nothing about it is special to the
#: implementation - the fix is "never echo the payload", not "filter this".
HOSTILE = "P4_HOSTILE_VALUE_a1b2c3"

CONFIG = BacktestConfig(
    initial_capital=Decimal(1000),
    fee_bps=Decimal(10),
    slippage_bps=Decimal(5),
    min_order_quote=Decimal(1),
)
FLAT = PositionView.flat()


def context() -> ResearchContext:
    from app.research.model import context_from_periods

    return context_from_periods([SYMBOL], TIMEFRAME, PERIODS, observations={"bars": len(PRICES)})


# --- P4-01: a refusal never repeats what was refused ---------------------


@pytest.mark.parametrize(
    "payload",
    [
        {"timeframe": HOSTILE},
        {"schema_version": HOSTILE},
        {"symbols": [HOSTILE]},
        {"name": HOSTILE.upper()},
        {"version": HOSTILE},
        {HOSTILE: "x"},
        {"entry": {"kind": HOSTILE}},
        {"entry": {"kind": "compare", "left": {"kind": HOSTILE}, "op": "gt",
                   "right": {"kind": "constant", "value": "1"}}},
        {"entry": {"kind": "compare", "left": {"kind": "price", "field": HOSTILE},
                   "op": "gt", "right": {"kind": "constant", "value": "1"}}},
        {"entry": {"kind": "compare", "left": {"kind": "price"}, "op": "gt",
                   "right": {"kind": "constant", "value": HOSTILE}}},
        {"description": "ok", "warmup_bars": HOSTILE},
    ],
)
def test_p4_01_a_rejection_report_never_echoes_the_payload(
    payload: dict[str, object]
) -> None:
    report = parse_specification(spec_payload(**payload))
    assert not report.valid
    serialised = json.dumps(report.as_dict())
    assert HOSTILE not in serialised
    assert HOSTILE.upper() not in serialised
    # And it still says something useful.
    assert report.issues and all(issue.code and issue.path for issue in report.issues)


def test_p4_01_an_unknown_field_name_is_not_used_as_a_path() -> None:
    """Pydantic's location for an extra field *is* the attacker's key."""
    report = parse_specification(spec_payload(**{HOSTILE: "x"}))
    assert not report.valid
    paths = {issue.path for issue in report.issues}
    assert HOSTILE not in " ".join(paths)
    assert any(path.endswith("<unknown>") for path in paths), paths


def test_p4_01_a_nested_unknown_field_keeps_the_known_prefix() -> None:
    payload = spec_payload()
    payload["entry"]["left"][HOSTILE] = "x"  # type: ignore[index]
    report = parse_specification(payload)
    assert not report.valid
    assert HOSTILE not in json.dumps(report.as_dict())
    # The prefix locates the node; the offending key is replaced. Pydantic
    # also names the union member it tried (``Comparison``, ``PriceSource``),
    # which is ours and safe.
    paths = [issue.path for issue in report.issues]
    assert any(path.startswith("entry") and path.endswith("<unknown>") for path in paths), paths


def test_p4_01_every_issue_code_has_a_fixed_safe_detail() -> None:
    for code in IssueCode:
        detail = safe_detail(code)
        assert detail and detail == safe_detail(code)


def test_p4_01_the_stored_issues_carry_no_payload_text(db_session: Session) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    result = submit_specification(db_session, spec_payload(timeframe=HOSTILE), stored)
    db_session.commit()

    record = db_session.get(SpecificationRecord, result.stored.row_id)
    assert record is not None and record.status == "rejected"
    assert HOSTILE not in json.dumps(record.validation_issues)
    # The document itself is kept - that is the audit column the contract
    # allows - so the refusal remains reviewable.
    assert record.document["timeframe"] == HOSTILE


def test_p4_01_the_json_log_carries_a_marker_not_the_value(
    db_session: Session,
) -> None:
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    try:
        stored = repository.record_hypothesis(db_session, hypothesis_draft())
        submit_specification(db_session, spec_payload(timeframe=HOSTILE), stored)
        output = stream.getvalue()
    finally:
        configure_logging(Settings(_env_file=None, log_format="console"), force=True)

    assert "specification_recorded" in output
    assert HOSTILE not in output
    assert '"timeframe": "unvalidated"' in output or '"timeframe":"unvalidated"' in output


def test_p4_01_an_accepted_specification_still_logs_its_real_timeframe(
    db_session: Session,
) -> None:
    """The marker is for refusals only; a validated value is safe to log."""
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    try:
        stored = repository.record_hypothesis(db_session, hypothesis_draft())
        submit_specification(db_session, spec_payload(), stored)
        output = stream.getvalue()
    finally:
        configure_logging(Settings(_env_file=None, log_format="console"), force=True)

    assert '"timeframe": "1h"' in output or '"timeframe":"1h"' in output


# --- P4-02: [start, end) --------------------------------------------------


def test_p4_02_the_query_bound_drops_one_interval() -> None:
    start, end = query_bounds(START, START + timedelta(hours=12), "1h")
    assert start == START
    assert end == START + timedelta(hours=11)


@pytest.mark.parametrize("timeframe,hours", [("1h", 1), ("4h", 4), ("1d", 24)])
def test_p4_02_the_conversion_uses_the_timeframe(timeframe: str, hours: int) -> None:
    _, end = query_bounds(START, START + timedelta(days=10), timeframe)
    assert end == START + timedelta(days=10) - timedelta(hours=hours)


def test_p4_02_an_open_ended_window_is_left_open() -> None:
    assert query_bounds(START, None, "1h") == (START, None)


def test_p4_02_a_development_run_excludes_the_validation_boundary_candle(
    db_session: Session,
) -> None:
    """The candle opening at the development end belongs to validation."""
    seed_candles(db_session)
    draft = hypothesis_draft()
    stored = repository.record_hypothesis(db_session, draft)
    proposal = submit_specification(db_session, spec_payload(), stored)

    result = evaluate_specification(
        db_session,
        draft=draft,
        stored_hypothesis=stored,
        stored_specification=proposal.stored,
        split_role="development",
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )
    db_session.commit()

    experiment = db_session.execute(
        select(Experiment).where(Experiment.experiment_id == result.experiment_id)
    ).scalar_one()
    assert experiment.period_end is not None
    assert experiment.period_end <= DEVELOPMENT.end
    # The evaluation row keeps the declared, half-open window.
    evaluation = repository.evaluations_of(db_session, stored.hypothesis_id)[0]
    assert evaluation.period_end == DEVELOPMENT.end


@pytest.mark.parametrize("role", ["development", "validation"])
def test_p4_02_every_role_stops_before_the_next_ones_first_candle(
    db_session: Session, role: str
) -> None:
    seed_candles(db_session)
    draft = hypothesis_draft()
    stored = repository.record_hypothesis(db_session, draft)
    # A one-bar rule, so even the short validation window has enough bars to
    # produce a dataset: the property under test is the boundary, not warm-up.
    proposal = submit_specification(
        db_session,
        spec_payload(
            name="close_above_one",
            entry={
                "kind": "compare",
                "left": {"kind": "price", "field": "close"},
                "op": "gt",
                "right": {"kind": "constant", "value": "1"},
            },
            exit={"kind": "never"},
        ),
        stored,
    )

    result = evaluate_specification(
        db_session,
        draft=draft,
        stored_hypothesis=stored,
        stored_specification=proposal.stored,
        split_role=role,
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )
    db_session.commit()

    window = draft.period(role)
    assert window is not None
    experiment = db_session.execute(
        select(Experiment).where(Experiment.experiment_id == result.experiment_id)
    ).scalar_one()
    assert experiment.period_end is not None and experiment.period_end <= window.end


# --- P4-03: one source of truth for the rules ----------------------------


def test_p4_03_a_supplied_specification_must_match_the_stored_one(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    draft = hypothesis_draft()
    stored = repository.record_hypothesis(db_session, draft)
    proposal = submit_specification(db_session, spec_payload(), stored)

    other = parse_specification(
        spec_payload(
            entry={
                "kind": "crosses_above",
                "left": {"kind": "sma", "period": 3},
                "right": {"kind": "sma", "period": 9},
            }
        )
    ).raise_if_invalid()

    with pytest.raises(SpecificationIdentityError, match="not the accepted stored one"):
        evaluate_specification(
            db_session,
            draft=draft,
            stored_hypothesis=stored,
            stored_specification=proposal.stored,
            specification=other,
            split_role="development",
            exchange=EXCHANGE,
            config=CONFIG,
            now=NOW,
        )
    # Nothing was recorded: the refusal happens before compilation.
    assert db_session.execute(select(Experiment)).scalars().all() == []
    assert repository.evaluations_of(db_session, stored.hypothesis_id) == []


def test_p4_03_a_rejected_record_cannot_be_evaluated(db_session: Session) -> None:
    seed_candles(db_session)
    draft = hypothesis_draft()
    stored = repository.record_hypothesis(db_session, draft)
    accepted = submit_specification(db_session, spec_payload(), stored)
    rejected = submit_specification(db_session, {"name": "broken"}, stored)

    with pytest.raises(SpecificationIdentityError, match="rejected"):
        evaluate_specification(
            db_session,
            draft=draft,
            stored_hypothesis=stored,
            stored_specification=rejected.stored,
            specification=accepted.specification,
            split_role="development",
            exchange=EXCHANGE,
            config=CONFIG,
            now=NOW,
        )


def test_p4_03_a_specification_of_another_hypothesis_is_refused(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    draft = hypothesis_draft()
    first = repository.record_hypothesis(db_session, draft)
    second = repository.record_hypothesis(db_session, hypothesis_draft(title="Another study"))
    proposal = submit_specification(db_session, spec_payload(), first)

    with pytest.raises(SpecificationIdentityError, match="different hypothesis"):
        evaluate_specification(
            db_session,
            draft=draft,
            stored_hypothesis=second,
            stored_specification=proposal.stored,
            split_role="development",
            exchange=EXCHANGE,
            config=CONFIG,
            now=NOW,
        )


def test_p4_03_the_recorded_hash_is_the_hash_that_ran(db_session: Session) -> None:
    seed_candles(db_session)
    draft = hypothesis_draft()
    stored = repository.record_hypothesis(db_session, draft)
    proposal = submit_specification(db_session, spec_payload(), stored)
    assert proposal.specification is not None

    result = evaluate_specification(
        db_session,
        draft=draft,
        stored_hypothesis=stored,
        stored_specification=proposal.stored,
        split_role="development",
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )
    db_session.commit()

    evaluation = repository.evaluations_of(db_session, stored.hypothesis_id)[0]
    experiment = db_session.execute(
        select(Experiment).where(Experiment.experiment_id == result.experiment_id)
    ).scalar_one()
    executed = experiment.strategy_parameters["specification_hash"]
    assert evaluation.specification_hash == executed == proposal.stored.specification_hash


def test_p4_03_a_status_transition_does_not_break_ownership(db_session: Session) -> None:
    """A version bump that only changes status must still evaluate."""
    seed_candles(db_session)
    draft = hypothesis_draft()
    stored = repository.record_hypothesis(db_session, draft)
    proposal = submit_specification(db_session, spec_payload(), stored)
    validated = repository.transition_hypothesis(
        db_session, stored.hypothesis_id, to=HypothesisStatus.VALIDATED, reason="reviewed"
    )

    result = evaluate_specification(
        db_session,
        draft=draft,
        stored_hypothesis=validated,
        stored_specification=proposal.stored,
        split_role="development",
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )
    db_session.commit()
    assert result.hypothesis_version == validated.version


# --- P4-04: the test window is not for a brand-new rule ------------------


def test_p4_04_a_cycle_cannot_evaluate_on_the_test_window(db_session: Session) -> None:
    seed_candles(db_session)
    with pytest.raises(LifecycleError, match="may not evaluate on the test window"):
        run_research_cycle(
            db_session,
            DeterministicResearchModel(fast=2, slow=4),
            context(),
            exchange=EXCHANGE,
            config=CONFIG,
            split_role="test",
            now=NOW,
        )
    # Refused before anything was written.
    assert db_session.execute(select(Experiment)).scalars().all() == []


def test_p4_04_a_fresh_specification_cannot_be_judged_on_test(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    draft = hypothesis_draft()
    stored = repository.record_hypothesis(db_session, draft)
    proposal = submit_specification(db_session, spec_payload(), stored)
    validated = repository.transition_hypothesis(
        db_session, stored.hypothesis_id, to=HypothesisStatus.VALIDATED, reason="reviewed"
    )

    with pytest.raises(LifecycleError, match="no prior in-sample evaluation"):
        evaluate_specification(
            db_session,
            draft=draft,
            stored_hypothesis=validated,
            stored_specification=proposal.stored,
            split_role="test",
            exchange=EXCHANGE,
            config=CONFIG,
            now=NOW,
        )
    assert db_session.execute(select(HypothesisEvaluation)).scalars().all() == []


#: Six bars per role, and the threshold rule rather than the crossing one.
#: The shared PERIODS give validation four hours - shorter than the default
#: rule's warm-up plus the policy minimum - so an evaluation there is
#: INVALID_DATA, and P4F-02 is precisely that such a row does not count as
#: prior in-sample work. This test is about a *valid* prior evaluation, so
#: it uses windows and a rule that can actually produce one.
EVEN_PERIODS = (
    ResearchPeriod(role="development", start=START, end=START + timedelta(hours=6)),
    ResearchPeriod(
        role="validation", start=START + timedelta(hours=6), end=START + timedelta(hours=12)
    ),
    ResearchPeriod(role="test", start=START + timedelta(hours=12), end=START + timedelta(hours=18)),
)


@pytest.mark.parametrize("first_role", ["development", "validation"])
def test_p4_04_an_in_sample_evaluation_opens_the_test_window(
    db_session: Session, first_role: str
) -> None:
    seed_candles(db_session)
    draft = hypothesis_draft(periods=EVEN_PERIODS)
    stored = repository.record_hypothesis(db_session, draft)
    proposal = submit_specification(db_session, threshold_payload(), stored)
    validated = repository.transition_hypothesis(
        db_session, stored.hypothesis_id, to=HypothesisStatus.VALIDATED, reason="reviewed"
    )

    def run(role: str):  # noqa: ANN202
        return evaluate_specification(
            db_session,
            draft=draft,
            stored_hypothesis=validated,
            stored_specification=proposal.stored,
            split_role=role,
            exchange=EXCHANGE,
            config=CONFIG,
            now=NOW,
        )

    first = run(first_role)
    # The prior evaluation has to be a real one for the window to open.
    assert first.verdict is not ResearchVerdict.INVALID_DATA
    result = run("test")
    db_session.commit()
    assert result.split_role == "test"
    roles = {row.split_role for row in repository.evaluations_of(db_session, stored.hypothesis_id)}
    assert roles == {first_role, "test"}


def test_p4_04_development_and_validation_still_work(db_session: Session) -> None:
    seed_candles(db_session)
    for role in ("development", "validation", "full"):
        run = run_research_cycle(
            db_session,
            DeterministicResearchModel(fast=2, slow=4),
            context(),
            exchange=EXCHANGE,
            config=CONFIG,
            split_role=role,
            now=NOW,
        )
        assert run.evaluation is not None, role
    db_session.commit()


# --- P4-05: no orphan references ----------------------------------------


def test_p4_05_a_specification_cannot_cite_a_missing_hypothesis(
    db_session: Session,
) -> None:
    report = parse_specification(spec_payload())
    with pytest.raises(IntegrityError):
        repository.record_specification(
            db_session,
            hypothesis_id="00000000-0000-0000-0000-000000000000",
            hypothesis_version=1,
            report=report,
            payload=spec_payload(),
            author_type=AuthorType.HUMAN,
        )
    db_session.rollback()
    assert db_session.execute(select(SpecificationRecord)).scalars().all() == []


def test_p4_05_a_specification_cannot_cite_a_missing_version(
    db_session: Session,
) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    report = parse_specification(spec_payload())
    with pytest.raises(OrphanReferenceError, match="version 99"):
        repository.record_specification(
            db_session,
            hypothesis_id=stored.hypothesis_id,
            hypothesis_version=99,
            report=report,
            payload=spec_payload(),
            author_type=AuthorType.HUMAN,
        )
    db_session.rollback()


def test_p4_05_the_orphan_error_is_an_integrity_error() -> None:
    assert issubclass(OrphanReferenceError, IntegrityError)


def test_p4_05_an_evaluation_cannot_cite_a_missing_specification(
    db_session: Session,
) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    with pytest.raises(OrphanReferenceError):
        repository.record_evaluation(
            db_session,
            hypothesis_id=stored.hypothesis_id,
            hypothesis_version=stored.version,
            specification_id="00000000-0000-0000-0000-000000000000",
            specification_version=1,
            specification_hash="0" * 64,
            validator_version="1.0.0",
            compiler_version="1.0.0",
            split_role="development",
            verdict="not_supported",
            data_quality_verdict="ok",
            validation_status="accepted",
        )
    db_session.rollback()


def test_p4_05_a_valid_reference_is_still_accepted(db_session: Session) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    result = submit_specification(db_session, spec_payload(), stored)
    db_session.commit()
    assert result.accepted


# --- P4-06: unavailable is not false ------------------------------------


def one_bar() -> BarHistory:
    return BarHistory(bars(PRICES[:1]), 0)


def rule(entry: dict[str, object]):  # noqa: ANN201
    return compile_specification(
        StrategySpecification.model_validate(
            spec_payload(entry=entry, exit={"kind": "never"})
        )
    )


UNKNOWN = {
    "kind": "compare",
    "left": {"kind": "sma", "period": 3},
    "op": "gt",
    "right": {"kind": "constant", "value": "1"},
}
TRUE = {
    "kind": "compare",
    "left": {"kind": "price", "field": "close"},
    "op": "gt",
    "right": {"kind": "constant", "value": "1"},
}
FALSE = {
    "kind": "compare",
    "left": {"kind": "price", "field": "close"},
    "op": "lt",
    "right": {"kind": "constant", "value": "1"},
}


def test_p4_06_not_of_an_unavailable_window_is_not_a_signal() -> None:
    assert rule({"kind": "not", "operands": [UNKNOWN]}).decide(one_bar(), FLAT) is Signal.HOLD


def test_p4_06_a_double_negation_of_unavailable_is_still_not_a_signal() -> None:
    nested = {"kind": "not", "operands": [{"kind": "not", "operands": [UNKNOWN]}]}
    assert rule(nested).decide(one_bar(), FLAT) is Signal.HOLD


@pytest.mark.parametrize(
    "entry,expected",
    [
        ({"kind": "all", "operands": [TRUE, UNKNOWN]}, Signal.HOLD),
        ({"kind": "all", "operands": [FALSE, UNKNOWN]}, Signal.HOLD),
        ({"kind": "any", "operands": [TRUE, UNKNOWN]}, Signal.ENTER),
        ({"kind": "any", "operands": [FALSE, UNKNOWN]}, Signal.HOLD),
        ({"kind": "all", "operands": [TRUE, TRUE]}, Signal.ENTER),
        ({"kind": "any", "operands": [FALSE, FALSE]}, Signal.HOLD),
    ],
)
def test_p4_06_kleene_composition(entry: dict[str, object], expected: Signal) -> None:
    """One decisive operand settles it; otherwise unknown stays unknown."""
    assert rule(entry).decide(one_bar(), FLAT) is expected


def test_p4_06_a_nested_tree_with_an_unknown_leaf_holds() -> None:
    nested = {
        "kind": "all",
        "operands": [
            TRUE,
            {"kind": "any", "operands": [FALSE, {"kind": "not", "operands": [UNKNOWN]}]},
        ],
    }
    assert rule(nested).decide(one_bar(), FLAT) is Signal.HOLD


def test_p4_06_an_exit_rule_does_not_fire_on_unavailable() -> None:
    strategy = compile_specification(
        StrategySpecification.model_validate(
            spec_payload(entry=TRUE, exit={"kind": "not", "operands": [UNKNOWN]})
        )
    )
    held = PositionView(quantity=Decimal(1), average_entry_price=Decimal(100), bars_held=1)
    assert strategy.decide(one_bar(), held) is Signal.HOLD


def test_p4_06_unavailable_refuses_to_be_a_boolean() -> None:
    """The type itself stops the old collapse from being written again."""
    with pytest.raises(TypeError, match="not a boolean"):
        bool(UNAVAILABLE)


def test_p4_06_a_complete_window_still_decides() -> None:
    """The fix must not make a satisfied rule permanently unknown."""
    full = BarHistory(bars(PRICES), 5)
    assert rule({"kind": "not", "operands": [UNKNOWN]}).decide(full, FLAT) in {
        Signal.ENTER,
        Signal.HOLD,
    }
    assert rule(UNKNOWN).decide(full, FLAT) is Signal.ENTER


# --- P4-07: the model implements its own hypothesis ---------------------


def test_p4_07_the_default_model_proposes_what_it_described() -> None:
    model = DeterministicResearchModel()
    draft = model.generate_hypothesis(context())
    proposal = model.propose_specification(draft)

    assert draft.provenance is not None
    assert draft.provenance.parameters == proposal.provenance.parameters
    fast = draft.provenance.parameters["fast"]
    slow = draft.provenance.parameters["slow"]
    assert f"SMA({fast})" in draft.entry_logic and f"SMA({slow})" in draft.entry_logic
    assert proposal.payload["entry"]["left"]["period"] == fast
    assert proposal.payload["entry"]["right"]["period"] == slow


def test_p4_07_an_explicitly_configured_model_agrees_too() -> None:
    model = DeterministicResearchModel(fast=3, slow=11)
    draft = model.generate_hypothesis(context())
    proposal = model.propose_specification(draft)
    assert draft.provenance is not None
    assert draft.provenance.parameters == {"fast": 3, "slow": 11}
    assert proposal.payload["entry"]["left"]["period"] == 3
    assert proposal.payload["entry"]["right"]["period"] == 11


@pytest.mark.parametrize("timeframe", ["1h", "4h", "1d"])
def test_p4_07_the_agreement_holds_for_any_context(timeframe: str) -> None:
    from app.research.model import context_from_periods

    model = DeterministicResearchModel()
    draft = model.generate_hypothesis(
        context_from_periods([SYMBOL], timeframe, PERIODS, observations={"bars": 20})
    )
    proposal = model.propose_specification(draft)
    assert draft.provenance is not None
    assert draft.provenance.parameters == proposal.provenance.parameters
    assert proposal.payload["timeframe"] == timeframe


def test_p4_07_the_described_features_match_the_proposed_periods() -> None:
    model = DeterministicResearchModel()
    draft = model.generate_hypothesis(context())
    proposal = model.propose_specification(draft)
    periods = {
        proposal.payload["entry"]["left"]["period"],
        proposal.payload["entry"]["right"]["period"],
    }
    assert {int(feature.removeprefix("sma(").removesuffix(")")) for feature in
            draft.required_features} == periods


def test_p4_07_the_cycle_records_one_rule_end_to_end(db_session: Session) -> None:
    seed_candles(db_session)
    run = run_research_cycle(
        db_session,
        DeterministicResearchModel(),
        context(),
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )
    db_session.commit()
    assert run.evaluation is not None

    hypothesis = repository.hypothesis_versions(db_session, run.hypothesis.hypothesis_id)[0]
    record = repository.latest_specification(db_session, run.proposal.stored.specification_id)
    assert record is not None and hypothesis.provenance is not None
    assert record.provenance is not None
    assert hypothesis.provenance["parameters"] == record.provenance["parameters"]
    document = dict(record.document)
    assert document["entry"]["left"]["period"] == hypothesis.provenance["parameters"]["fast"]
