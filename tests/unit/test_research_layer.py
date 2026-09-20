"""The research layer: hypotheses, evidence, the model boundary, the lifecycle.

Against the SQLite test database. The PostgreSQL half - the immutability
triggers, uniqueness at the server, JSONB round-trips - is in
``tests/integration/test_research_postgres.py``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.backtest.config import BacktestConfig
from app.database.models import (
    HypothesisEvaluation,
    HypothesisRecord,
    ImmutableExperimentError,
    ResearchVerdict,
    SpecificationRecord,
)
from app.evaluation.research import DISCLAIMER, judge
from app.research import repository
from app.research.hypothesis import (
    AuthorType,
    EvidenceKind,
    EvidenceReference,
    EvidenceReferenceType,
    HypothesisStatus,
    ModelProvenance,
    ResearchPeriod,
)
from app.research.model import (
    PROMPT_TEMPLATE_VERSION,
    DeterministicResearchModel,
    ResearchContext,
    ResearchModel,
    context_from_periods,
    observations_from_series,
)
from app.research.repository import ResearchTransitionError
from app.research.service import (
    LifecycleError,
    PeriodGuardError,
    draft_hypothesis,
    evaluate_specification,
    propose_specification,
    replay_specification,
    run_research_cycle,
    submit_specification,
)
from tests.phase3_helpers import EXCHANGE, NOW, PRICES, START, SYMBOL, TIMEFRAME, seed_candles
from tests.phase4_helpers import (
    DEVELOPMENT,
    PERIODS,
    hypothesis_draft,
    spec_payload,
    threshold_payload,
)

CONFIG = BacktestConfig(
    initial_capital=Decimal(1000),
    fee_bps=Decimal(10),
    slippage_bps=Decimal(5),
    min_order_quote=Decimal(1),
)


def context() -> ResearchContext:
    return context_from_periods(
        [SYMBOL], TIMEFRAME, PERIODS, observations={"bars": len(PRICES)}
    )


# --- the hypothesis model -------------------------------------------------


def test_a_hypothesis_is_research_metadata_with_falsification_conditions() -> None:
    draft = hypothesis_draft()
    assert draft.expected_failure_conditions
    assert draft.risk_assumptions
    assert draft.period("development") == DEVELOPMENT
    assert len(draft.content_hash) == 64


def test_the_content_hash_follows_the_content() -> None:
    assert hypothesis_draft().content_hash == hypothesis_draft().content_hash
    assert hypothesis_draft(title="A different title").content_hash != (
        hypothesis_draft().content_hash
    )


@pytest.mark.parametrize(
    "missing",
    ["market_assumptions", "risk_assumptions", "expected_failure_conditions", "required_features"],
)
def test_a_hypothesis_without_its_mandatory_lists_is_refused(missing: str) -> None:
    """A hypothesis with no risk or falsification condition is an opinion."""
    with pytest.raises(ValidationError):
        hypothesis_draft(**{missing: ()})


def test_overlapping_research_periods_are_refused() -> None:
    with pytest.raises(Exception, match="must not overlap"):
        hypothesis_draft(
            periods=(
                ResearchPeriod(role="development", start=START, end=START + timedelta(hours=16)),
                ResearchPeriod(
                    role="test", start=START + timedelta(hours=12), end=START + timedelta(hours=20)
                ),
            )
        )


def test_a_duplicate_period_role_is_refused() -> None:
    with pytest.raises(Exception, match="at most once"):
        hypothesis_draft(periods=(DEVELOPMENT, DEVELOPMENT))


def test_a_naive_period_is_refused() -> None:
    with pytest.raises(Exception, match="UTC"):
        ResearchPeriod(
            role="development",
            start=START.replace(tzinfo=None),
            end=START + timedelta(hours=2),
        )


def test_a_model_authored_hypothesis_must_carry_provenance() -> None:
    with pytest.raises(Exception, match="provenance"):
        hypothesis_draft(author_type=AuthorType.MODEL, provenance=None)


# --- evidence semantics ---------------------------------------------------


def test_a_model_note_cannot_be_filed_as_a_fact() -> None:
    """§7: an LLM statement is not evidence by itself."""
    with pytest.raises(Exception, match="source_claim"):
        EvidenceReference(
            kind=EvidenceKind.FACT,
            reference_type=EvidenceReferenceType.RESEARCH_NOTE,
            locator="atlas://research/note/1",
            summary="the model asserts the effect is real",
        )


def test_a_url_is_a_source_claim_not_a_fact() -> None:
    with pytest.raises(Exception, match="source_claim"):
        EvidenceReference(
            kind=EvidenceKind.FACT,
            reference_type=EvidenceReferenceType.PUBLIC_URL,
            locator="https://example.invalid/post",
            summary="a blog says so",
        )
    allowed = EvidenceReference(
        kind=EvidenceKind.SOURCE_CLAIM,
        reference_type=EvidenceReferenceType.PUBLIC_URL,
        locator="https://example.invalid/post",
        summary="a blog says so",
    )
    assert allowed.kind is EvidenceKind.SOURCE_CLAIM


def test_a_measurement_and_an_experiment_may_be_facts() -> None:
    for reference_type in (
        EvidenceReferenceType.MARKET_STATISTIC,
        EvidenceReferenceType.ATLAS_EXPERIMENT,
    ):
        reference = EvidenceReference(
            kind=EvidenceKind.FACT,
            reference_type=reference_type,
            locator="atlas://observation/bars",
            summary="measured in this system",
        )
        assert reference.kind is EvidenceKind.FACT


def test_a_locator_is_a_single_line() -> None:
    with pytest.raises(Exception, match="single line"):
        EvidenceReference(
            kind=EvidenceKind.SOURCE_CLAIM,
            reference_type=EvidenceReferenceType.RESEARCH_NOTE,
            locator="line one\nline two",
            summary="two lines",
        )


def test_every_evidence_kind_is_representable() -> None:
    assert set(EvidenceKind.values()) == {"fact", "source_claim", "hypothesis", "inference"}


# --- the model boundary ---------------------------------------------------


def test_the_deterministic_model_satisfies_the_protocol() -> None:
    model = DeterministicResearchModel()
    assert isinstance(model, ResearchModel)


def test_the_same_context_gives_the_same_hypothesis() -> None:
    model = DeterministicResearchModel()
    first = model.generate_hypothesis(context())
    second = model.generate_hypothesis(context())
    assert first == second
    assert first.content_hash == second.content_hash


def test_a_different_context_gives_a_different_hypothesis() -> None:
    model = DeterministicResearchModel()
    other = context_from_periods([SYMBOL], "4h", PERIODS, observations={"bars": 7})
    assert model.generate_hypothesis(context()) != model.generate_hypothesis(other)


def test_the_model_records_provider_model_prompt_and_output_hash() -> None:
    draft = DeterministicResearchModel().generate_hypothesis(context())
    assert draft.provenance is not None
    assert draft.provenance.provider == "atlas-deterministic"
    assert draft.provenance.model == "rule-derived-v1"
    assert draft.provenance.prompt_template_version == PROMPT_TEMPLATE_VERSION
    assert len(draft.provenance.output_sha256) == 64
    assert draft.author_type is AuthorType.MODEL


def test_provenance_refuses_to_hold_a_credential() -> None:
    with pytest.raises(Exception, match="credential"):
        ModelProvenance(
            provider="p",
            model="m",
            prompt_template_version="v1",
            output_sha256="0" * 64,
            parameters={"api_key": "sk-live-000"},
        )


def test_the_proposed_specification_is_valid_and_deterministic() -> None:
    model = DeterministicResearchModel(fast=2, slow=4)
    draft = model.generate_hypothesis(context())
    first = model.propose_specification(draft)
    second = model.propose_specification(draft)
    assert first.payload == second.payload
    assert first.provenance.output_sha256 == second.provenance.output_sha256


def test_the_models_own_note_is_filed_as_a_hypothesis_not_a_fact() -> None:
    draft = DeterministicResearchModel().generate_hypothesis(context())
    notes = [
        reference
        for reference in draft.evidence
        if reference.reference_type is EvidenceReferenceType.RESEARCH_NOTE
    ]
    assert notes and all(note.kind is EvidenceKind.HYPOTHESIS for note in notes)


def test_measured_observations_become_facts() -> None:
    draft = DeterministicResearchModel().generate_hypothesis(context())
    facts = [reference for reference in draft.evidence if reference.kind is EvidenceKind.FACT]
    assert facts and all(
        fact.reference_type is EvidenceReferenceType.MARKET_STATISTIC for fact in facts
    )


def test_observations_are_shaped_without_invention() -> None:
    observations = observations_from_series(bars=20, first_open_time=START, last_close_time=NOW)
    assert observations["bars"] == 20
    assert isinstance(observations["first_open_time"], str)
    assert observations_from_series(bars=0, first_open_time=None, last_close_time=None) == {
        "bars": 0
    }


# --- persistence and the lifecycle ---------------------------------------


def test_a_hypothesis_is_stored_with_its_evidence(db_session: Session) -> None:
    draft = hypothesis_draft()
    stored = repository.record_hypothesis(db_session, draft)
    db_session.commit()

    record = repository.latest_hypothesis(db_session, stored.hypothesis_id)
    assert record is not None
    assert record.version == 1
    assert record.status == HypothesisStatus.DRAFT.value
    assert record.content == draft.canonical()
    assert record.author_type == AuthorType.HUMAN.value
    evidence = repository.evidence_of(db_session, stored.hypothesis_id)
    assert [item.kind for item in evidence] == [EvidenceKind.FACT.value]


def test_a_transition_appends_a_version(db_session: Session) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    repository.transition_hypothesis(
        db_session, stored.hypothesis_id, to=HypothesisStatus.VALIDATED, reason="reviewed"
    )
    db_session.commit()

    versions = repository.hypothesis_versions(db_session, stored.hypothesis_id)
    assert [(version.version, version.status) for version in versions] == [
        (1, "draft"),
        (2, "validated"),
    ]
    # The content is carried forward unchanged; only the status moved.
    assert versions[0].content_hash == versions[1].content_hash


@pytest.mark.parametrize(
    "first,second",
    [
        (HypothesisStatus.TESTED, HypothesisStatus.DRAFT),
        (HypothesisStatus.ARCHIVED, HypothesisStatus.VALIDATED),
        (HypothesisStatus.REJECTED, HypothesisStatus.TESTED),
    ],
)
def test_an_illegal_transition_is_refused(
    db_session: Session, first: HypothesisStatus, second: HypothesisStatus
) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    # Walk to the starting status through legal moves.
    path = {
        HypothesisStatus.TESTED: [HypothesisStatus.VALIDATED, HypothesisStatus.TESTED],
        HypothesisStatus.ARCHIVED: [HypothesisStatus.ARCHIVED],
        HypothesisStatus.REJECTED: [HypothesisStatus.REJECTED],
    }[first]
    for status in path:
        repository.transition_hypothesis(
            db_session, stored.hypothesis_id, to=status, reason="setup"
        )
    with pytest.raises(ResearchTransitionError, match="not an allowed transition"):
        repository.transition_hypothesis(
            db_session, stored.hypothesis_id, to=second, reason="illegal"
        )


def test_a_hypothesis_version_cannot_be_edited(db_session: Session) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    db_session.commit()
    record = repository.latest_hypothesis(db_session, stored.hypothesis_id)
    assert record is not None

    record.status = HypothesisStatus.VALIDATED.value
    with pytest.raises(ImmutableExperimentError):
        db_session.flush()
    db_session.rollback()


@pytest.mark.parametrize("model", [HypothesisRecord, SpecificationRecord, HypothesisEvaluation])
def test_research_records_cannot_be_deleted(db_session: Session, model: type) -> None:
    seed_candles(db_session)
    run = run_research_cycle(
        db_session,
        DeterministicResearchModel(fast=2, slow=4),
        context(),
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )
    db_session.commit()
    assert run.evaluation is not None

    row = db_session.query(model).first()
    assert row is not None
    db_session.delete(row)
    with pytest.raises(ImmutableExperimentError):
        db_session.flush()
    db_session.rollback()


def test_a_rejected_specification_is_stored_with_its_issues(db_session: Session) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    result = submit_specification(
        db_session, spec_payload(command="rm -rf /"), stored, author_type=AuthorType.MODEL
    )
    db_session.commit()

    assert not result.accepted
    record = repository.latest_specification(db_session, result.stored.specification_id)
    assert record is not None
    assert record.status == "rejected"
    assert record.specification_hash == ""
    assert record.validation_issues is not None
    assert record.validation_issues["issues"][0]["code"] == "unknown_field"
    # The payload is kept as received, for review.
    assert record.document["command"] == "rm -rf /"


def test_an_accepted_specification_stores_its_hash_and_versions(db_session: Session) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    result = submit_specification(db_session, spec_payload(), stored)
    db_session.commit()

    assert result.accepted
    record = repository.latest_specification(db_session, result.stored.specification_id)
    assert record is not None
    assert record.status == "accepted"
    assert record.specification_hash == result.report.specification.specification_hash
    assert record.validator_version and record.compiler_version
    assert record.required_lookback == 5 and record.effective_warmup == 5


def test_a_changed_specification_is_a_new_version_with_a_new_hash(
    db_session: Session,
) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    first = submit_specification(db_session, spec_payload(), stored)
    second = submit_specification(
        db_session,
        spec_payload(
            entry={
                "kind": "crosses_above",
                "left": {"kind": "sma", "period": 3},
                "right": {"kind": "sma", "period": 4},
            }
        ),
        stored,
        specification_id=first.stored.specification_id,
    )
    db_session.commit()

    versions = repository.specifications_of(db_session, stored.hypothesis_id)
    assert [record.version for record in versions] == [1, 2]
    assert versions[0].specification_hash != versions[1].specification_hash
    assert second.stored.version == 2


def test_a_stored_specification_replays_through_the_validator(db_session: Session) -> None:
    stored = repository.record_hypothesis(db_session, hypothesis_draft())
    result = submit_specification(db_session, spec_payload(), stored)
    db_session.commit()

    record = repository.latest_specification(db_session, result.stored.specification_id)
    assert record is not None
    replayed = replay_specification(db_session, record)
    assert replayed.specification_hash == record.specification_hash


# --- the period guard -----------------------------------------------------


def test_a_window_outside_its_declared_period_is_refused(db_session: Session) -> None:
    seed_candles(db_session)
    draft = hypothesis_draft()
    stored = repository.record_hypothesis(db_session, draft)
    proposal = submit_specification(db_session, spec_payload(), stored)
    assert proposal.specification is not None

    with pytest.raises(PeriodGuardError, match="outside the declared development period"):
        evaluate_specification(
            db_session,
            draft=draft,
            stored_hypothesis=stored,
            stored_specification=proposal.stored,
            specification=proposal.specification,
            split_role="development",
            exchange=EXCHANGE,
            config=CONFIG,
            start=START,
            end=START + timedelta(hours=19),  # reaches into validation and test
            now=NOW,
        )


def test_the_test_window_needs_a_validated_hypothesis(db_session: Session) -> None:
    """The anti-overfitting rule with teeth."""
    seed_candles(db_session)
    draft = hypothesis_draft()
    stored = repository.record_hypothesis(db_session, draft)
    proposal = submit_specification(db_session, spec_payload(), stored)
    assert proposal.specification is not None

    with pytest.raises(PeriodGuardError, match="reserved for a VALIDATED hypothesis"):
        evaluate_specification(
            db_session,
            draft=draft,
            stored_hypothesis=stored,  # still DRAFT
            stored_specification=proposal.stored,
            specification=proposal.specification,
            split_role="test",
            exchange=EXCHANGE,
            config=CONFIG,
            now=NOW,
        )

    validated = repository.transition_hypothesis(
        db_session, stored.hypothesis_id, to=HypothesisStatus.VALIDATED, reason="reviewed"
    )

    # VALIDATED alone is still not enough: since P4-04 the test window also
    # requires that this exact rule has already been examined in sample.
    with pytest.raises(LifecycleError, match="already been evaluated"):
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

    # Examine it on development first - the documented order - and the test
    # window opens.
    evaluate_specification(
        db_session,
        draft=draft,
        stored_hypothesis=validated,
        stored_specification=proposal.stored,
        split_role="development",
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )
    allowed = evaluate_specification(
        db_session,
        draft=draft,
        stored_hypothesis=validated,
        stored_specification=proposal.stored,
        split_role="test",
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )
    assert allowed.split_role == "test"
    assert allowed.verdict in set(ResearchVerdict)


def test_an_undeclared_role_is_refused(db_session: Session) -> None:
    seed_candles(db_session)
    draft = hypothesis_draft(periods=(DEVELOPMENT,))
    stored = repository.record_hypothesis(db_session, draft)
    proposal = submit_specification(db_session, spec_payload(), stored)
    assert proposal.specification is not None

    with pytest.raises(PeriodGuardError, match="declares no validation period"):
        evaluate_specification(
            db_session,
            draft=draft,
            stored_hypothesis=stored,
            stored_specification=proposal.stored,
            specification=proposal.specification,
            split_role="validation",
            exchange=EXCHANGE,
            config=CONFIG,
            now=NOW,
        )


def test_an_unknown_role_is_refused(db_session: Session) -> None:
    seed_candles(db_session)
    draft = hypothesis_draft()
    stored = repository.record_hypothesis(db_session, draft)
    proposal = submit_specification(db_session, spec_payload(), stored)
    assert proposal.specification is not None

    with pytest.raises(PeriodGuardError, match="unknown split role"):
        evaluate_specification(
            db_session,
            draft=draft,
            stored_hypothesis=stored,
            stored_specification=proposal.stored,
            specification=proposal.specification,
            split_role="production",
            exchange=EXCHANGE,
            config=CONFIG,
            now=NOW,
        )


# --- the whole cycle ------------------------------------------------------


def test_the_cycle_persists_every_transition(db_session: Session) -> None:
    seed_candles(db_session)
    run = run_research_cycle(
        db_session,
        DeterministicResearchModel(fast=2, slow=4),
        context(),
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )
    db_session.commit()

    assert run.proposal.accepted
    assert run.evaluation is not None
    versions = repository.hypothesis_versions(db_session, run.hypothesis.hypothesis_id)
    assert [version.status for version in versions] == ["draft", "validated", "tested"]
    evaluations = repository.evaluations_of(db_session, run.hypothesis.hypothesis_id)
    assert len(evaluations) == 1
    assert evaluations[0].experiment_id == run.evaluation.experiment_id
    assert evaluations[0].simulated is True


def test_the_evaluation_record_carries_everything_needed_to_reproduce(
    db_session: Session,
) -> None:
    seed_candles(db_session)
    run = run_research_cycle(
        db_session,
        DeterministicResearchModel(fast=2, slow=4),
        context(),
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )
    db_session.commit()
    assert run.evaluation is not None

    record = repository.evaluations_of(db_session, run.hypothesis.hypothesis_id)[0]
    assert record.hypothesis_version >= 1
    assert record.specification_hash == run.proposal.stored.specification_hash
    assert record.validator_version and record.compiler_version
    assert record.experiment_id and record.config_hash and record.dataset_fingerprint
    assert record.split_role == "development"
    assert record.period_start == DEVELOPMENT.start
    assert record.verdict in set(ResearchVerdict.values())
    assert record.metrics is not None


def test_a_rejected_specification_stops_the_cycle_and_records_why(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_candles(db_session)

    class BrokenModel(DeterministicResearchModel):
        def propose_specification(self, hypothesis):  # noqa: ANN001, ANN201
            proposal = super().propose_specification(hypothesis)
            payload = dict(proposal.payload)
            payload["entry"] = {"kind": "eval", "code": "1+1"}
            return type(proposal)(payload=payload, provenance=proposal.provenance)

    run = run_research_cycle(
        db_session, BrokenModel(fast=2, slow=4), context(), exchange=EXCHANGE, config=CONFIG,
        now=NOW,
    )
    db_session.commit()

    assert not run.proposal.accepted
    assert run.evaluation is None
    versions = repository.hypothesis_versions(db_session, run.hypothesis.hypothesis_id)
    assert [version.status for version in versions] == ["draft", "rejected"]
    assert "specification rejected" in (versions[-1].transition_reason or "")


def test_the_same_specification_and_data_reproduce_the_same_experiment(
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
    assert first.proposal.stored.specification_hash == second.proposal.stored.specification_hash
    assert first.evaluation.outcome is not None and second.evaluation.outcome is not None
    assert first.evaluation.outcome.config_hash == second.evaluation.outcome.config_hash
    assert (
        first.evaluation.outcome.dataset_fingerprint
        == second.evaluation.outcome.dataset_fingerprint
    )
    assert first.evaluation.outcome.metrics == second.evaluation.outcome.metrics
    assert first.evaluation.verdict is second.evaluation.verdict


def test_a_human_hypothesis_needs_no_model(db_session: Session) -> None:
    """Phase 4 must work with no LLM at all."""
    seed_candles(db_session)
    draft = hypothesis_draft()
    stored = repository.record_hypothesis(db_session, draft)
    proposal = submit_specification(
        db_session, threshold_payload(), stored, author_type=AuthorType.HUMAN
    )
    assert proposal.specification is not None

    result = evaluate_specification(
        db_session,
        draft=draft,
        stored_hypothesis=stored,
        stored_specification=proposal.stored,
        specification=proposal.specification,
        split_role="development",
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )
    db_session.commit()
    assert result.verdict in set(ResearchVerdict)
    record = repository.latest_specification(db_session, proposal.stored.specification_id)
    assert record is not None and record.author_type == AuthorType.HUMAN.value
    assert record.provenance is None


def test_drafting_and_proposing_are_separate_steps(db_session: Session) -> None:
    seed_candles(db_session)
    model = DeterministicResearchModel(fast=2, slow=4)
    draft, stored = draft_hypothesis(db_session, model, context())
    proposal = propose_specification(db_session, model, draft, stored)
    db_session.commit()

    assert stored.status is HypothesisStatus.DRAFT
    assert proposal.accepted
    record = repository.latest_specification(db_session, proposal.stored.specification_id)
    assert record is not None
    assert record.provenance is not None
    assert record.provenance["provider"] == "atlas-deterministic"
    assert record.provenance["prompt_template_version"] == PROMPT_TEMPLATE_VERSION


# --- the verdict ----------------------------------------------------------


class _Outcome:
    """A minimal stand-in for an ExperimentOutcome, for the verdict rules."""

    def __init__(self, status, metrics=None, invalid_reason=None):  # noqa: ANN001
        self.status = status
        self.metrics = metrics
        self.invalid_reason = invalid_reason


class _Metrics:
    def __init__(self, trades, benchmark=None, excess=None):  # noqa: ANN001
        self.trades = trades
        self.benchmark_return = benchmark
        self.excess_return = excess
        self.total_return = Decimal("0.1")
        self.max_drawdown = Decimal("0.05")
        self.exposure = Decimal("0.5")
        self.turnover = Decimal("2")
        self.fees_paid = Decimal("1")
        self.sharpe_ratio = Decimal("1.5")


def test_an_invalid_dataset_is_invalid_data() -> None:
    from app.database.models import ExperimentStatus

    outcome = judge(
        _Outcome(ExperimentStatus.INVALID, invalid_reason="missing_intervals"),
        split_role="development",
    )
    assert outcome.verdict is ResearchVerdict.INVALID_DATA
    assert outcome.data_quality == "missing_intervals"


def test_no_trade_is_insufficient_not_refutation() -> None:
    from app.database.models import ExperimentStatus

    outcome = judge(
        _Outcome(ExperimentStatus.COMPLETED, metrics=_Metrics(0)), split_role="development"
    )
    assert outcome.verdict is ResearchVerdict.INSUFFICIENT_DATA
    assert "not evidence against it" in outcome.reason


def test_beating_the_benchmark_is_supported_in_sample() -> None:
    from app.database.models import ExperimentStatus

    outcome = judge(
        _Outcome(
            ExperimentStatus.COMPLETED,
            metrics=_Metrics(3, benchmark=Decimal("0.05"), excess=Decimal("0.05")),
        ),
        split_role="validation",
    )
    assert outcome.verdict is ResearchVerdict.SUPPORTED_IN_SAMPLE
    assert outcome.split_role == "validation"
    assert "in sample" in outcome.verdict.value.replace("_", " ")


def test_losing_to_the_benchmark_is_not_supported() -> None:
    from app.database.models import ExperimentStatus

    outcome = judge(
        _Outcome(
            ExperimentStatus.COMPLETED,
            metrics=_Metrics(3, benchmark=Decimal("0.5"), excess=Decimal("-0.4")),
        ),
        split_role="development",
    )
    assert outcome.verdict is ResearchVerdict.NOT_SUPPORTED


def test_matching_the_benchmark_exactly_is_not_support() -> None:
    from app.database.models import ExperimentStatus

    outcome = judge(
        _Outcome(
            ExperimentStatus.COMPLETED,
            metrics=_Metrics(3, benchmark=Decimal("0.1"), excess=Decimal("0")),
        ),
        split_role="development",
    )
    assert outcome.verdict is ResearchVerdict.NOT_SUPPORTED


def test_a_missing_benchmark_cannot_support_a_hypothesis() -> None:
    from app.database.models import ExperimentStatus

    outcome = judge(
        _Outcome(ExperimentStatus.COMPLETED, metrics=_Metrics(3)), split_role="development"
    )
    assert outcome.verdict is ResearchVerdict.INSUFFICIENT_DATA


def test_the_verdict_payload_carries_the_disclaimer() -> None:
    from app.database.models import ExperimentStatus

    payload = judge(
        _Outcome(ExperimentStatus.COMPLETED, metrics=_Metrics(0)), split_role="test"
    ).as_dict()
    assert payload["disclaimer"] == DISCLAIMER
    assert "Not a prediction" in DISCLAIMER
