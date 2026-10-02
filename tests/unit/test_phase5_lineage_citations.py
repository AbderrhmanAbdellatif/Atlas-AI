"""Candle → collection-run lineage, derived from the record and nothing else.

P5E-01: a ranking is evidence, and the candles behind it were stored by
collection runs the record can name — but run ids only ever reached a report
through its *provenance* section. A ranking-only report therefore cited no
lineage at all, and a reader could not get from the ranking to the data
collection that produced it.

The rule these tests fix in place: for every trusted experiment, the runs that
stored candles **inside that experiment's own half-open window, on that
experiment's own series**. Not a neighbouring window, not another market, and
never an invented id when the record holds none.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.database.models import AnalysisReport, CollectionStatus, OhlcvCandle, ReportKind
from app.evaluation.report import build_payload, persist_report, verify_report
from app.evaluation.selection import candidate_from_hash, rank_candidates
from app.evaluation.trusted import TrustedEvidenceError, reconstruct_report
from app.tracking.provenance import collection_runs_for_window
from tests.phase3_helpers import EXCHANGE, SYMBOL, TIMEFRAME
from tests.phase5_helpers import AS_OF, add_collection_run, pairs_for, research_history


def _ranking_only(session: Session, history: dict):
    """A SELECTION_RANKING report with no aggregates and no provenance."""
    pairs = pairs_for(session, history["specification_hash"], "validation")
    from app.evaluation.aggregate import aggregate_runs

    validation = aggregate_runs(pairs)
    candidate = candidate_from_hash(
        session, history["specification_hash"], validation=validation
    )
    ranking = rank_candidates(
        [candidate], as_of=AS_OF, comparability_key=validation.comparability_key
    )
    payload = build_payload(
        kind=ReportKind.SELECTION_RANKING, as_of=AS_OF, filters={}, ranking=ranking
    )
    assert not payload.body["aggregates"] and not payload.body["provenance"]
    return payload, pairs[0][0]


def _stored(session: Session, row) -> dict:
    identity = row.report_id
    session.commit()
    with Session(session.get_bind()) as fresh:
        saved = fresh.scalar(
            select(AnalysisReport).where(AnalysisReport.report_id == identity)
        )
        assert verify_report(saved)
        assert saved.cited_experiment_ids == saved.payload["citations"]["experiment_ids"]
        assert saved.cited_evaluation_ids == saved.payload["citations"]["evaluation_ids"]
        return dict(saved.payload["citations"])


# --- A: one source, one linked run ---------------------------------------


def test_a_ranking_only_report_cites_the_run_behind_its_evidence(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    run = add_collection_run(db_session)
    db_session.execute(update(OhlcvCandle).values(collection_run_id=run.id))
    db_session.commit()

    payload, _ = _ranking_only(db_session, history)
    citations = _stored(db_session, persist_report(db_session, payload))
    assert citations["collection_run_ids"] == [run.id]


# --- B and C: several runs, deduplicated and sorted -----------------------


def test_every_contributing_run_appears_once_and_in_order(db_session: Session) -> None:
    """Candles from two runs inside one window cite both, each exactly once."""
    history = research_history(db_session)
    first = add_collection_run(db_session)
    second = add_collection_run(db_session)
    db_session.execute(update(OhlcvCandle).values(collection_run_id=first.id))
    # Half the window comes from a second collection, which is ordinary: a
    # backfill and a live collection both contribute to the same experiment.
    _, experiment = _ranking_only(db_session, history)
    midpoint = experiment.period_start + (experiment.period_end - experiment.period_start) / 2
    db_session.execute(
        update(OhlcvCandle)
        .where(OhlcvCandle.open_time >= midpoint, OhlcvCandle.open_time < experiment.period_end)
        .values(collection_run_id=second.id)
    )
    db_session.commit()

    payload, _ = _ranking_only(db_session, history)
    citations = _stored(db_session, persist_report(db_session, payload))
    assert citations["collection_run_ids"] == sorted({first.id, second.id})
    assert len(citations["collection_run_ids"]) == len(set(citations["collection_run_ids"]))


# --- D: another series must not appear ------------------------------------


def test_a_run_for_another_series_is_not_cited(db_session: Session) -> None:
    history = research_history(db_session)
    ours = add_collection_run(db_session)
    db_session.execute(update(OhlcvCandle).values(collection_run_id=ours.id))
    stranger = add_collection_run(
        db_session, symbol="OTHER/USDT", status=CollectionStatus.SUCCEEDED
    )
    db_session.commit()

    payload, _ = _ranking_only(db_session, history)
    citations = _stored(db_session, persist_report(db_session, payload))
    assert citations["collection_run_ids"] == [ours.id]
    assert stranger.id not in citations["collection_run_ids"]


# --- E: candles outside the window must not appear ------------------------


def test_a_run_whose_candles_fall_outside_the_window_is_not_cited(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    inside = add_collection_run(db_session)
    outside = add_collection_run(db_session)
    _, experiment = _ranking_only(db_session, history)
    db_session.execute(update(OhlcvCandle).values(collection_run_id=inside.id))
    # The exclusive end belongs to the next window, so a candle there is the
    # sharpest case: one bar later and the run would be someone else's.
    db_session.execute(
        update(OhlcvCandle)
        .where(OhlcvCandle.open_time >= experiment.period_end)
        .values(collection_run_id=outside.id)
    )
    db_session.commit()

    assert collection_runs_for_window(
        db_session,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        period_start=experiment.period_start,
        period_end=experiment.period_end,
    ) == (inside.id,)

    payload, _ = _ranking_only(db_session, history)
    citations = _stored(db_session, persist_report(db_session, payload))
    assert outside.id not in citations["collection_run_ids"]


# --- F: no lineage is not an invitation to invent one ---------------------


def test_absent_lineage_cites_nothing_rather_than_guessing(db_session: Session) -> None:
    history = research_history(db_session)
    db_session.execute(update(OhlcvCandle).values(collection_run_id=None))
    db_session.commit()

    payload, _ = _ranking_only(db_session, history)
    citations = _stored(db_session, persist_report(db_session, payload))
    assert citations["collection_run_ids"] == []


# --- G: a caller may not add a run the record does not support ------------


def test_a_caller_supplied_run_id_is_refused(db_session: Session) -> None:
    history = research_history(db_session)
    run = add_collection_run(db_session)
    db_session.execute(update(OhlcvCandle).values(collection_run_id=run.id))
    db_session.commit()

    payload, _ = _ranking_only(db_session, history)
    payload.body["citations"]["collection_run_ids"] = [run.id, 2_147_483_600]

    with pytest.raises(TrustedEvidenceError) as refusal:
        persist_report(db_session, payload)
    assert "collection_run_ids" in str(refusal.value)
    assert db_session.scalar(select(func.count()).select_from(AnalysisReport)) == 0


# --- the lineage joins the frozen union, not a later list -----------------


def test_the_lineage_is_part_of_the_trusted_union(db_session: Session) -> None:
    history = research_history(db_session)
    run = add_collection_run(db_session)
    db_session.execute(update(OhlcvCandle).values(collection_run_id=run.id))
    db_session.commit()

    payload, experiment = _ranking_only(db_session, history)
    trusted = reconstruct_report(db_session, payload.body)
    assert trusted.citations["collection_run_ids"] == [run.id]
    assert trusted.body is not None
    assert trusted.body["citations"]["collection_run_ids"] == [run.id]
    # Derived from the experiment's own window, so a shifted window finds it
    # too only when the candles are genuinely inside.
    assert collection_runs_for_window(
        db_session,
        exchange=experiment.exchange,
        symbol=experiment.symbol,
        timeframe=experiment.timeframe,
        period_start=experiment.period_end,
        period_end=experiment.period_end + timedelta(hours=1),
    ) in ((), (run.id,))
