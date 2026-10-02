"""Permanent regressions for the eleven Phase 5 findings, P5-01 … P5-11.

One group per defect, named after it. Each asserts the *property* the defect
broke rather than the example that exposed it, because the reviewer's own
matrices already pin the examples and a property survives a refactor.

The shared root cause is worth stating once: four of the eleven (P5-01,
P5-02, P5-03, P5-11) were the same mistake in different clothes - a derived
object was trusted at the moment it was *persisted*, having only been
checked at the moment it was *built*. The fix is one boundary,
:mod:`app.evaluation.trusted`, and most of the tests below are really tests
of that boundary.
"""

from __future__ import annotations

import copy
import uuid
from dataclasses import replace
from datetime import timedelta, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, Inexact, localcontext

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.models import (
    AnalysisReport,
    CollectionStatus,
    DataQualitySeverity,
    HypothesisEvaluation,
    OhlcvCandle,
    ReportKind,
    SelectionDecision,
    SelectionDecisionKind,
)
from app.evaluation.aggregate import (
    ComparabilityError,
    ExclusionAccountingError,
    ExclusionReason,
    aggregate_runs,
)
from app.evaluation.report import (
    IncompleteProvenanceError,
    ReportError,
    build_payload,
    canonical_json,
    persist_report,
    utc_text,
)
from app.evaluation.selection import (
    SelectionError,
    TestBudgetExceeded,
    candidate_from_hash,
    consultation_budget,
    rank_candidates,
    record_decision,
)
from app.evaluation.suitability import Suitability, SuitabilityCause, judge_suitability
from app.evaluation.trusted import TrustedEvidenceError
from app.research.service import evaluate_specification
from app.tracking.provenance import resolve_provenance
from tests.phase3_helpers import EXCHANGE, NOW, START, SYMBOL, TIMEFRAME
from tests.phase5_helpers import (
    AS_OF,
    CONFIG,
    PERIODS,
    add_collection_run,
    add_issue,
    pairs_for,
    research_history,
    transient_experiment,
)


def _candidate(session: Session, history: dict, role: str = "validation"):  # noqa: ANN202
    pairs = pairs_for(session, history["specification_hash"], role)
    return candidate_from_hash(
        session, history["specification_hash"], validation=aggregate_runs(pairs)
    )


def _payload(session: Session, history: dict, role: str = "validation", **kwargs):  # noqa: ANN202
    aggregate = aggregate_runs(pairs_for(session, history["specification_hash"], role))
    return build_payload(
        kind=ReportKind.WALK_FORWARD_SUMMARY,
        as_of=AS_OF,
        filters={},
        aggregates=[aggregate],
        **kwargs,
    )


def _ranking(candidate, as_of=AS_OF):  # noqa: ANN001, ANN202
    return rank_candidates(
        [candidate], as_of=as_of, comparability_key=candidate.validation.comparability_key
    )


def _held_out(session: Session, history: dict):  # noqa: ANN202
    return evaluate_specification(
        session,
        draft=history["draft"],
        stored_hypothesis=history["hypothesis"],
        stored_specification=history["proposal"].stored,
        split_role="test",
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )


def _nothing_written(session: Session) -> None:
    assert session.scalar(select(func.count()).select_from(AnalysisReport)) == 0
    assert session.scalar(select(func.count()).select_from(SelectionDecision)) == 0


# --- P5-01: the budget follows the evidence, not a flag ------------------


def test_p5_01_held_out_evidence_is_refused_without_any_flag(
    db_session: Session,
) -> None:
    """The payload cites test-role rows; no argument says so. It still refuses."""
    history = research_history(db_session)
    _held_out(db_session, history)
    db_session.commit()
    assert consultation_budget(db_session, history["specification_hash"]).used == 1

    with pytest.raises(TestBudgetExceeded):
        persist_report(db_session, _payload(db_session, history, "test"))
    db_session.rollback()
    _nothing_written(db_session)


def test_p5_01_a_supplied_hash_cannot_redirect_the_check(
    db_session: Session,
) -> None:
    """The hash checked is the evidence's, not the caller's."""
    history = research_history(db_session)
    _held_out(db_session, history)
    db_session.commit()

    with pytest.raises(TestBudgetExceeded):
        persist_report(
            db_session,
            _payload(db_session, history, "test"),
            uses_test_evidence=True,
            specification_hash="f" * 64,
        )
    db_session.rollback()
    _nothing_written(db_session)


def test_p5_01_a_stale_consultation_count_is_not_stored(
    db_session: Session,
) -> None:
    """The count written is re-read inside the transaction."""
    history = research_history(db_session)
    candidate = _candidate(db_session, history)
    assert candidate.test_consultations == 0
    _held_out(db_session, history)
    db_session.commit()

    decision = record_decision(
        db_session,
        ranking=_ranking(candidate),
        candidate=candidate,
        decision=SelectionDecisionKind.HELD,
        reason_code="qa",
    )
    db_session.commit()
    assert decision.test_consultations == 1


@pytest.mark.parametrize("budget", [0, 1, 2])
def test_p5_01_the_budget_value_is_honoured(db_session: Session, budget: int) -> None:
    settings = Settings(_env_file=None, max_test_consultations_per_specification=budget)
    history = research_history(db_session)
    for _ in range(budget):
        _held_out(db_session, history)
        db_session.commit()

    reading = consultation_budget(
        db_session, history["specification_hash"], settings=settings
    )
    assert reading.used == budget and reading.exhausted

    with pytest.raises(TestBudgetExceeded):
        persist_report(
            db_session,
            _payload(db_session, history),
            uses_test_evidence=True,
            specification_hash=history["specification_hash"],
            settings=settings,
        )
    db_session.rollback()
    _nothing_written(db_session)


# --- P5-02: the record is authoritative ---------------------------------


def test_p5_02_a_forged_metric_cannot_be_persisted(db_session: Session) -> None:
    history = research_history(db_session)
    genuine = aggregate_runs(pairs_for(db_session, history["specification_hash"], "validation"))
    forged = replace(genuine, compounded_excess_return=Decimal(999))

    with pytest.raises((TrustedEvidenceError, ReportError)):
        persist_report(
            db_session,
            build_payload(
                kind=ReportKind.WALK_FORWARD_SUMMARY,
                as_of=AS_OF,
                filters={},
                aggregates=[forged],
            ),
        )
    db_session.rollback()
    _nothing_written(db_session)


def test_p5_02_an_unpersisted_citation_cannot_be_persisted(
    db_session: Session,
) -> None:
    """A transient experiment is not evidence, however real its numbers look."""
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "validation")
    experiment, evaluation = pairs[0]
    ghost = transient_experiment(
        experiment,
        period_start=experiment.period_end,
        period_end=experiment.period_end + timedelta(hours=6),
    )
    aggregate = aggregate_runs([*pairs, (ghost, None)])

    with pytest.raises(TrustedEvidenceError):
        persist_report(
            db_session,
            build_payload(
                kind=ReportKind.WALK_FORWARD_SUMMARY,
                as_of=AS_OF,
                filters={},
                aggregates=[aggregate],
            ),
        )
    db_session.rollback()
    _nothing_written(db_session)


def test_p5_02_citation_columns_must_match_the_payload(db_session: Session) -> None:
    history = research_history(db_session)
    other = pairs_for(db_session, history["specification_hash"], "development")[0][0]

    with pytest.raises(TrustedEvidenceError):
        persist_report(
            db_session,
            _payload(db_session, history),
            cited_experiment_ids=[other.experiment_id],
        )
    db_session.rollback()
    _nothing_written(db_session)


def test_p5_02_a_forged_specification_hash_cannot_be_decided(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    candidate = _candidate(db_session, history)
    ranking = _ranking(candidate)

    with pytest.raises(TrustedEvidenceError):
        record_decision(
            db_session,
            ranking=ranking,
            candidate=replace(candidate, specification_hash="e" * 64),
            decision=SelectionDecisionKind.PROMOTED,
            reason_code="qa",
        )
    db_session.rollback()
    _nothing_written(db_session)


def test_p5_02_an_evaluation_cannot_vouch_for_another_experiment(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    validation = pairs_for(db_session, history["specification_hash"], "validation")[0]
    development = pairs_for(db_session, history["specification_hash"], "development")[0]
    mispaired = aggregate_runs([(development[0], validation[1])])

    with pytest.raises(TrustedEvidenceError):
        persist_report(
            db_session,
            build_payload(
                kind=ReportKind.WALK_FORWARD_SUMMARY,
                as_of=AS_OF,
                filters={},
                aggregates=[mispaired],
            ),
        )
    db_session.rollback()
    _nothing_written(db_session)


# --- P5-03: only genuine validation evidence ranks ----------------------


def test_p5_03_development_evidence_in_the_validation_slot_is_refused(
    db_session: Session,
) -> None:
    """The argument name is not evidence of the role."""
    history = research_history(db_session)
    development = aggregate_runs(
        pairs_for(db_session, history["specification_hash"], "development")
    )
    mislabelled = candidate_from_hash(
        db_session, history["specification_hash"], validation=development
    )
    with pytest.raises(SelectionError) as error:
        _ranking(mislabelled)
    assert error.value.reason.value == "evidence_role_not_validation"


def test_p5_03_held_out_evidence_in_the_validation_slot_is_refused(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    _held_out(db_session, history)
    db_session.commit()
    held_out = aggregate_runs(pairs_for(db_session, history["specification_hash"], "test"))
    candidate = replace(_candidate(db_session, history), validation=held_out)

    with pytest.raises(SelectionError) as error:
        _ranking(candidate)
    assert error.value.reason.value == "test_metrics_as_criterion"


def test_p5_03_absent_validation_is_unrankable_not_an_error(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    candidate = _candidate(db_session, history)
    development = aggregate_runs(
        pairs_for(db_session, history["specification_hash"], "development")
    )
    ranking = rank_candidates(
        [replace(candidate, validation=None, development=development)],
        as_of=AS_OF,
        comparability_key=candidate.validation.comparability_key,
    )
    assert not ranking.ranked
    assert len(ranking.unrankable) == 1


# --- P5-04: ordering is independent of the decimal context --------------


@pytest.mark.parametrize(
    "prec,rounding", [(6, ROUND_FLOOR), (9, ROUND_CEILING), (28, ROUND_FLOOR)]
)
def test_p5_04_close_values_order_the_same_in_any_context(
    db_session: Session, prec: int, rounding: str
) -> None:
    """Two values differing in the tenth digit must not compare equal."""
    history = research_history(db_session)
    base = _candidate(db_session, history)
    low = replace(
        base,
        specification_hash="a" * 64,
        validation=replace(base.validation, compounded_excess_return=Decimal("0.1234567891111")),
    )
    high = replace(
        base,
        specification_hash="b" * 64,
        validation=replace(base.validation, compounded_excess_return=Decimal("0.1234567892222")),
    )
    key = base.validation.comparability_key
    reference = rank_candidates([low, high], as_of=AS_OF, comparability_key=key)

    with localcontext() as context:
        context.prec = prec
        context.rounding = rounding
        context.clear_flags()
        before = repr(context)
        again = rank_candidates([high, low], as_of=AS_OF, comparability_key=key)
        assert repr(context) == before, "ranking touched the caller's context"

    assert again.ranked[0].candidate.specification_hash == "b" * 64
    assert again.as_dict() == reference.as_dict()


def test_p5_04_ranking_does_not_fire_the_callers_inexact_trap(
    db_session: Session,
) -> None:
    """A comparator compares; it does not compute, so no signal is raised."""
    history = research_history(db_session)
    candidate = _candidate(db_session, history)
    candidate = replace(
        candidate,
        validation=replace(candidate.validation, compounded_excess_return=Decimal(".123456789")),
    )
    with localcontext() as context:
        context.prec = 6
        context.traps[Inexact] = True
        assert _ranking(candidate).leader == candidate


# --- P5-05: optional versions are judged over the group -----------------


@pytest.mark.parametrize("field", ["validator_version", "compiler_version"])
def test_p5_05_two_stated_versions_are_refused_in_any_order(
    db_session: Session, field: str
) -> None:
    """A first row stating nothing must not mask a disagreement behind it."""
    history = research_history(db_session)
    experiment, evaluation = pairs_for(
        db_session, history["specification_hash"], "validation"
    )[0]

    def evaluation_with(value: str):  # noqa: ANN202
        # A *detached* clone: copying the ORM instance would leave the
        # session holding a dirty row it must then refuse to flush, because
        # evaluations are append-only.
        fields = {
            column.key: copy.deepcopy(getattr(evaluation, column.key))
            for column in evaluation.__table__.columns
            if column.key not in ("id", "created_at")
        }
        fields["evaluation_id"] = str(uuid.uuid4())
        fields[field] = value
        return HypothesisEvaluation(**fields)

    source = [
        (experiment, None),
        (transient_experiment(experiment), evaluation_with("v1")),
        (transient_experiment(experiment), evaluation_with("v2")),
    ]
    for order in ([0, 1, 2], [2, 1, 0], [1, 0, 2]):
        with pytest.raises(ComparabilityError):
            aggregate_runs([source[index] for index in order])


# --- P5-06: provenance completeness ------------------------------------


def test_p5_06_one_unlinked_candle_makes_the_chain_incomplete(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    run = add_collection_run(db_session)
    db_session.execute(update(OhlcvCandle).values(collection_run_id=run.id))
    db_session.commit()
    evaluation = pairs_for(db_session, history["specification_hash"], "validation")[0][1]
    assert resolve_provenance(db_session, evaluation_id=evaluation.evaluation_id).complete

    first = db_session.execute(
        select(OhlcvCandle).where(OhlcvCandle.open_time == PERIODS[1].start)
    ).scalar_one()
    db_session.execute(
        update(OhlcvCandle).where(OhlcvCandle.id == first.id).values(collection_run_id=None)
    )
    db_session.commit()

    chain = resolve_provenance(db_session, evaluation_id=evaluation.evaluation_id)
    assert not chain.complete
    assert "collection_runs" in chain.missing


def test_p5_06_a_missing_candle_makes_the_chain_incomplete(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    run = add_collection_run(db_session)
    db_session.execute(update(OhlcvCandle).values(collection_run_id=run.id))
    db_session.commit()
    evaluation = pairs_for(db_session, history["specification_hash"], "validation")[0][1]

    first = db_session.execute(
        select(OhlcvCandle).where(OhlcvCandle.open_time == PERIODS[1].start)
    ).scalar_one()
    db_session.delete(first)
    db_session.commit()

    chain = resolve_provenance(db_session, evaluation_id=evaluation.evaluation_id)
    assert not chain.complete
    assert "candles" in chain.missing


def test_p5_06_a_chain_for_another_result_does_not_satisfy_a_report(
    db_session: Session,
) -> None:
    """Complete provenance for a different aggregate proves nothing here."""
    history = research_history(db_session)
    run = add_collection_run(db_session)
    db_session.execute(update(OhlcvCandle).values(collection_run_id=run.id))
    # Unlink only the validation window; development stays complete.
    db_session.execute(
        update(OhlcvCandle)
        .where(OhlcvCandle.open_time >= PERIODS[1].start)
        .values(collection_run_id=None)
    )
    db_session.commit()

    development = pairs_for(db_session, history["specification_hash"], "development")[0]
    chain = resolve_provenance(db_session, evaluation_id=development[1].evaluation_id)
    assert chain.complete

    with pytest.raises(IncompleteProvenanceError):
        persist_report(
            db_session,
            _payload(
                db_session,
                history,
                "validation",
                provenance=[chain],
                require_complete_provenance=True,
            ),
        )
    db_session.rollback()
    _nothing_written(db_session)


# --- P5-07: suitability windows and coverage ----------------------------


def test_p5_07_an_issue_at_the_exclusive_end_belongs_to_the_next_window(
    db_session: Session,
) -> None:
    research_history(db_session)
    add_collection_run(db_session)
    add_issue(db_session, severity=DataQualitySeverity.REJECTED, open_time=PERIODS[1].end)

    judgement = judge_suitability(
        db_session,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        window_start=PERIODS[1].start,
        window_end=PERIODS[1].end,
    )
    assert judgement.judgement is Suitability.USABLE


def test_p5_07_a_window_the_data_does_not_cover_is_unusable(
    db_session: Session,
) -> None:
    """A few hours of candles do not make a thirty-day window usable."""
    research_history(db_session)
    add_collection_run(db_session)

    judgement = judge_suitability(
        db_session,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        window_start=START,
        window_end=START + timedelta(days=30),
    )
    assert judgement.candles > 0
    assert judgement.judgement is Suitability.UNUSABLE
    assert judgement.cause is SuitabilityCause.INSUFFICIENT_COVERAGE
    assert judgement.expected_candles == 720


def test_p5_07_full_coverage_is_usable(db_session: Session) -> None:
    research_history(db_session)
    add_collection_run(db_session)
    judgement = judge_suitability(
        db_session,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        window_start=PERIODS[1].start,
        window_end=PERIODS[1].end,
    )
    assert judgement.candles == judgement.expected_candles
    assert judgement.judgement is Suitability.USABLE


# --- P5-08: nothing is dropped without an account -----------------------


def test_p5_08_an_evaluation_without_an_experiment_is_an_exclusion(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "validation")
    aggregate = aggregate_runs([*pairs, (None, pairs[0][1])])

    assert aggregate.candidate_count == len(pairs) + 1
    assert aggregate.excluded_count == 1
    assert aggregate.exclusions[0].reason is ExclusionReason.EXPERIMENT_ABSENT
    assert aggregate.exclusions[0].evaluation_ids == (pairs[0][1].evaluation_id,)


def test_p5_08_an_exclusion_cannot_lose_its_ids(db_session: Session) -> None:
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "validation")
    experiment, evaluation = pairs[0]
    aggregate = aggregate_runs(
        [*pairs, (transient_experiment(experiment, status="invalid"), evaluation)]
    )
    assert aggregate.excluded_count == 1

    with pytest.raises(ExclusionAccountingError):
        replace(
            aggregate,
            excluded_experiment_ids=(),
            exclusions=(replace(aggregate.exclusions[0], experiment_ids=()),),
        )


def test_p5_08_unusable_evidence_does_not_enter_the_numbers(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    add_collection_run(db_session, status=CollectionStatus.FAILED)
    db_session.commit()

    from fastapi.testclient import TestClient

    from app.api.app import create_app
    from app.api.dependencies import get_db

    app = create_app(Settings(_env_file=None))
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as client:
        response = client.get(
            "/research/aggregates",
            params={"specification_hash": history["specification_hash"]},
        )
    assert response.status_code in (200, 409)
    if response.status_code == 200:
        accounting = response.json()["accounting"]
        assert accounting["included_count"] == 0
        assert accounting["excluded_count"] >= 1


# --- P5-09: canonical encoding -----------------------------------------


def test_p5_09_the_same_instant_has_one_identity(db_session: Session) -> None:
    history = research_history(db_session)
    aggregate = aggregate_runs(pairs_for(db_session, history["specification_hash"], "validation"))
    utc = build_payload(
        kind=ReportKind.WALK_FORWARD_SUMMARY, as_of=AS_OF, filters={}, aggregates=[aggregate]
    )
    shifted = build_payload(
        kind=ReportKind.WALK_FORWARD_SUMMARY,
        as_of=AS_OF.astimezone(timezone(timedelta(hours=3))),
        filters={},
        aggregates=[aggregate],
    )
    assert utc.digest == shifted.digest
    assert shifted.body["as_of"].endswith("+00:00")
    assert utc_text(AS_OF) == utc.body["as_of"]
    assert "null" in canonical_json(utc.body)


def test_p5_09_a_float_written_after_the_build_is_refused(
    db_session: Session,
) -> None:
    """The body is revalidated at persistence, not merely at construction."""
    history = research_history(db_session)
    payload = _payload(db_session, history)
    payload.body["aggregates"][0]["statistics"]["compounded_excess_return"] = 0.25

    with pytest.raises(ReportError):
        persist_report(db_session, payload)
    db_session.rollback()
    _nothing_written(db_session)


# --- P5-10: as_of covers every section ---------------------------------


def test_p5_10_a_ranking_only_report_enforces_as_of(db_session: Session) -> None:
    history = research_history(db_session)
    candidate = _candidate(db_session, history)
    before = candidate.validation.windows[0].period_start - timedelta(days=1)

    with pytest.raises((SelectionError, ReportError)):
        ranking = _ranking(candidate, as_of=before)
        persist_report(
            db_session,
            build_payload(
                kind=ReportKind.SELECTION_RANKING,
                as_of=before,
                filters={},
                ranking=ranking,
            ),
        )
    db_session.rollback()
    _nothing_written(db_session)


# --- P5-11: references are checked on both engines ---------------------


@pytest.mark.parametrize("field", ["hypothesis_version", "specification_version"])
def test_p5_11_a_nonexistent_version_is_refused_before_insert(
    db_session: Session, field: str
) -> None:
    """The check is in the service, so SQLite refuses what PostgreSQL refuses."""
    history = research_history(db_session)
    candidate = _candidate(db_session, history)
    ranking = _ranking(candidate)

    with pytest.raises(TrustedEvidenceError):
        record_decision(
            db_session,
            ranking=ranking,
            candidate=replace(candidate, **{field: 999}),
            decision=SelectionDecisionKind.HELD,
            reason_code="qa",
        )
    db_session.rollback()
    _nothing_written(db_session)


def test_p5_11_a_missing_report_reference_is_refused(db_session: Session) -> None:
    history = research_history(db_session)
    candidate = _candidate(db_session, history)

    with pytest.raises(SelectionError):
        record_decision(
            db_session,
            ranking=_ranking(candidate),
            candidate=candidate,
            decision=SelectionDecisionKind.HELD,
            reason_code="qa",
            report_id=str(uuid.uuid4()),
        )
    db_session.rollback()
    _nothing_written(db_session)


# --- the honest path still works --------------------------------------


def test_the_genuine_path_is_unaffected(db_session: Session) -> None:
    """Every gate above refuses something; none of them refuses the real thing."""
    history = research_history(db_session)
    candidate = _candidate(db_session, history)
    report = persist_report(db_session, _payload(db_session, history))
    decision = record_decision(
        db_session,
        ranking=_ranking(candidate),
        candidate=candidate,
        decision=SelectionDecisionKind.PROMOTED,
        reason_code="best_validation_excess_return",
        report_id=report.report_id,
    )
    db_session.commit()

    assert report.report_hash and decision.decision_id
    assert decision.test_consultations == 0
    assert decision.evidence["validation"]["included_experiment_ids"] == list(
        candidate.validation.included_experiment_ids
    )
    assert report.cited_experiment_ids == report.payload["citations"]["experiment_ids"]
