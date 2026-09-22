"""Phase 5 on the real server: triggers, keys, rollback, restart, determinism.

What only PostgreSQL can prove, and SQLite therefore cannot:

* the immutability triggers refuse an UPDATE or DELETE that never goes
  through the ORM - the guard covers writers that use the models, the trigger
  covers everything else;
* the composite foreign keys exist, are composite, and are ``RESTRICT``;
* a refused write rolls the whole transaction back rather than leaving half
  a decision behind;
* a report's bytes and hash survive a reconnect, so determinism is not an
  artefact of one session's identity map.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.database.models import (
    AnalysisReport,
    ReportKind,
    SelectionDecision,
    SelectionDecisionKind,
)
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.report import build_payload, persist_report, report_hash, verify_report
from app.evaluation.selection import (
    candidate_from_hash,
    consultation_budget,
    rank_candidates,
    record_decision,
)
from app.evaluation.suitability import judge_suitability
from app.tracking import repository as tracking
from tests.phase3_helpers import EXCHANGE, SYMBOL, TIMEFRAME
from tests.phase5_helpers import AS_OF, PERIODS, pairs_for, research_history

pytestmark = pytest.mark.integration


def _report(session: Session, history: dict) -> AnalysisReport:
    pairs = pairs_for(session, history["specification_hash"], "development")
    aggregate = aggregate_runs(pairs)
    judgement = judge_suitability(
        session,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        window_start=PERIODS[0].start,
        # The cited experiment's own window (P5B-01).
        window_end=PERIODS[0].end,
    )
    payload = build_payload(
        kind=ReportKind.WALK_FORWARD_SUMMARY,
        as_of=AS_OF,
        filters=tracking.ExperimentFilter(exchange=EXCHANGE, symbol=SYMBOL).as_dict(),
        aggregates=[aggregate],
        suitability=[judgement],
    )
    return persist_report(session, payload)


def _decision(session: Session, history: dict, **overrides) -> SelectionDecision:
    pairs = pairs_for(session, history["specification_hash"], "validation")
    validation = aggregate_runs(pairs) if pairs else None
    candidate = candidate_from_hash(
        session, history["specification_hash"], validation=validation
    )
    ranking = rank_candidates(
        [candidate],
        as_of=AS_OF,
        comparability_key=(
            validation.comparability_key
            if validation is not None
            else aggregate_runs(
                pairs_for(session, history["specification_hash"], "development")
            ).comparability_key
        ),
    )
    entries = ranking.ranked + ranking.unrankable
    return record_decision(
        session,
        ranking=ranking,
        candidate=entries[0].candidate,
        decision=overrides.pop("decision", SelectionDecisionKind.HELD),
        reason_code=overrides.pop("reason_code", "awaiting_more_windows"),
        **overrides,
    )


def test_the_new_tables_exist_with_their_constraints(pg_schema: Engine) -> None:
    inspector = inspect(pg_schema)
    tables = set(inspector.get_table_names())
    assert {"analysis_reports", "selection_decisions"} <= tables

    keys = {key["name"]: key for key in inspector.get_foreign_keys("selection_decisions")}
    assert "decision_hypothesis_version" in keys
    assert "decision_specification_version" in keys
    for name in ("decision_hypothesis_version", "decision_specification_version"):
        assert len(keys[name]["constrained_columns"]) == 2
        assert keys[name]["options"]["ondelete"] == "RESTRICT"


def test_the_immutability_triggers_exist_on_the_server(pg_schema: Engine) -> None:
    with pg_schema.connect() as connection:
        names = connection.execute(
            text(
                "SELECT tgname FROM pg_trigger WHERE tgname IN "
                "('analysis_reports_immutable', 'selection_decisions_immutable') "
                "ORDER BY tgname"
            )
        ).scalars().all()
    assert names == ["analysis_reports_immutable", "selection_decisions_immutable"]


def test_the_server_refuses_a_raw_update_of_a_report(pg_session: Session) -> None:
    """Raw SQL bypasses the ORM guard. The trigger does not care."""
    history = research_history(pg_session)
    row = _report(pg_session, history)
    pg_session.commit()

    with pytest.raises(DBAPIError):
        pg_session.execute(
            text("UPDATE analysis_reports SET report_hash = :h WHERE report_id = :id"),
            {"h": "0" * 64, "id": row.report_id},
        )
    pg_session.rollback()

    with pytest.raises(DBAPIError):
        pg_session.execute(
            text("DELETE FROM analysis_reports WHERE report_id = :id"),
            {"id": row.report_id},
        )
    pg_session.rollback()

    kept = pg_session.execute(
        select(AnalysisReport).where(AnalysisReport.report_id == row.report_id)
    ).scalar_one()
    assert verify_report(kept)


def test_the_server_refuses_a_raw_update_of_a_decision(pg_session: Session) -> None:
    history = research_history(pg_session)
    decision = _decision(pg_session, history)
    pg_session.commit()

    with pytest.raises(DBAPIError):
        pg_session.execute(
            text("UPDATE selection_decisions SET decision = 'promoted' WHERE decision_id = :id"),
            {"id": decision.decision_id},
        )
    pg_session.rollback()
    assert (
        pg_session.execute(
            select(SelectionDecision).where(
                SelectionDecision.decision_id == decision.decision_id
            )
        ).scalar_one().decision
        == SelectionDecisionKind.HELD
    )


def test_a_decision_cannot_cite_a_hypothesis_version_that_does_not_exist(
    pg_session: Session,
) -> None:
    """The composite key is enforced by the server, not only by the code."""
    history = research_history(pg_session)
    decision = _decision(pg_session, history)
    pg_session.commit()

    with pytest.raises(IntegrityError):
        pg_session.execute(
            text(
                "INSERT INTO selection_decisions (decision_id, hypothesis_id, "
                "hypothesis_version, specification_id, specification_version, "
                "specification_hash, decision, decided_by, reason_code, evidence, "
                "candidates_compared, test_consultations, comparability_key, "
                "ranking_criterion, as_of, decided_at, selection_hash) VALUES "
                "(:id, :hyp, 999, :spec, :sv, :hash, 'held', 'system', 'x', '{}', "
                "1, 0, '{}', 'validation_compounded_excess_return', now(), now(), :sh)"
            ),
            {
                "id": str(uuid.uuid4()),
                "hyp": decision.hypothesis_id,
                "spec": decision.specification_id,
                "sv": decision.specification_version,
                "hash": decision.specification_hash,
                "sh": "0" * 64,
            },
        )
    pg_session.rollback()


def test_a_refused_reference_rolls_back_atomically(pg_session: Session) -> None:
    """Nothing half-written: the report in the same transaction is gone too."""
    history = research_history(pg_session)
    pg_session.commit()
    before = pg_session.execute(
        text("SELECT count(*) FROM analysis_reports")
    ).scalar_one()

    with pytest.raises(IntegrityError):
        _report(pg_session, history)
        pg_session.execute(
            text(
                "INSERT INTO selection_decisions (decision_id, hypothesis_id, "
                "hypothesis_version, specification_id, specification_version, "
                "specification_hash, decision, decided_by, reason_code, evidence, "
                "candidates_compared, test_consultations, comparability_key, "
                "ranking_criterion, as_of, decided_at, selection_hash) VALUES "
                "(:id, '00000000-0000-0000-0000-000000000000', 1, "
                "'00000000-0000-0000-0000-000000000000', 1, :hash, 'held', 'system', "
                "'x', '{}', 1, 0, '{}', 'validation_compounded_excess_return', "
                "now(), now(), :sh)"
            ),
            {"id": str(uuid.uuid4()), "hash": "0" * 64, "sh": "0" * 64},
        )
        pg_session.commit()
    pg_session.rollback()

    assert (
        pg_session.execute(text("SELECT count(*) FROM analysis_reports")).scalar_one()
        == before
    )


def test_a_report_hash_survives_a_reconnect(pg_session: Session) -> None:
    """Determinism is not an artefact of one session's identity map."""
    history = research_history(pg_session)
    row = _report(pg_session, history)
    digest = row.report_hash
    report_id = row.report_id
    pg_session.commit()
    pg_session.expunge_all()

    reloaded = pg_session.execute(
        select(AnalysisReport).where(AnalysisReport.report_id == report_id)
    ).scalar_one()
    assert reloaded.report_hash == digest
    assert report_hash(dict(reloaded.payload)) == digest
    assert verify_report(reloaded)


def test_the_budget_is_read_from_the_server_ledger(pg_session: Session) -> None:
    history = research_history(
        pg_session, roles=("development", "validation", "test")
    )
    pg_session.commit()
    pg_session.expunge_all()

    reading = consultation_budget(pg_session, history["specification_hash"])
    assert reading.used == 1
    assert reading.exhausted
    assert reading.evaluation_ids


def test_phase5_writes_nothing_to_the_accepted_tables(pg_session: Session) -> None:
    history = research_history(pg_session)
    pg_session.commit()
    before = {
        table: pg_session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
        for table in (
            "experiments",
            "simulated_orders",
            "simulated_trades",
            "hypothesis_evaluations",
            "research_hypotheses",
            "strategy_specifications",
            "ohlcv_candles",
        )
    }

    _report(pg_session, history)
    _decision(pg_session, history)
    pg_session.commit()

    after = {
        table: pg_session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
        for table in before
    }
    assert after == before
