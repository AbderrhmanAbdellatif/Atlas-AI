"""The two contract corrections, stated as tests rather than as prose.

**An experiment-bound suitability claim uses the experiment's exact persisted
window.** Not narrower, not wider, not shifted. Narrower flatters by dropping
an inconvenient bar; wider misattributes an issue from outside the run to
metrics produced inside it; shifted does both. A free-standing
``judge_suitability`` question may still use any window at all - that is a
question about a series, not a claim about a stored run, and the distinction
is what these tests pin down.

**``code_version`` is a provenance claim, so the system supplies it.** It says
which build turned these rows into these numbers. A caller-supplied
provenance claim is not provenance, so a spoofed value is replaced by the
build that is actually running rather than persisted.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.models import AnalysisReport, ReportKind
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.report import (
    build_payload,
    persist_report,
    trusted_code_version,
    verify_report,
)
from app.evaluation.suitability import judge_suitability
from app.evaluation.trusted import TrustedEvidenceError
from tests.phase3_helpers import EXCHANGE, SYMBOL, TIMEFRAME
from tests.phase5_helpers import AS_OF, pairs_for, research_history


def _development(session: Session, history: dict):
    pairs = pairs_for(session, history["specification_hash"], "development")
    experiment = pairs[0][0]
    return pairs, experiment


def _report_with_window(
    session: Session,
    history: dict,
    *,
    start,
    end,
):
    """A report citing one experiment, carrying a judgement of ``[start, end)``."""
    pairs, _ = _development(session, history)
    judgement = judge_suitability(
        session,
        exchange=EXCHANGE,
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        window_start=start,
        window_end=end,
    )
    return build_payload(
        kind=ReportKind.WALK_FORWARD_SUMMARY,
        as_of=AS_OF,
        filters={},
        aggregates=[aggregate_runs(pairs)],
        suitability=[judgement],
    )


def _nothing_written(session: Session) -> None:
    assert session.scalar(select(func.count()).select_from(AnalysisReport)) == 0


# --- 1. the experiment-bound window --------------------------------------


@pytest.mark.parametrize(
    ("label", "shift_start", "shift_end"),
    [
        ("narrower", timedelta(hours=1), timedelta(0)),
        ("narrower_at_the_end", timedelta(0), timedelta(hours=-1)),
        ("wider", timedelta(hours=-1), timedelta(0)),
        ("wider_at_the_end", timedelta(0), timedelta(hours=1)),
        ("shifted", timedelta(hours=1), timedelta(hours=1)),
    ],
)
def test_an_experiment_bound_suitability_window_must_be_the_experiments_own(
    db_session: Session, label: str, shift_start: timedelta, shift_end: timedelta
) -> None:
    """Any window but the run's own is refused, in either direction."""
    history = research_history(db_session)
    _, experiment = _development(db_session, history)
    payload = _report_with_window(
        db_session,
        history,
        start=experiment.period_start + shift_start,
        end=experiment.period_end + shift_end,
    )
    with pytest.raises(TrustedEvidenceError) as refusal:
        persist_report(db_session, payload)
    assert "persisted window" in str(refusal.value), label
    _nothing_written(db_session)


def test_the_exact_experiment_window_is_accepted(db_session: Session) -> None:
    history = research_history(db_session)
    _, experiment = _development(db_session, history)
    payload = _report_with_window(
        db_session,
        history,
        start=experiment.period_start,
        end=experiment.period_end,
    )
    row = persist_report(db_session, payload)
    db_session.flush()
    assert verify_report(row)
    stored = row.payload["suitability"][0]
    assert stored["window_start"].startswith(
        experiment.period_start.date().isoformat()
    )
    assert row.payload["suitability"][0]["series"]["symbol"] == SYMBOL


def test_a_free_standing_suitability_question_may_use_any_window(
    db_session: Session,
) -> None:
    """The API that judges an arbitrary window is untouched by the rule.

    Nothing is persisted here, and nothing claims to describe a stored run:
    this is the separate, legitimate query the contract preserves.
    """
    history = research_history(db_session)
    _, experiment = _development(db_session, history)
    for start, end in (
        (experiment.period_start + timedelta(hours=1), experiment.period_end),
        (experiment.period_start - timedelta(days=5), experiment.period_end),
        (experiment.period_start + timedelta(days=30), experiment.period_end + timedelta(days=31)),
    ):
        judgement = judge_suitability(
            db_session,
            exchange=EXCHANGE,
            symbol=SYMBOL,
            timeframe=TIMEFRAME,
            window_start=start,
            window_end=end,
        )
        assert judgement.judgement.value in {"usable", "imperfect", "unusable"}


def test_a_suitability_question_about_another_series_is_left_alone(
    db_session: Session,
) -> None:
    """A claim that overlaps no cited experiment keeps its own window."""
    history = research_history(db_session)
    pairs, experiment = _development(db_session, history)
    elsewhere = judge_suitability(
        db_session,
        exchange=EXCHANGE,
        symbol="NOT/LISTED",
        timeframe=TIMEFRAME,
        window_start=experiment.period_start + timedelta(hours=1),
        window_end=experiment.period_end + timedelta(hours=3),
    )
    payload = build_payload(
        kind=ReportKind.WALK_FORWARD_SUMMARY,
        as_of=AS_OF,
        filters={},
        aggregates=[aggregate_runs(pairs)],
        suitability=[elsewhere],
    )
    row = persist_report(db_session, payload)
    db_session.flush()
    assert verify_report(row)
    assert row.payload["suitability"][0]["series"]["symbol"] == "NOT/LISTED"


# --- 2. code_version is provenance, not metadata --------------------------


def test_a_caller_cannot_spoof_the_code_version(db_session: Session) -> None:
    history = research_history(db_session)
    _, experiment = _development(db_session, history)
    payload = _report_with_window(
        db_session, history, start=experiment.period_start, end=experiment.period_end
    )
    payload.body["versions"]["code_version"] = "qa-forged-build"

    row = persist_report(db_session, payload, code_version="qa-forged-column")
    db_session.flush()

    assert verify_report(row)
    assert row.payload["versions"]["code_version"] == trusted_code_version()
    assert row.code_version == trusted_code_version()
    assert "qa-forged-build" not in str(row.payload)
    assert row.code_version != "qa-forged-column"


def test_the_persisted_code_version_is_the_trusted_system_value(
    db_session: Session,
) -> None:
    history = research_history(db_session)
    _, experiment = _development(db_session, history)
    payload = _report_with_window(
        db_session, history, start=experiment.period_start, end=experiment.period_end
    )
    # The builder ignores its own argument for the same reason.
    stamped = build_payload(
        kind=ReportKind.WALK_FORWARD_SUMMARY,
        as_of=AS_OF,
        filters={},
        aggregates=[aggregate_runs(_development(db_session, history)[0])],
        code_version="qa-ignored-argument",
    )
    assert stamped.body["versions"]["code_version"] == trusted_code_version()

    row = persist_report(db_session, payload)
    db_session.flush()
    assert row.payload["versions"]["code_version"] == trusted_code_version()
    assert row.code_version == trusted_code_version()
