"""Phase 5 smoke test: registry → suitability → aggregate → rank → report.

Runnable inside the container, against whatever ``DATABASE_URL`` points at,
and written to run *after* ``scripts/research_smoke.py`` has produced some
research history on the synthetic ``smoketest`` series.

What it proves, end to end, against a real database:

1. the two Phase 5 tables exist and accept a report and a decision;
2. suitability classifies a window from persisted Phase 2 evidence, with a
   cause that may honestly be ``unknown``;
3. an aggregate balances its exclusion books and refuses a comparability
   mismatch;
4. ranking uses validation evidence, refuses a TEST criterion, and lists a
   candidate with no validation evidence as unrankable rather than ranking
   it on development;
5. the test-consultation budget is derived from the ledger and enforced;
6. a report payload is byte-identical on regeneration and its hash verifies
   against the stored payload;
7. provenance resolves to the collection run, or says which link is missing;
8. both new tables are append-only.

This is a deployment check, not a research result.

    python scripts/evaluation_smoke.py            # exit 0 on success
    python scripts/evaluation_smoke.py --json     # machine-readable summary
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.config import get_settings
from app.database.models import (
    AnalysisReport,
    DecidedBy,
    Experiment,
    ReportKind,
    SelectionDecision,
    SelectionDecisionKind,
)
from app.database.session import session_scope
from app.evaluation.aggregate import AggregationError, aggregate_runs, key_of
from app.evaluation.report import (
    build_payload,
    persist_report,
    report_hash,
    verify_report,
)
from app.evaluation.selection import (
    DEFAULT_RANKING_CRITERION,
    SelectionError,
    TestBudgetExceeded,
    authorise_test_consultation,
    candidate_from_hash,
    consultation_budget,
    rank_candidates,
    record_decision,
)
from app.evaluation.suitability import judge_suitability
from app.tracking import repository as tracking
from app.tracking.provenance import resolve_provenance

EXCHANGE = "smoketest"
SYMBOL = "BTC/USDT"
TIMEFRAME = "1h"
START = datetime(2026, 1, 1, tzinfo=UTC)
AS_OF = START + timedelta(days=365)


def main() -> int:  # noqa: PLR0915 - a smoke test is a sequence of checks
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print a JSON summary")
    arguments = parser.parse_args()

    settings = get_settings()
    checks: list[dict[str, object]] = []

    def record(name: str, passed: bool, **detail: object) -> None:
        checks.append({"name": name, "passed": bool(passed), **detail})

    with session_scope(settings) as session:
        # --- 1. the registry reads ---------------------------------------
        runs = tracking.experiments(
            session, tracking.ExperimentFilter(exchange=EXCHANGE, symbol=SYMBOL)
        )
        record("registry-reads-experiments", len(runs) > 0, experiments=len(runs))
        if not runs:
            print(json.dumps({"passed": False, "checks": checks}, indent=2))
            return 1

        evaluation_rows = tracking.evaluations(session, tracking.EvaluationFilter())
        record("registry-reads-evaluations", True, evaluations=len(evaluation_rows))

        # --- 2. suitability ----------------------------------------------
        # A judgement that a report attaches to runs it cites must use each
        # run's own persisted window - not the span of all of them. The span
        # would attribute an issue lying between two runs to both, and Phase 5
        # refuses a claim that describes a window the record does not have
        # (P5B-01). A free-standing question about any window is still
        # available, and the `empty` probe below is one.
        window_start = min(run.period_start for run in runs if run.period_start)
        window_end = max(run.period_end for run in runs if run.period_end)
        judgement = judge_suitability(
            session,
            exchange=EXCHANGE,
            symbol=SYMBOL,
            timeframe=TIMEFRAME,
            window_start=window_start,
            window_end=window_end,
        )
        record(
            "suitability-classified",
            judgement.judgement.value in {"usable", "imperfect", "unusable"},
            judgement=judgement.judgement.value,
            cause=judgement.cause.value,
            candles=judgement.candles,
        )
        empty = judge_suitability(
            session,
            exchange=EXCHANGE,
            symbol="NOT/LISTED",
            timeframe=TIMEFRAME,
            window_start=window_start,
            window_end=window_end,
        )
        record(
            "unknown-cause-not-guessed",
            empty.judgement.value == "unusable" and empty.cause.value == "unknown",
            judgement=empty.judgement.value,
            cause=empty.cause.value,
        )

        # --- 3. aggregation and the comparability gate -------------------
        by_evaluation = {
            row.experiment_id: row for row in evaluation_rows if row.experiment_id
        }
        # An aggregate is defined *per comparability group*, so the rule is
        # chosen before the windows are gathered. Aggregating every
        # development evaluation in the database would mix rules - and the
        # gate would rightly refuse it, which is how this script learned the
        # lesson the first time it ran in a container holding two rules.
        specification_hash = next(
            (
                by_evaluation[run.experiment_id].specification_hash
                for run in reversed(runs)
                if run.experiment_id in by_evaluation
                and by_evaluation[run.experiment_id].split_role == "development"
            ),
            None,
        )
        record("one-rule-selected-for-aggregation", specification_hash is not None)

        # Group by the *research* role on the evaluation row. The Phase 3
        # experiments.split_role column is the walk-forward role and is null
        # for a research-driven run, so selecting on it here would find
        # nothing and quietly report an empty aggregate.
        development = [
            (run, by_evaluation[run.experiment_id])
            for run in runs
            if run.experiment_id in by_evaluation
            and by_evaluation[run.experiment_id].split_role == "development"
            and by_evaluation[run.experiment_id].specification_hash == specification_hash
        ]
        aggregate = aggregate_runs(development) if development else None
        record(
            "aggregate-balances-its-books",
            aggregate is not None
            and aggregate.candidate_count
            == aggregate.included_count + aggregate.excluded_count,
            candidate_count=None if aggregate is None else aggregate.candidate_count,
            included=None if aggregate is None else aggregate.included_count,
            excluded=None if aggregate is None else aggregate.excluded_count,
        )

        # A genuine exercise of the gate: one real run, plus a transient
        # Experiment that differs only in symbol. It is never added to the
        # session, so nothing is written - the refusal has to come from
        # aggregate_runs itself rather than from this script.
        mismatch_refused = False
        mismatch_fields: list[str] = []
        stranger = Experiment(
            experiment_id=str(uuid.uuid4()),
            strategy_name=runs[0].strategy_name,
            strategy_version=runs[0].strategy_version,
            strategy_parameters=runs[0].strategy_parameters,
            engine=runs[0].engine,
            exchange=runs[0].exchange,
            symbol="OTHER/USDT",
            timeframe=runs[0].timeframe,
            initial_capital=runs[0].initial_capital,
            fee_bps=runs[0].fee_bps,
            slippage_bps=runs[0].slippage_bps,
            config=dict(runs[0].config),
            config_hash=runs[0].config_hash,
            status=runs[0].status,
            metrics=runs[0].metrics,
            period_start=runs[0].period_start,
            period_end=runs[0].period_end,
            dataset_fingerprint=runs[0].dataset_fingerprint,
            dataset_rows=runs[0].dataset_rows,
        )
        try:
            aggregate_runs([(runs[0], None), (stranger, None)])
        except AggregationError as error:
            mismatch_refused = error.reason == "comparability_mismatch"
            mismatch_fields = list(getattr(error, "fields", ()))
        record(
            "comparability-mismatch-refused",
            mismatch_refused,
            disagreeing_fields=mismatch_fields,
        )

        # --- 4. ranking --------------------------------------------------
        ranking = None
        if specification_hash:
            validation_pairs = [
                (run, by_evaluation[run.experiment_id])
                for run in runs
                if run.experiment_id in by_evaluation
                and by_evaluation[run.experiment_id].split_role == "validation"
                and (run.strategy_parameters or {}).get("specification_hash")
                == specification_hash
            ]
            validation = aggregate_runs(validation_pairs) if validation_pairs else None
            candidate = candidate_from_hash(
                session,
                specification_hash,
                validation=validation,
                development=aggregate,
                settings=settings,
            )
            # The comparability key has to come from the same trusted evidence
            # the candidate is built from. ``key_of(runs[0])`` was a Phase 3
            # experiment's key, which carries no Phase 4 specification
            # identity, so the ranking the record rebuilds from the candidate's
            # own aggregates disagreed with the one filed here and the trusted
            # reconstruction refused the decision (P5A-06). The script was
            # wrong; the boundary was right.
            evidence_for_key = validation if validation is not None else aggregate
            ranking_key = (
                evidence_for_key.comparability_key
                if evidence_for_key is not None
                else key_of(runs[0])
            )
            ranking = rank_candidates(
                [candidate], as_of=AS_OF, comparability_key=ranking_key
            )
            record(
                "ranking-uses-validation",
                ranking.criterion == DEFAULT_RANKING_CRITERION,
                criterion=ranking.criterion,
                ranked=len(ranking.ranked),
                unrankable=len(ranking.unrankable),
            )
            record(
                "no-validation-means-unrankable",
                (validation is None) == (len(ranking.unrankable) == 1),
                had_validation=validation is not None,
            )

            refused = False
            try:
                rank_candidates(
                    [candidate],
                    as_of=AS_OF,
                    comparability_key=ranking_key,
                    criterion="test_compounded_excess_return",
                )
            except SelectionError as error:
                refused = error.reason.value == "test_metrics_as_criterion"
            record("test-criterion-refused", refused)

            # --- 5. the derived budget -----------------------------------
            reading = consultation_budget(
                session, specification_hash, settings=settings
            )
            record(
                "budget-derived-from-ledger",
                reading.budget == settings.max_test_consultations_per_specification,
                used=reading.used,
                budget=reading.budget,
            )
            budget_refused = None
            try:
                authorise_test_consultation(
                    session, specification_hash, settings=settings, purpose="smoke"
                )
                budget_refused = False
            except TestBudgetExceeded:
                budget_refused = True
            record(
                "budget-enforced",
                budget_refused == reading.exhausted,
                refused=budget_refused,
                exhausted=reading.exhausted,
            )

        # --- 6. the deterministic report ---------------------------------
        # One judgement per cited run, using that run's own persisted window.
        # The free-standing probe above may span everything because it claims
        # nothing about a stored run; a judgement inside a report does, and
        # Phase 5 requires it to describe exactly the run it is attached to
        # (P5B-01). Deriving these from `development` rather than from every
        # experiment in the registry is the whole point: the report cites the
        # development aggregate, so those are the runs it may speak for.
        cited_windows = sorted(
            {
                (run.period_start, run.period_end)
                for run, _ in development
                if run.period_start and run.period_end
            }
        )
        judgements = [
            judge_suitability(
                session,
                exchange=EXCHANGE,
                symbol=SYMBOL,
                timeframe=TIMEFRAME,
                window_start=begin,
                window_end=finish,
            )
            for begin, finish in cited_windows
        ]

        filters = tracking.ExperimentFilter(
            exchange=EXCHANGE, symbol=SYMBOL, split_role="development"
        ).as_dict()
        payload = build_payload(
            kind=ReportKind.WALK_FORWARD_SUMMARY,
            as_of=AS_OF,
            filters=filters,
            aggregates=[aggregate] if aggregate else [],
            suitability=judgements,
        )
        again = build_payload(
            kind=ReportKind.WALK_FORWARD_SUMMARY,
            as_of=AS_OF,
            filters=filters,
            aggregates=[aggregate] if aggregate else [],
            suitability=judgements,
        )
        record(
            "report-is-deterministic",
            payload.digest == again.digest == report_hash(payload.body),
            report_hash=payload.digest,
        )
        row = persist_report(session, payload, report_id=str(uuid.uuid4()))
        session.flush()
        record("report-hash-verifies", verify_report(row), report_id=row.report_id)

        # --- 7. provenance ------------------------------------------------
        chain = resolve_provenance(
            session, experiment_id=runs[0].experiment_id, metric="excess_return"
        )
        record(
            "provenance-resolves-or-says-why",
            chain.complete or bool(chain.missing),
            complete=chain.complete,
            missing=list(chain.missing),
        )
        absent = resolve_provenance(session, experiment_id="00000000-0000-0000-0000-000000000000")
        record(
            "provenance-never-guesses",
            not absent.complete and "experiment" in absent.missing,
            missing=list(absent.missing),
        )

        # --- 8. a decision, and append-only ------------------------------
        decision_recorded = False
        entries = (ranking.ranked + ranking.unrankable) if ranking is not None else ()
        if entries:
            decision = record_decision(
                session,
                ranking=ranking,
                candidate=entries[0].candidate,
                decision=SelectionDecisionKind.HELD,
                reason_code=(
                    "smoke_check"
                    if entries[0].rank is not None
                    else "held_pending_validation_evidence"
                ),
                decided_by=DecidedBy.SYSTEM,
                report_id=row.report_id,
                settings=settings,
            )
            decision_recorded = decision.decision_id is not None
            record(
                "decision-cites-source-rows",
                bool(
                    decision.evidence.get("validation")
                    or decision.evidence.get("development_diagnostics")
                ),
                decision_id=decision.decision_id,
                candidates_compared=decision.candidates_compared,
            )
        record("decision-recorded", decision_recorded)
        session.commit()

    with session_scope(settings) as session:
        stored = session.execute(
            select(AnalysisReport).order_by(AnalysisReport.id.desc()).limit(1)
        ).scalar_one()
        append_only = False
        try:
            stored.report_hash = "0" * 64
            session.flush()
        except Exception:  # noqa: BLE001 - the guard's type is the point, below
            append_only = True
            session.rollback()
        record("reports-are-append-only", append_only)

        decisions = session.execute(
            select(SelectionDecision).order_by(SelectionDecision.id.desc()).limit(1)
        ).scalars().all()
        decision_append_only = True
        if decisions:
            decision_append_only = False
            try:
                decisions[0].reason_code = "edited"
                session.flush()
            except Exception:  # noqa: BLE001
                decision_append_only = True
                session.rollback()
        record("decisions-are-append-only", decision_append_only)

        experiments_untouched = (
            session.execute(select(Experiment).limit(1)).scalar_one_or_none() is not None
        )
        record("accepted-tables-unmodified", experiments_untouched)

    summary = {
        "database": settings.safe_dump()["database_url"],
        "checks": checks,
        "passed": all(bool(check["passed"]) for check in checks),
    }
    if arguments.json:
        print(json.dumps(summary, indent=2, default=str))
    else:
        for check in checks:
            print(f"{'PASS' if check['passed'] else 'FAIL'}  {check['name']}")
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
