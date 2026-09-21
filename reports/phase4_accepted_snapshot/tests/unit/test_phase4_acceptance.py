"""The Phase 4 mandatory acceptance criteria (brief §14), one test per bullet.

Named after the criteria so a failure points at the requirement it breaks:

1. malformed model output is rejected
2. unknown DSL operations are rejected
3. arbitrary code strings cannot execute
4. specification hashes are deterministic
5. equivalent specifications canonicalize consistently
6. different strategy logic changes the hash
7. the strategy compiler is deterministic
8. no future candle is visible
9. a stored/reloaded specification reproduces the same signals
10. the same specification + dataset + config produces the same experiment
11. hypothesis versions are immutable
12. model/provider metadata is preserved
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.backtest.bars import BarHistory, LookAheadError, PositionView
from app.backtest.config import BacktestConfig
from app.backtest.engine import run_backtest
from app.database.models import (
    HypothesisRecord,
    ImmutableExperimentError,
    SpecificationRecord,
)
from app.research import repository
from app.research.hypothesis import AuthorType, HypothesisStatus
from app.research.model import PROMPT_TEMPLATE_VERSION, DeterministicResearchModel
from app.research.service import run_research_cycle, submit_specification
from app.strategies.base import Signal
from app.strategies.compiler import compile_specification
from app.strategies.spec import StrategySpecification
from app.strategies.validator import parse_specification
from tests.phase3_helpers import (
    EXCHANGE,
    NOW,
    PRICES,
    SYMBOL,
    TIMEFRAME,
    bars,
    dataset,
    seed_candles,
)
from tests.phase4_helpers import PERIODS, hypothesis_draft, spec_payload, specification

CONFIG = BacktestConfig(
    initial_capital=Decimal(1000),
    fee_bps=Decimal(10),
    slippage_bps=Decimal(5),
    min_order_quote=Decimal(1),
)
FLAT = PositionView.flat()


def context():  # noqa: ANN201
    from app.research.model import context_from_periods

    return context_from_periods([SYMBOL], TIMEFRAME, PERIODS, observations={"bars": len(PRICES)})


# --- 1. malformed model output is rejected -------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"name": "x"},
        {"schema_version": "1.0"},
        "a string, not a document",
        [1, 2, 3],
        {"schema_version": "1.0", "name": "x", "timeframe": "1h", "symbols": ["BTC/USDT"]},
        spec_payload(entry=None),
        spec_payload(symbols="BTC/USDT"),
        spec_payload(entry={"kind": "compare", "left": {"kind": "price"}, "op": "gt"}),
    ],
)
def test_acceptance_1_malformed_output_is_rejected(payload: object) -> None:
    report = parse_specification(payload)  # type: ignore[arg-type]
    assert not report.valid
    assert report.specification is None
    assert report.issues, "a refusal must say why"


def test_acceptance_1_a_rejection_is_recorded_not_discarded(db_session: Session) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    result = submit_specification(db_session, {"name": "broken"}, stored)
    db_session.commit()

    assert not result.accepted
    record = repository.latest_specification(db_session, result.stored.specification_id)
    assert record is not None and record.status == "rejected"
    assert record.validation_issues is not None


# --- 2. unknown DSL operations are rejected ------------------------------


@pytest.mark.parametrize(
    "entry",
    [
        {"kind": "rsi", "period": 14},
        {"kind": "macd", "fast": 12, "slow": 26},
        {"kind": "compare", "left": {"kind": "vwap"}, "op": "gt",
         "right": {"kind": "constant", "value": "1"}},
        {"kind": "compare", "left": {"kind": "price", "field": "close"}, "op": "approximately",
         "right": {"kind": "constant", "value": "1"}},
        {"kind": "xor", "operands": []},
        {"kind": "compare", "left": {"kind": "sma", "period": 5, "method": "exponential"},
         "op": "gt", "right": {"kind": "constant", "value": "1"}},
    ],
)
def test_acceptance_2_unknown_operations_are_rejected(entry: dict[str, object]) -> None:
    report = parse_specification(spec_payload(entry=entry))
    assert not report.valid
    assert report.specification is None


def test_acceptance_2_the_supported_vocabulary_is_closed() -> None:
    """Adding an indicator must be a code change, not a payload change."""
    supported = {"price", "constant", "sma", "stdev", "highest", "lowest", "sum"}
    accepted = set()
    for kind in supported | {"rsi", "ema", "macd", "vwap"}:
        payload = spec_payload(
            entry={
                "kind": "compare",
                "left": (
                    {"kind": kind, "period": 3}
                    if kind not in {"price", "constant"}
                    else {"kind": kind, **({"value": "1"} if kind == "constant" else {})}
                ),
                "op": "gt",
                "right": {"kind": "constant", "value": "1"},
            }
        )
        if parse_specification(payload).valid:
            accepted.add(kind)
    assert accepted <= supported


# --- 3. arbitrary code strings cannot execute ----------------------------


@pytest.mark.parametrize(
    "hostile",
    [
        "__import__('os').system('echo pwned')",
        "exec('x=1')",
        "eval('1+1')",
        "os.remove('/etc/passwd')",
        "'; DROP TABLE experiments; --",
        "https://example.invalid/payload",
        "/etc/passwd",
        "${jndi:ldap://example.invalid/a}",
    ],
)
def test_acceptance_3_code_shaped_strings_are_data_at_most(hostile: str) -> None:
    """Every field that could carry one either refuses it or stores it inert."""
    # As a name: refused by the pattern.
    assert not parse_specification(spec_payload(name=hostile)).valid
    # As a description: accepted as text, and it stays text - the compiler
    # never reads it, and nothing evaluates it.
    report = parse_specification(spec_payload(description=hostile))
    if report.valid:
        assert report.specification is not None
        strategy = compile_specification(report.specification)
        result = run_backtest(dataset(PRICES), strategy, CONFIG)
        assert result.bars == len(PRICES)
        assert json.loads(report.specification.canonical_json())["description"] == hostile


def test_acceptance_3_no_node_type_carries_an_expression() -> None:
    """The schema has no field for code, a path, a URL or a command."""
    document = json.loads(specification().canonical_json())
    flattened = json.dumps(document)
    for forbidden in ("eval", "exec", "import", "__", "subprocess", "os.", "http", "SELECT"):
        assert forbidden not in flattened.replace("sma", "").replace("cross", "")


def test_acceptance_3_a_compiled_strategy_has_no_callable_from_the_payload() -> None:
    strategy = compile_specification(specification())
    for value in strategy.parameters().values():
        assert not callable(value)


# --- 4-6. hashing --------------------------------------------------------


def test_acceptance_4_hashes_are_deterministic() -> None:
    hashes = {specification().specification_hash for _ in range(5)}
    assert len(hashes) == 1


def test_acceptance_5_equivalent_documents_canonicalize_consistently() -> None:
    explicit = spec_payload(
        version="1.0.0",
        warmup_bars=None,
        entry={
            "kind": "crosses_above",
            "left": {"kind": "sma", "period": 2, "source": "close", "shift": 0},
            "right": {"kind": "sma", "period": 4, "source": "close", "shift": 0},
        },
    )
    reordered = dict(reversed(list(explicit.items())))
    assert (
        StrategySpecification.model_validate(explicit).canonical()
        == StrategySpecification.model_validate(reordered).canonical()
        == specification().canonical()
    )


def test_acceptance_6_different_logic_changes_the_hash() -> None:
    variants = [
        specification(),
        specification(
            entry={
                "kind": "crosses_above",
                "left": {"kind": "sma", "period": 2},
                "right": {"kind": "sma", "period": 5},
            }
        ),
        specification(
            entry={
                "kind": "crosses_below",
                "left": {"kind": "sma", "period": 2},
                "right": {"kind": "sma", "period": 4},
            }
        ),
        specification(exit={"kind": "never"}),
        specification(
            entry={
                "kind": "compare",
                "left": {"kind": "price", "field": "close"},
                "op": "gt",
                "right": {"kind": "sma", "period": 4},
            }
        ),
    ]
    hashes = {variant.specification_hash for variant in variants}
    assert len(hashes) == len(variants)


# --- 7. the compiler is deterministic ------------------------------------


def test_acceptance_7_the_compiler_is_deterministic() -> None:
    data = dataset(PRICES)
    runs = [run_backtest(data, compile_specification(specification()), CONFIG) for _ in range(3)]
    assert all(run.orders == runs[0].orders for run in runs)
    assert all(run.trades == runs[0].trades for run in runs)
    assert all(run.decisions == runs[0].decisions for run in runs)


# --- 8. no future candle is visible --------------------------------------


def test_acceptance_8_a_compiled_strategy_cannot_see_the_next_candle() -> None:
    series = bars(PRICES)
    strategy = compile_specification(specification())
    for cursor in range(len(series)):
        view = BarHistory(series, cursor)
        assert strategy.decide(view, FLAT) in set(Signal)
        with pytest.raises(LookAheadError):
            view[cursor + 1]


def test_acceptance_8_changing_a_later_candle_leaves_earlier_decisions_alone() -> None:
    altered = list(PRICES)
    altered[-2:] = ["9999", "8888"]
    strategy = compile_specification(specification())
    boundary = len(PRICES) - 2

    original = [strategy.decide(BarHistory(bars(PRICES), i), FLAT) for i in range(boundary)]
    changed = [
        strategy.decide(BarHistory(bars(tuple(altered)), i), FLAT) for i in range(boundary)
    ]
    assert original == changed


# --- 9. a stored specification reproduces the same signals ---------------


def test_acceptance_9_a_reloaded_specification_reproduces_the_signals(
    db_session: Session,
) -> None:
    stored_hypothesis = repository.record_hypothesis(db_session, hypothesis_draft())
    proposal = submit_specification(db_session, spec_payload(), stored_hypothesis)
    db_session.commit()
    assert proposal.specification is not None

    record = repository.latest_specification(db_session, proposal.stored.specification_id)
    assert record is not None
    rebuilt = StrategySpecification.from_canonical(dict(record.document))

    data = dataset(PRICES)
    before = run_backtest(data, compile_specification(proposal.specification), CONFIG)
    after = run_backtest(data, compile_specification(rebuilt), CONFIG)
    assert after.decisions == before.decisions
    assert after.orders == before.orders
    assert after.final_equity == before.final_equity


# --- 10. same specification + dataset + config -> same experiment --------


def test_acceptance_10_the_same_inputs_reproduce_the_same_experiment(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    first = run_research_cycle(
        db_session, DeterministicResearchModel(fast=2, slow=4), context(),
        exchange=EXCHANGE, config=CONFIG, now=NOW,
    )
    second = run_research_cycle(
        db_session, DeterministicResearchModel(fast=2, slow=4), context(),
        exchange=EXCHANGE, config=CONFIG, now=NOW,
    )
    db_session.commit()

    assert first.evaluation is not None and second.evaluation is not None
    one, two = first.evaluation.outcome, second.evaluation.outcome
    assert one is not None and two is not None
    assert one.config_hash == two.config_hash
    assert one.dataset_fingerprint == two.dataset_fingerprint
    assert one.metrics == two.metrics
    assert one.experiment_id != two.experiment_id  # a new run, not an overwrite


# --- 11. hypothesis versions are immutable ------------------------------


def test_acceptance_11_a_hypothesis_version_cannot_be_updated(db_session: Session) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    db_session.commit()
    record = repository.latest_hypothesis(db_session, stored.hypothesis_id)
    assert record is not None

    record.title = "edited"
    with pytest.raises(ImmutableExperimentError):
        db_session.flush()
    db_session.rollback()


def test_acceptance_11_a_status_change_appends_a_version(db_session: Session) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    repository.transition_hypothesis(
        db_session, stored.hypothesis_id, to=HypothesisStatus.VALIDATED, reason="reviewed"
    )
    repository.transition_hypothesis(
        db_session, stored.hypothesis_id, to=HypothesisStatus.ARCHIVED, reason="done"
    )
    db_session.commit()

    versions = repository.hypothesis_versions(db_session, stored.hypothesis_id)
    assert [version.version for version in versions] == [1, 2, 3]
    assert versions[0].status == "draft"  # the original is untouched
    assert db_session.query(HypothesisRecord).count() == 3


def test_acceptance_11_a_specification_version_cannot_be_edited(db_session: Session) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    proposal = submit_specification(db_session, spec_payload(), stored)
    db_session.commit()

    record = repository.latest_specification(db_session, proposal.stored.specification_id)
    assert record is not None
    record.status = "rejected"
    with pytest.raises(ImmutableExperimentError):
        db_session.flush()
    db_session.rollback()
    assert db_session.query(SpecificationRecord).one().status == "accepted"


# --- 12. model/provider metadata is preserved ---------------------------


def test_acceptance_12_provenance_survives_the_round_trip(db_session: Session) -> None:
    seed_candles(db_session)
    model = DeterministicResearchModel(fast=2, slow=4)
    run = run_research_cycle(
        db_session, model, context(), exchange=EXCHANGE, config=CONFIG, now=NOW
    )
    db_session.commit()

    hypothesis = repository.hypothesis_versions(db_session, run.hypothesis.hypothesis_id)[0]
    assert hypothesis.author_type == AuthorType.MODEL.value
    assert hypothesis.provenance is not None
    assert hypothesis.provenance["provider"] == model.provider
    assert hypothesis.provenance["model"] == model.model
    assert hypothesis.provenance["prompt_template_version"] == PROMPT_TEMPLATE_VERSION
    assert len(hypothesis.provenance["output_sha256"]) == 64

    specification_record = repository.latest_specification(
        db_session, run.proposal.stored.specification_id
    )
    assert specification_record is not None
    assert specification_record.provenance is not None
    assert specification_record.provenance["model"] == model.model


def test_acceptance_12_provenance_never_holds_a_credential(db_session: Session) -> None:
    seed_candles(db_session)
    run = run_research_cycle(
        db_session, DeterministicResearchModel(fast=2, slow=4), context(),
        exchange=EXCHANGE, config=CONFIG, now=NOW,
    )
    db_session.commit()

    hypothesis = repository.hypothesis_versions(db_session, run.hypothesis.hypothesis_id)[0]
    payload = json.dumps(hypothesis.provenance)
    for forbidden in ("api_key", "secret", "token", "password", "authorization"):
        assert forbidden not in payload.lower()
