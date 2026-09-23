"""The seventeen Phase 5 acceptance criteria, plus the approval's cases A-J.

One test (or one parametrised group) per criterion in docs/phase-5.md §16,
named after it, so a reviewer can check the list rather than infer it. The
PostgreSQL halves - the server-side triggers, the migration chain, the
foreign keys - are in ``tests/integration/test_phase5_postgres.py``.

Each test asserts the *property* rather than the example that motivated it,
because a property survives a refactor and an example does not.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import timedelta
from decimal import Context, Decimal, localcontext
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import (
    AnalysisReport,
    CollectionStatus,
    DataQualityKind,
    DataQualitySeverity,
    DecidedBy,
    Experiment,
    HypothesisEvaluation,
    ReportKind,
    SelectionDecision,
    SelectionDecisionKind,
)
from app.evaluation.aggregate import (
    AGGREGATOR_VERSION,
    Aggregate,
    AggregationError,
    ComparabilityError,
    Exclusion,
    ExclusionAccountingError,
    ExclusionReason,
    WindowOverlapError,
    aggregate_runs,
)
from app.evaluation.report import (
    IncompleteProvenanceError,
    ReportError,
    build_payload,
    canonical_json,
    persist_report,
    report_hash,
    verify_report,
)
from app.evaluation.selection import (
    DEFAULT_RANKING_CRITERION,
    RANKING_CRITERIA,
    SelectionError,
    TestBudgetExceeded,
    UnrankableReason,
    authorise_test_consultation,
    candidate_from_hash,
    consultation_budget,
    rank_candidates,
    record_decision,
)
from app.evaluation.suitability import Suitability, SuitabilityCause, judge_suitability
from app.tracking import repository as tracking
from app.tracking.provenance import resolve_provenance
from tests.phase3_helpers import EXCHANGE, SYMBOL, TIMEFRAME
from tests.phase5_helpers import (
    AS_OF,
    PERIODS,
    add_collection_run,
    add_issue,
    incomplete_experiment,
    pairs_for,
    research_history,
    transient_experiment,
)

#: The hostile ambient decimal contexts Phase 3's P3R round established. A
#: report's numbers - and its *spelling* of them - must not move under any of
#: these, and none of them may be mutated by a Phase 5 call.
HOSTILE_CONTEXTS = (
    {"prec": 6},
    {"prec": 9},
    {"prec": 28},
    {"prec": 60},
    {"prec": 6, "Emax": 9, "Emin": -9},
    {"capitals": 0},
    {"prec": 1},
)


def _validation_candidate(session: Session, history: dict, *, with_validation: bool = True):  # noqa: ANN202
    validation = None
    if with_validation:
        pairs = pairs_for(session, history["specification_hash"], "validation")
        validation = aggregate_runs(pairs) if pairs else None
    development_pairs = pairs_for(session, history["specification_hash"], "development")
    development = aggregate_runs(development_pairs) if development_pairs else None
    return candidate_from_hash(
        session,
        history["specification_hash"],
        validation=validation,
        development=development,
    )


def _payload(session: Session, history: dict):  # noqa: ANN202
    pairs = pairs_for(session, history["specification_hash"], "development")
    aggregate = aggregate_runs(pairs)
    judgement = judge_suitability(
        session,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        window_start=PERIODS[0].start,
        # The cited experiment's own window (P5B-01): a suitability claim
        # attached to a persisted experiment must describe that experiment's
        # window. The free-standing judge_suitability tests further down keep
        # their arbitrary windows, which is exactly the distinction the rule
        # draws - a query about any window is not a claim about a run.
        window_end=PERIODS[0].end,
    )
    return build_payload(
        kind=ReportKind.WALK_FORWARD_SUMMARY,
        as_of=AS_OF,
        filters=tracking.ExperimentFilter(exchange=EXCHANGE, symbol=SYMBOL).as_dict(),
        aggregates=[aggregate],
        suitability=[judgement],
    )


# --- 1. deterministic reports --------------------------------------------


def test_criterion_01_identical_requests_produce_identical_bytes(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    first = _payload(db_session, history)
    second = _payload(db_session, history)
    assert canonical_json(first.body) == canonical_json(second.body)
    assert first.digest == second.digest == report_hash(first.body)


@pytest.mark.parametrize("settings_map", HOSTILE_CONTEXTS)
def test_criterion_01_identical_under_hostile_decimal_contexts(
    db_session: Session, settings_map: dict
) -> None:
    """And the caller's context is neither consulted nor mutated."""
    history = research_history(db_session)
    reference = _payload(db_session, history)

    with localcontext() as context:
        for key, value in settings_map.items():
            setattr(context, key, value)
        before = (
            context.prec,
            context.rounding,
            context.Emin,
            context.Emax,
            context.capitals,
            dict(context.flags),
        )
        again = _payload(db_session, history)
        after = (
            context.prec,
            context.rounding,
            context.Emin,
            context.Emax,
            context.capitals,
            dict(context.flags),
        )

    assert again.digest == reference.digest
    assert canonical_json(again.body) == canonical_json(reference.body)
    assert before == after, "the caller's decimal context was mutated"


def test_criterion_01_identical_across_a_fresh_process(
    db_session: Session, tmp_path
) -> None:
    """The hash must not depend on anything living in this interpreter."""
    history = research_history(db_session)
    db_session.commit()
    reference = _payload(db_session, history).digest

    url = str(db_session.get_bind().url)
    script = tmp_path / "rehash.py"
    script.write_text(
        "import json\n"
        "from datetime import timedelta\n"
        "from sqlalchemy import create_engine\n"
        "from sqlalchemy.orm import Session\n"
        "from app.database.models import ReportKind\n"
        "from app.evaluation.aggregate import aggregate_runs\n"
        "from app.evaluation.report import build_payload\n"
        "from app.evaluation.suitability import judge_suitability\n"
        "from app.tracking import repository as tracking\n"
        "from tests.phase3_helpers import EXCHANGE, SYMBOL, TIMEFRAME\n"
        "from tests.phase5_helpers import AS_OF, PERIODS, pairs_for\n"
        f"engine = create_engine({url!r})\n"
        "with Session(engine) as session:\n"
        f"    pairs = pairs_for(session, {history['specification_hash']!r}, 'development')\n"
        "    aggregate = aggregate_runs(pairs)\n"
        "    judgement = judge_suitability(session, exchange=EXCHANGE, symbol=SYMBOL,\n"
        "        timeframe=TIMEFRAME, window_start=PERIODS[0].start,\n"
        "        window_end=PERIODS[0].end)\n"
        "    payload = build_payload(kind=ReportKind.WALK_FORWARD_SUMMARY, as_of=AS_OF,\n"
        "        filters=tracking.ExperimentFilter(exchange=EXCHANGE, symbol=SYMBOL).as_dict(),\n"
        "        aggregates=[aggregate], suitability=[judgement])\n"
        "    print(payload.digest)\n",
        encoding="utf-8",
    )
    root = Path(__file__).resolve().parents[2]
    environment = dict(os.environ, PYTHONPATH=str(root))
    completed = subprocess.run(  # noqa: S603
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(root),
        env=environment,
    )
    assert completed.stdout.strip().splitlines()[-1] == reference


# --- 2. recomputation from cited rows ------------------------------------


def test_criterion_02_an_aggregate_recomputes_from_its_citations(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "development")
    aggregate = aggregate_runs(pairs)

    rebuilt_pairs = []
    for experiment_id in aggregate.included_experiment_ids:
        experiment = tracking.experiment_by_id(db_session, experiment_id)
        assert experiment is not None
        evaluation = db_session.execute(
            select(HypothesisEvaluation).where(
                HypothesisEvaluation.experiment_id == experiment_id
            )
        ).scalar_one_or_none()
        rebuilt_pairs.append((experiment, evaluation))

    rebuilt = aggregate_runs(rebuilt_pairs)
    assert rebuilt.as_dict() == aggregate.as_dict()


# --- 3. comparability mismatch refusal (also case G) ---------------------


@pytest.mark.parametrize(
    "field,value",
    [
        ("symbol", "OTHER/USDT"),
        ("exchange", "other-venue"),
        ("timeframe", "4h"),
        ("config_hash", "f" * 64),
        ("engine", "other-engine"),
        ("fee_bps", Decimal(25)),
        ("slippage_bps", Decimal(50)),
        ("dataset_fingerprint", "a" * 64),
    ],
)
def test_criterion_03_case_g_comparability_mismatch_is_refused(
    db_session: Session, field: str, value: object
) -> None:
    """Refused, with the disagreeing field named, and no Phase 5 row written."""
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "development")
    experiment, evaluation = pairs[0]
    stranger = transient_experiment(experiment, **{field: value})

    before_reports = db_session.execute(select(AnalysisReport)).scalars().all()
    before_decisions = db_session.execute(select(SelectionDecision)).scalars().all()

    with pytest.raises(ComparabilityError) as error:
        aggregate_runs([(experiment, evaluation), (stranger, evaluation)])
    assert error.value.reason == "comparability_mismatch"
    assert error.value.fields

    assert db_session.execute(select(AnalysisReport)).scalars().all() == before_reports
    assert db_session.execute(select(SelectionDecision)).scalars().all() == before_decisions


def test_criterion_03_a_matching_group_aggregates(db_session: Session) -> None:
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "development")
    aggregate = aggregate_runs(pairs)
    assert aggregate.included_count == len(pairs)
    assert aggregate.comparability_key.symbol == SYMBOL


# --- 4. exclusion accounting (also case H) -------------------------------


def test_criterion_04_case_h_every_exclusion_is_counted_and_reasoned(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "development")
    experiment, evaluation = pairs[0]
    # Two transient runs that must be excluded for two different reasons.
    not_completed = incomplete_experiment(experiment)
    no_metrics = transient_experiment(experiment, metrics=None)

    aggregate = aggregate_runs(
        [*pairs, (not_completed, None), (no_metrics, None)]
    )
    assert aggregate.candidate_count == len(pairs) + 2
    assert aggregate.included_count == len(pairs)
    assert aggregate.excluded_count == 2
    reasons = {item.reason for item in aggregate.exclusions}
    assert reasons == {
        ExclusionReason.EXPERIMENT_NOT_COMPLETED,
        ExclusionReason.METRICS_ABSENT,
    }
    assert sum(item.count for item in aggregate.exclusions) == 2
    assert set(aggregate.excluded_experiment_ids) == {
        not_completed.experiment_id,
        no_metrics.experiment_id,
    }
    # Reported in a deterministic order, twice.
    repeated = aggregate_runs([*pairs, (not_completed, None), (no_metrics, None)])
    assert [item.reason for item in aggregate.exclusions] == [
        item.reason for item in repeated.exclusions
    ]


def test_criterion_04_unbalanced_accounting_cannot_be_constructed() -> None:
    """The aggregate asserts its own books; a mismatch is not constructible."""
    with pytest.raises(ExclusionAccountingError):
        Aggregate(
            comparability_key=None,  # type: ignore[arg-type]
            split_roles=(),
            windows=(),
            candidate_count=3,
            included_count=1,
            excluded_count=1,
            exclusions=(
                Exclusion(ExclusionReason.METRICS_ABSENT, 1, ("a",), ()),
            ),
            included_experiment_ids=("a",),
            included_evaluation_ids=(),
            excluded_experiment_ids=("b",),
            excluded_evaluation_ids=(),
            compounded_total_return=None,
            compounded_benchmark_return=None,
            compounded_excess_return=None,
            mean_excess_return=None,
            stdev_excess_return=None,
            sign_stability=None,
            first_half_excess_return=None,
            second_half_excess_return=None,
            mean_sharpe_ratio=None,
            undefined_inputs={},
            trades=0,
        )


def test_criterion_04_unusable_suitability_is_an_accounted_exclusion(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "development")
    aggregate = aggregate_runs(
        pairs, unusable_experiment_ids=frozenset({pairs[0][0].experiment_id})
    )
    assert aggregate.excluded_count == 1
    assert aggregate.exclusions[0].reason is ExclusionReason.SUITABILITY_UNUSABLE


# --- 5. no ranking by TEST metrics (also case F) -------------------------


@pytest.mark.parametrize(
    "criterion",
    [
        "test_compounded_excess_return",
        "test_sign_stability",
        "compounded_excess_return_test",
    ],
)
def test_criterion_05_case_f_test_metrics_cannot_be_a_criterion(
    db_session: Session, criterion: str
) -> None:
    history = research_history(db_session)
    candidate = _validation_candidate(db_session, history)
    with pytest.raises(SelectionError) as error:
        rank_candidates(
            [candidate],
            as_of=AS_OF,
            comparability_key=candidate.validation.comparability_key,
            criterion=criterion,
        )
    assert error.value.reason.value == "test_metrics_as_criterion"


def test_criterion_05_case_f_test_evidence_cannot_be_ranked(
    db_session: Session,
) -> None:
    """Arriving with test-role evidence is the other door, and it is shut."""
    history = research_history(db_session, roles=("development", "validation", "test"))
    pairs = pairs_for(db_session, history["specification_hash"], "test")
    test_aggregate = aggregate_runs(pairs)
    candidate = _validation_candidate(db_session, history)
    smuggled = type(candidate)(
        specification_hash=candidate.specification_hash,
        specification_id=candidate.specification_id,
        specification_version=candidate.specification_version,
        hypothesis_id=candidate.hypothesis_id,
        hypothesis_version=candidate.hypothesis_version,
        validation=test_aggregate,
        development=None,
        test_consultations=candidate.test_consultations,
    )
    with pytest.raises(SelectionError) as error:
        rank_candidates(
            [smuggled],
            as_of=AS_OF,
            comparability_key=test_aggregate.comparability_key,
        )
    assert error.value.reason.value == "test_metrics_as_criterion"


def test_criterion_05_the_only_shipped_criterion_is_validation() -> None:
    assert set(RANKING_CRITERIA) == {DEFAULT_RANKING_CRITERION}
    assert DEFAULT_RANKING_CRITERION.startswith("validation_")


# --- 6. the test budget (also case A) ------------------------------------


def test_criterion_06_the_budget_is_derived_not_stored(db_session: Session) -> None:
    history = research_history(db_session, roles=("development",))
    reading = consultation_budget(db_session, history["specification_hash"])
    assert reading.used == 0
    assert reading.budget == 1
    assert authorise_test_consultation(db_session, history["specification_hash"])


def test_criterion_06_case_a_a_phase4_test_run_spends_the_budget(
    db_session: Session,
) -> None:
    """Case A: the evaluation was created by a low-level Phase 4 call.

    Phase 5 is not wired into Phase 4 and does not want to be. What closes
    the loop is that the count is *derived*: the evaluation that call created
    lands in the same ledger, so the next Phase 5 report, ranking or decision
    that leans on it is refused.
    """
    history = research_history(
        db_session, roles=("development", "validation", "test")
    )
    specification_hash = history["specification_hash"]

    reading = consultation_budget(db_session, specification_hash)
    assert reading.used == 1, "the Phase 4 call should have spent the budget"
    assert reading.exhausted

    with pytest.raises(TestBudgetExceeded) as error:
        authorise_test_consultation(db_session, specification_hash)
    assert error.value.reason.value == "test_budget_exceeded"

    # A test-dependent report is refused, and no row is written.
    before = db_session.execute(select(AnalysisReport)).scalars().all()
    payload = _payload(db_session, history)
    with pytest.raises(TestBudgetExceeded):
        persist_report(
            db_session,
            payload,
            uses_test_evidence=True,
            specification_hash=specification_hash,
        )
    db_session.rollback()
    assert db_session.execute(select(AnalysisReport)).scalars().all() == before

    # And so is a decision resting on it.
    candidate = _validation_candidate(db_session, history)
    ranking = rank_candidates(
        [candidate], as_of=AS_OF, comparability_key=candidate.validation.comparability_key
    )
    with pytest.raises(TestBudgetExceeded):
        record_decision(
            db_session,
            ranking=ranking,
            candidate=candidate,
            decision=SelectionDecisionKind.PROMOTED,
            reason_code="beat_the_benchmark",
            uses_test_evidence=True,
        )
    db_session.rollback()
    assert db_session.execute(select(SelectionDecision)).scalars().all() == []


def test_criterion_06_a_test_report_must_name_the_specification(
    db_session: Session,
) -> None:
    """``uses_test_evidence`` without a hash cannot skip the check."""
    history = research_history(db_session)
    payload = _payload(db_session, history)
    with pytest.raises(ReportError) as error:
        persist_report(db_session, payload, uses_test_evidence=True)
    assert error.value.reason == "test_budget_unverifiable"


# --- 7. window overlap ---------------------------------------------------


def test_criterion_07_overlapping_windows_are_refused(db_session: Session) -> None:
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "development")
    experiment, evaluation = pairs[0]
    assert experiment.period_start is not None and experiment.period_end is not None
    overlapping = transient_experiment(
        experiment,
        period_start=experiment.period_start + timedelta(hours=1),
        period_end=experiment.period_end + timedelta(hours=1),
    )
    with pytest.raises(WindowOverlapError) as error:
        aggregate_runs([(experiment, evaluation), (overlapping, evaluation)])
    assert error.value.reason == "window_overlap"


def test_criterion_07_a_backwards_window_is_refused(db_session: Session) -> None:
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "development")
    experiment, evaluation = pairs[0]
    backwards = transient_experiment(
        experiment,
        period_start=experiment.period_end + timedelta(hours=5),
        period_end=experiment.period_end + timedelta(hours=5),
    )
    with pytest.raises(WindowOverlapError):
        aggregate_runs([(experiment, evaluation), (backwards, evaluation)])


# --- 8. undefined metrics stay undefined ---------------------------------


def test_criterion_08_none_never_becomes_zero(db_session: Session) -> None:
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "development")
    experiment, evaluation = pairs[0]
    metrics = dict(experiment.metrics or {})
    metrics["excess_return"] = None
    metrics["sharpe_ratio"] = None
    undefined = transient_experiment(
        experiment,
        metrics=metrics,
        experiment_id=str(uuid.uuid4()),
        period_start=experiment.period_end + timedelta(hours=1),
        period_end=experiment.period_end + timedelta(hours=7),
    )
    aggregate = aggregate_runs([(experiment, evaluation), (undefined, None)])

    assert aggregate.compounded_excess_return is None
    assert aggregate.mean_excess_return is None
    assert aggregate.sign_stability is None
    assert aggregate.mean_sharpe_ratio is None
    assert aggregate.undefined_inputs["excess_return"] == 1
    body = aggregate.as_dict()
    assert body["statistics"]["compounded_excess_return"] is None
    assert body["statistics"]["sign_stability"] is None


def test_criterion_08_an_undefined_criterion_is_unrankable(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    candidate = _validation_candidate(db_session, history)
    pairs = pairs_for(db_session, history["specification_hash"], "validation")
    experiment, evaluation = pairs[0]
    metrics = dict(experiment.metrics or {})
    metrics["excess_return"] = None
    doctored = transient_experiment(experiment, metrics=metrics)
    blank = aggregate_runs([(doctored, evaluation)])
    smuggled = type(candidate)(
        specification_hash=candidate.specification_hash,
        specification_id=candidate.specification_id,
        specification_version=candidate.specification_version,
        hypothesis_id=candidate.hypothesis_id,
        hypothesis_version=candidate.hypothesis_version,
        validation=blank,
        development=None,
        test_consultations=0,
    )
    ranking = rank_candidates(
        [smuggled], as_of=AS_OF, comparability_key=blank.comparability_key
    )
    assert not ranking.ranked
    assert ranking.unrankable[0].unrankable_reason is UnrankableReason.CRITERION_UNDEFINED


# --- 9. provenance (also case J) -----------------------------------------


def test_criterion_09_case_j_a_complete_chain_resolves(db_session: Session) -> None:
    history = research_history(db_session)
    run = add_collection_run(db_session)
    # Link the stored candles to that run, as a collector would have.
    from app.database.models import OhlcvCandle

    for candle in db_session.execute(select(OhlcvCandle)).scalars():
        candle.collection_run_id = run.id
    db_session.flush()

    result = history["results"][0]
    chain = resolve_provenance(db_session, evaluation_id=result.evaluation_id)
    assert chain.complete, chain.missing
    names = [link.name for link in chain.links]
    assert names == [
        "evaluation",
        "experiment",
        "config_hash",
        "dataset_fingerprint",
        "candles",
        "collection_runs",
        "data_quality_issues",
    ]


def test_criterion_09_case_j_a_missing_link_is_named_not_guessed(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    result = history["results"][0]
    chain = resolve_provenance(db_session, evaluation_id=result.evaluation_id)
    # No collection run was seeded, so the candles cannot name their request.
    assert not chain.complete
    assert "collection_runs" in chain.missing
    reasons = {link.reason for link in chain.links if not link.resolved}
    assert reasons == {"candles_not_linked_to_a_run"}


def test_criterion_09_case_j_an_absent_subject_refuses(db_session: Session) -> None:
    chain = resolve_provenance(db_session, experiment_id=str(uuid.uuid4()))
    assert not chain.complete
    assert chain.missing[0] == "experiment"


def test_criterion_09_case_j_a_report_requiring_provenance_refuses(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    result = history["results"][0]
    chain = resolve_provenance(db_session, evaluation_id=result.evaluation_id)
    assert not chain.complete

    with pytest.raises(IncompleteProvenanceError) as error:
        build_payload(
            kind=ReportKind.PROVENANCE,
            as_of=AS_OF,
            filters={},
            provenance=[chain],
            require_complete_provenance=True,
        )
    assert error.value.reason == "incomplete_provenance"
    assert "collection_runs" in error.value.missing


# --- 10. three-valued suitability (also case B) --------------------------


def test_criterion_10_case_b_usable_requires_a_successful_run(
    db_session: Session,
) -> None:
    research_history(db_session)
    add_collection_run(db_session, status=CollectionStatus.SUCCEEDED)
    judgement = judge_suitability(
        session=db_session,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        window_start=PERIODS[0].start,
        window_end=PERIODS[0].end - timedelta(hours=1),
    )
    assert judgement.judgement is Suitability.USABLE
    assert judgement.cause is SuitabilityCause.NONE
    assert judgement.cited_collection_run_ids


def test_criterion_10_case_b_a_warning_is_imperfect(db_session: Session) -> None:
    research_history(db_session)
    run = add_collection_run(db_session, status=CollectionStatus.SUCCEEDED)
    add_issue(
        db_session,
        severity=DataQualitySeverity.WARNING,
        kind=DataQualityKind.MISSING_INTERVAL,
        open_time=PERIODS[0].start,
        run=run,
    )
    judgement = judge_suitability(
        session=db_session,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        window_start=PERIODS[0].start,
        window_end=PERIODS[0].end - timedelta(hours=1),
    )
    assert judgement.judgement is Suitability.IMPERFECT
    assert judgement.cause is SuitabilityCause.INCOMPLETE_COLLECTION
    assert judgement.cited_issue_ids


def test_criterion_10_case_b_a_partial_run_is_imperfect(db_session: Session) -> None:
    research_history(db_session)
    add_collection_run(db_session, status=CollectionStatus.PARTIAL)
    judgement = judge_suitability(
        session=db_session,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        window_start=PERIODS[0].start,
        window_end=PERIODS[0].end - timedelta(hours=1),
    )
    assert judgement.judgement is Suitability.IMPERFECT


@pytest.mark.parametrize(
    "seed,expected_cause",
    [
        ("rejected_issue", SuitabilityCause.REJECTED_DATA),
        ("failed_run", SuitabilityCause.COLLECTION_FAILURE),
    ],
)
def test_criterion_10_case_b_unusable_follows_recorded_severity(
    db_session: Session, seed: str, expected_cause: SuitabilityCause
) -> None:
    research_history(db_session)
    if seed == "rejected_issue":
        add_collection_run(db_session, status=CollectionStatus.SUCCEEDED)
        add_issue(
            db_session,
            severity=DataQualitySeverity.REJECTED,
            open_time=PERIODS[0].start,
        )
    else:
        add_collection_run(db_session, status=CollectionStatus.FAILED)

    judgement = judge_suitability(
        session=db_session,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        window_start=PERIODS[0].start,
        window_end=PERIODS[0].end - timedelta(hours=1),
    )
    assert judgement.judgement is Suitability.UNUSABLE
    assert judgement.cause is expected_cause


def test_criterion_10_case_b_an_unexplained_gap_is_unknown_not_delisting(
    db_session: Session,
) -> None:
    """The cause a record does not contain is ``unknown``. Never invented."""
    judgement = judge_suitability(
        session=db_session,
        exchange=EXCHANGE,
        symbol="NEVER/LISTED",
        timeframe=TIMEFRAME,
        window_start=PERIODS[0].start,
        window_end=PERIODS[0].end,
    )
    assert judgement.judgement is Suitability.UNUSABLE
    assert judgement.cause is SuitabilityCause.UNKNOWN
    assert judgement.cause.value not in {"delisting", "outage"}


def test_criterion_10_suitability_never_writes(db_session: Session) -> None:
    """Classify, never mutate: the candle count is the same afterwards."""
    from app.database.models import OhlcvCandle

    research_history(db_session)
    before = len(db_session.execute(select(OhlcvCandle)).scalars().all())
    judge_suitability(
        session=db_session,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        window_start=PERIODS[0].start,
        window_end=PERIODS[0].end,
    )
    assert len(db_session.execute(select(OhlcvCandle)).scalars().all()) == before


# --- 11. no writes to accepted tables ------------------------------------


def test_criterion_11_phase5_writes_only_its_own_tables(db_session: Session) -> None:
    history = research_history(db_session)
    experiments_before = {
        row.experiment_id: row.metrics
        for row in db_session.execute(select(Experiment)).scalars()
    }
    evaluations_before = {
        row.evaluation_id: row.verdict
        for row in db_session.execute(select(HypothesisEvaluation)).scalars()
    }

    payload = _payload(db_session, history)
    persist_report(db_session, payload)
    candidate = _validation_candidate(db_session, history)
    ranking = rank_candidates(
        [candidate], as_of=AS_OF, comparability_key=candidate.validation.comparability_key
    )
    record_decision(
        db_session,
        ranking=ranking,
        candidate=candidate,
        decision=SelectionDecisionKind.HELD,
        reason_code="insufficient_evidence",
    )
    db_session.commit()

    assert {
        row.experiment_id: row.metrics
        for row in db_session.execute(select(Experiment)).scalars()
    } == experiments_before
    assert {
        row.evaluation_id: row.verdict
        for row in db_session.execute(select(HypothesisEvaluation)).scalars()
    } == evaluations_before


@pytest.mark.parametrize("table", ["analysis_reports", "selection_decisions"])
def test_criterion_17_both_new_tables_are_append_only(
    db_session: Session, table: str
) -> None:
    from app.database.models import ImmutableExperimentError

    history = research_history(db_session)
    payload = _payload(db_session, history)
    report = persist_report(db_session, payload)
    candidate = _validation_candidate(db_session, history)
    ranking = rank_candidates(
        [candidate], as_of=AS_OF, comparability_key=candidate.validation.comparability_key
    )
    decision = record_decision(
        db_session,
        ranking=ranking,
        candidate=candidate,
        decision=SelectionDecisionKind.HELD,
        reason_code="insufficient_evidence",
        report_id=report.report_id,
    )
    db_session.commit()

    row = report if table == "analysis_reports" else decision
    with pytest.raises(ImmutableExperimentError):
        if table == "analysis_reports":
            row.report_hash = "0" * 64
        else:
            row.reason_code = "edited"
        db_session.flush()
    db_session.rollback()

    with pytest.raises(ImmutableExperimentError):
        db_session.delete(row)
        db_session.flush()
    db_session.rollback()


# --- 12. no trading surface ----------------------------------------------


def test_criterion_12_no_order_surface_and_no_credential_field() -> None:
    import importlib
    import pkgutil

    import app
    from app.config import Settings

    banned = ("create_order", "cancel_order", "withdraw", "transfer_out", "set_leverage")
    found = []
    for module in pkgutil.walk_packages(app.__path__, "app."):
        loaded = importlib.import_module(module.name)
        for name in banned:
            if hasattr(loaded, name):
                found.append(f"{module.name}.{name}")
    assert found == [], found

    fields = set(Settings(_env_file=None).model_dump())
    for forbidden in ("exchange_api_key", "exchange_secret", "api_key", "secret", "passphrase"):
        assert forbidden not in fields


def test_criterion_12_phase5_modules_make_no_network_call() -> None:
    """No HTTP client, no ccxt, no socket in the Phase 5 import graph."""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    offenders: list[str] = []
    for path in [
        *(root / "app/tracking").rglob("*.py"),
        root / "app/evaluation/aggregate.py",
        root / "app/evaluation/selection.py",
        root / "app/evaluation/report.py",
        root / "app/evaluation/suitability.py",
    ]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                if name.split(".")[0] in {
                    "ccxt",
                    "httpx",
                    "requests",
                    "socket",
                    "urllib",
                    "aiohttp",
                }:
                    offenders.append(f"{path.name}: {name}")
    assert offenders == [], offenders


# --- 13. deterministic total ranking -------------------------------------


def test_criterion_13_ranking_is_a_documented_total_order(
    db_session: Session,
) -> None:
    """Equal criteria fall through to the content-derived keys, stably."""
    history = research_history(db_session)
    base = _validation_candidate(db_session, history)
    assert base.validation is not None

    # Three candidates with an identical criterion value: the order must be
    # decided by specification_hash, and must not depend on input order.
    def clone(digest: str):  # noqa: ANN202
        return type(base)(
            specification_hash=digest,
            specification_id=base.specification_id,
            specification_version=base.specification_version,
            hypothesis_id=base.hypothesis_id,
            hypothesis_version=base.hypothesis_version,
            validation=base.validation,
            development=base.development,
            test_consultations=0,
        )

    candidates = [clone("c" * 64), clone("a" * 64), clone("b" * 64)]
    key = base.validation.comparability_key
    first = rank_candidates(candidates, as_of=AS_OF, comparability_key=key)
    second = rank_candidates(
        list(reversed(candidates)), as_of=AS_OF, comparability_key=key
    )

    order = [entry.candidate.specification_hash for entry in first.ranked]
    assert order == sorted(order)
    assert order == [entry.candidate.specification_hash for entry in second.ranked]
    assert first.selection_hash == second.selection_hash


def test_criterion_13_a_better_validation_result_ranks_first(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    base = _validation_candidate(db_session, history)
    assert base.validation is not None
    pairs = pairs_for(db_session, history["specification_hash"], "validation")
    experiment, evaluation = pairs[0]

    def with_excess(value: str):  # noqa: ANN202
        metrics = dict(experiment.metrics or {})
        metrics["excess_return"] = value
        doctored = transient_experiment(experiment, metrics=metrics)
        aggregate = aggregate_runs([(doctored, evaluation)])
        return type(base)(
            specification_hash=("d" if value.startswith("-") else "e") * 64,
            specification_id=base.specification_id,
            specification_version=base.specification_version,
            hypothesis_id=base.hypothesis_id,
            hypothesis_version=base.hypothesis_version,
            validation=aggregate,
            development=None,
            test_consultations=0,
        )

    worse = with_excess("-0.10")
    better = with_excess("0.20")
    ranking = rank_candidates(
        [worse, better],
        as_of=AS_OF,
        comparability_key=base.validation.comparability_key,
    )
    assert ranking.ranked[0].candidate is better
    assert ranking.ranked[0].criterion_value == Decimal("0.20")


# --- 14. regression is proved by the suite, not by a test ----------------


def test_criterion_14_the_aggregator_version_is_recorded(db_session: Session) -> None:
    """A report's numbers are only reproducible against the code that defined them."""
    history = research_history(db_session)
    payload = _payload(db_session, history)
    assert payload.body["versions"]["aggregator_version"] == AGGREGATOR_VERSION
    row = persist_report(db_session, payload)
    assert row.aggregator_version == AGGREGATOR_VERSION


# --- 15. decision provenance (also case C) -------------------------------


def test_criterion_15_case_c_a_decision_reconstructs_without_a_report(
    db_session: Session,
) -> None:
    """Case C: ``report_id`` is optional; the cited rows are the meaning."""
    history = research_history(db_session)
    candidate = _validation_candidate(db_session, history)
    ranking = rank_candidates(
        [candidate], as_of=AS_OF, comparability_key=candidate.validation.comparability_key
    )
    decision = record_decision(
        db_session,
        ranking=ranking,
        candidate=candidate,
        decision=SelectionDecisionKind.PROMOTED,
        reason_code="best_validation_excess_return",
    )
    db_session.commit()

    assert decision.report_id is None
    cited = decision.evidence["validation"]["included_experiment_ids"]
    assert cited

    # Rebuild the aggregate from the cited rows alone and get the same numbers.
    rebuilt_pairs = []
    for experiment_id in cited:
        experiment = tracking.experiment_by_id(db_session, experiment_id)
        evaluation = db_session.execute(
            select(HypothesisEvaluation).where(
                HypothesisEvaluation.experiment_id == experiment_id
            )
        ).scalar_one_or_none()
        rebuilt_pairs.append((experiment, evaluation))
    rebuilt = aggregate_runs(rebuilt_pairs)
    assert rebuilt.as_dict() == candidate.validation.as_dict()
    assert decision.candidates_compared == 1
    assert decision.ranking_criterion == DEFAULT_RANKING_CRITERION


def test_criterion_15_a_system_decision_needs_no_approver(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    candidate = _validation_candidate(db_session, history)
    ranking = rank_candidates(
        [candidate], as_of=AS_OF, comparability_key=candidate.validation.comparability_key
    )
    decision = record_decision(
        db_session,
        ranking=ranking,
        candidate=candidate,
        decision=SelectionDecisionKind.HELD,
        reason_code="awaiting_more_windows",
        decided_by=DecidedBy.SYSTEM,
    )
    db_session.commit()
    assert decision.decided_by == DecidedBy.SYSTEM
    assert decision.approver_id is None
    assert decision.approved_at is None


def test_criterion_15_a_human_decision_records_its_approver(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    candidate = _validation_candidate(db_session, history)
    ranking = rank_candidates(
        [candidate], as_of=AS_OF, comparability_key=candidate.validation.comparability_key
    )
    decision = record_decision(
        db_session,
        ranking=ranking,
        candidate=candidate,
        decision=SelectionDecisionKind.RETIRED,
        reason_code="researcher_judgement",
        decided_by=DecidedBy.HUMAN,
        approver_id="reviewer-1",
        approved_at=AS_OF,
        reason_note="Free text, stored and never interpreted.",
    )
    db_session.commit()
    assert decision.decided_by == DecidedBy.HUMAN
    assert decision.approver_id == "reviewer-1"
    assert decision.reason_note is not None


def test_criterion_15_a_decision_cannot_cite_a_missing_report(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    candidate = _validation_candidate(db_session, history)
    ranking = rank_candidates(
        [candidate], as_of=AS_OF, comparability_key=candidate.validation.comparability_key
    )
    with pytest.raises(SelectionError) as error:
        record_decision(
            db_session,
            ranking=ranking,
            candidate=candidate,
            decision=SelectionDecisionKind.HELD,
            reason_code="x",
            report_id=str(uuid.uuid4()),
        )
    assert error.value.reason.value == "report_absent"


# --- 16. no delivery-channel logic ---------------------------------------


def test_criterion_16_phase5_contains_no_delivery_channel() -> None:
    """No Telegram, no scheduler, no notification path anywhere in Phase 5."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    banned = ("telegram", "apscheduler", "smtplib", "sendgrid", "webhook")
    offenders: list[str] = []
    for path in [
        *(root / "app/tracking").rglob("*.py"),
        root / "app/evaluation/aggregate.py",
        root / "app/evaluation/selection.py",
        root / "app/evaluation/report.py",
        root / "app/evaluation/suitability.py",
        root / "app/api/routes/research.py",
        root / "scripts/evaluation_smoke.py",
    ]:
        text = path.read_text(encoding="utf-8").lower()
        for name in banned:
            # The word may appear in prose explaining what Phase 6 owns; a
            # *call* or an import is what matters.
            if f"import {name}" in text or f"{name}." in text.replace("phase 6", ""):
                offenders.append(f"{path.name}: {name}")
    assert offenders == [], offenders


#: The packages Phase 6 will own. Nothing in Phase 1-5 may depend on them.
PHASE_6_PACKAGES = ("app.scheduler", "app.reporting")


def test_criterion_16_phase_1_to_5_never_depends_on_phase_6() -> None:
    """Phase 1-5 must not import Phase 6. The arrow points one way.

    This replaces an earlier assertion that ``app/scheduler/`` and
    ``app/reporting/`` contained nothing but an empty ``__init__.py``.
    Emptiness was a *proxy*: while the packages held no code, no code could
    depend on them. Phase 6 fills them, and the proxy would then fail for a
    reason that has nothing to do with the property it was protecting - so it
    is replaced here by the property itself, before Phase 6 writes a line.

    What is checked, on a static import graph (``tests/import_graph.py``) so
    that an *indirect* dependency is caught too:

    1. no Phase 1-5 module transitively reaches a Phase 6 package;
    2. ``app.api.*`` is on the Phase 1-5 side and is checked with everything
       else - ``/health`` may report scheduler status, but only by reading the
       shared persistence layer, never by importing the scheduler;
    3. shared persistence stays Phase 1-5: ``app.database.models`` defines
       tables for every phase, and a table definition is data, not Phase 6
       behaviour;
    4. the import graph Python actually executes has no cycles.

    Phase 6 importing Phase 1-5 is *allowed* and deliberately not flagged here;
    ``tests/unit/test_import_boundary.py`` proves the check is directional
    rather than symmetric.
    """
    from tests.import_graph import build_import_graph, descendants_of, find_cycle, find_path

    root = Path(__file__).resolve().parents[2]
    # "all" scope: a deferred import inside a function is still a dependency.
    graph = build_import_graph(root, scope="all")
    is_phase_6 = descendants_of(PHASE_6_PACKAGES)
    phase_1_to_5 = sorted(module for module in graph if not is_phase_6(module))
    phase_6_nodes = {module for module in graph if is_phase_6(module)}

    assert phase_6_nodes, "the Phase 6 packages must still exist as reserved namespaces"

    # (2) the API is audited like everything else, and is not empty.
    api_modules = [module for module in phase_1_to_5 if module.startswith("app.api")]
    assert api_modules, "app.api.* must be part of the audited Phase 1-5 set"

    # (3) shared persistence is Phase 1-5, not Phase 6 behaviour.
    assert "app.database.models" in phase_1_to_5

    # (1) the invariant itself, reported as the offending chain.
    offenders = []
    for module in phase_1_to_5:
        trail = find_path(graph, module, phase_6_nodes)
        if trail is not None:
            offenders.append(" -> ".join(trail))
    assert offenders == [], (
        "Phase 1-5 must not depend on Phase 6:\n" + "\n".join(offenders)
    )

    # (4) no cycle in the graph the interpreter resolves at import time.
    cycle = find_cycle(build_import_graph(root, scope="module"))
    assert cycle is None, "import cycle: " + " -> ".join(cycle or [])


# --- case D: retention is not implemented --------------------------------


def test_case_d_no_retention_or_deletion_exists(db_session: Session) -> None:
    """Reports are immutable and nothing prunes them, by decision."""
    import inspect

    from app.evaluation import report as report_module

    # A behaviour check, not a word check: the module's own docstring says
    # retention is deferred, so the word is expected to appear in prose.
    source = inspect.getsource(report_module)
    for banned in ("def delete", "def purge", "def prune", "session.delete"):
        assert banned not in source, banned

    history = research_history(db_session)
    payload = _payload(db_session, history)
    row = persist_report(db_session, payload)
    db_session.commit()
    assert verify_report(row)

    # Regenerating the same report appends a second row with the same hash.
    again = persist_report(db_session, _payload(db_session, history))
    db_session.commit()
    assert again.report_hash == row.report_hash
    assert again.report_id != row.report_id
    rows = db_session.execute(
        select(AnalysisReport).where(AnalysisReport.report_hash == row.report_hash)
    ).scalars().all()
    assert len(rows) == 2


# --- case E: no silent fallback to development ---------------------------


def test_case_e_no_validation_evidence_means_unrankable(
    db_session: Session,
) -> None:
    """The candidate has development evidence, and is still not ranked on it."""
    history = research_history(db_session, roles=("development",))
    candidate = _validation_candidate(db_session, history, with_validation=False)
    assert candidate.validation is None
    assert candidate.development is not None, "development evidence exists"

    ranking = rank_candidates(
        [candidate],
        as_of=AS_OF,
        comparability_key=candidate.development.comparability_key,
    )
    assert not ranking.ranked
    assert len(ranking.unrankable) == 1
    entry = ranking.unrankable[0]
    assert entry.rank is None
    assert entry.unrankable_reason is UnrankableReason.NO_VALIDATION_EVIDENCE
    # The development numbers are present but labelled as diagnostics.
    body = entry.as_dict()
    assert body["development_diagnostics"] is not None
    assert body["validation"] is None


# --- the disclaimer, and the as_of rule ----------------------------------


def test_a_report_says_it_is_not_a_prediction(db_session: Session) -> None:
    history = research_history(db_session)
    payload = _payload(db_session, history)
    assert "not a prediction" in payload.body["disclaimer"]


def test_as_of_may_not_precede_the_evidence(db_session: Session) -> None:
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "development")
    aggregate = aggregate_runs(pairs)
    with pytest.raises(ReportError) as error:
        build_payload(
            kind=ReportKind.WALK_FORWARD_SUMMARY,
            as_of=PERIODS[0].start,
            filters={},
            aggregates=[aggregate],
        )
    assert error.value.reason == "as_of_precedes_evidence"


def test_the_payload_refuses_a_float(db_session: Session) -> None:
    with pytest.raises(ReportError):
        build_payload(
            kind=ReportKind.SUITABILITY,
            as_of=AS_OF,
            filters={"threshold": 0.5},
        )


def test_an_empty_group_is_refused_rather_than_aggregated() -> None:
    with pytest.raises(AggregationError) as error:
        aggregate_runs([])
    assert error.value.reason == "no_qualifying_evidence"


def test_the_canonical_json_is_sorted_and_tight(db_session: Session) -> None:
    history = research_history(db_session)
    payload = _payload(db_session, history)
    text = canonical_json(payload.body)
    assert ", " not in text and '": ' not in text
    keys = list(json.loads(text).keys())
    assert keys == sorted(keys)


def test_decimal_context_is_untouched_by_aggregation(db_session: Session) -> None:
    """The P3R rule: a Phase 5 call may not leak its context to the caller."""
    history = research_history(db_session)
    with localcontext(Context(prec=7)) as context:
        pairs = pairs_for(db_session, history["specification_hash"], "development")
        aggregate_runs(pairs)
        assert context.prec == 7


# --- a repeated window is a repeat, not an overlap (§20.4) ---------------


def test_a_re_run_of_the_same_window_is_excluded_not_refused(
    db_session: Session,
) -> None:
    """Phase 3 allows re-running an experiment; compounding it twice is not.

    So the second copy of an identical window is an *accounted exclusion*
    with reason ``duplicate_window`` - not a ``window_overlap`` error, which
    would make an aggregate impossible in any database where a job ran twice.
    """
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "development")
    experiment, evaluation = pairs[0]
    repeat = transient_experiment(experiment)  # same window, new id

    aggregate = aggregate_runs([*pairs, (repeat, evaluation)])
    assert aggregate.candidate_count == len(pairs) + 1
    assert aggregate.included_count == len(pairs)
    assert [item.reason for item in aggregate.exclusions] == [
        ExclusionReason.DUPLICATE_WINDOW
    ]
    assert aggregate.exclusions[0].count == 1


def test_which_copy_of_a_repeated_window_survives_is_deterministic(
    db_session: Session,
) -> None:
    """The kept copy is the smallest experiment_id, whatever the input order."""
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "development")
    experiment, evaluation = pairs[0]
    low = transient_experiment(experiment, experiment_id="0" * 36)
    high = transient_experiment(experiment, experiment_id="f" * 36)

    forwards = aggregate_runs([(low, evaluation), (high, evaluation)])
    backwards = aggregate_runs([(high, evaluation), (low, evaluation)])
    assert forwards.included_experiment_ids == ("0" * 36,)
    assert forwards.as_dict() == backwards.as_dict()


def test_distinct_but_overlapping_windows_are_still_refused(
    db_session: Session,
) -> None:
    """The overlap rule survives the de-duplication: only exact repeats pass."""
    history = research_history(db_session)
    pairs = pairs_for(db_session, history["specification_hash"], "development")
    experiment, evaluation = pairs[0]
    assert experiment.period_start is not None and experiment.period_end is not None
    shifted = transient_experiment(
        experiment,
        period_start=experiment.period_start + timedelta(hours=1),
        period_end=experiment.period_end + timedelta(hours=1),
    )
    with pytest.raises(WindowOverlapError):
        aggregate_runs([(experiment, evaluation), (shifted, evaluation)])
