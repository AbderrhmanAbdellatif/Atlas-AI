"""One canonical evidence union, and the citations that come from it.

P5C-01: provenance evidence was discovered correctly - it counted towards the
held-out budget and bounded ``as_of`` - but the ids it reached were not in the
citation union the payload was checked against. A *valid* report carrying
validation evidence plus a held-out provenance chain was therefore refused
with ``citations_disagree``: the guards saw one evidence set and the citations
saw another.

These tests fix the shape of the answer rather than the symptom. There is one
accumulator; the budget, the specification identity, ``latest_evidence_at``
and all five citation lists come from it; a payload may cite less than the
union because a builder cannot see what a chain reaches, and may never cite
more; and what is persisted is the union, so a report names every row it
rests on.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.models import AnalysisReport, OhlcvCandle, ReportKind
from app.evaluation.aggregate import aggregate_runs
from app.evaluation.report import (
    ReportError,
    build_payload,
    canonical_json,
    persist_report,
    report_hash,
    verify_report,
)
from app.evaluation.selection import TestBudgetExceeded
from app.tracking.provenance import resolve_provenance
from tests.phase5_helpers import AS_OF, add_collection_run, pairs_for, research_history

#: Enough budget that a held-out chain is allowed rather than merely tolerated.
GENEROUS = Settings(_env_file=None, max_test_consultations_per_specification=100)
#: One consultation is already on the ledger, so a budget of one is exhausted.
EXHAUSTED = Settings(_env_file=None, max_test_consultations_per_specification=1)


def _history(session: Session) -> dict[str, Any]:
    """A rule with development, validation and held-out evidence, all linked.

    Linking every candle to a collection run is what makes the provenance
    chains complete; an incomplete chain is refused for a different reason and
    would not exercise the union at all.
    """
    history = research_history(
        session, roles=("development", "validation", "test")
    )
    run = add_collection_run(session)
    session.execute(update(OhlcvCandle).values(collection_run_id=run.id))
    session.commit()
    return history


def _sources(session: Session, history: dict[str, Any]):
    digest = history["specification_hash"]
    validation_pairs = pairs_for(session, digest, "validation")
    test_pairs = pairs_for(session, digest, "test")
    chains = [
        resolve_provenance(session, evaluation_id=pair[1].evaluation_id)
        for pair in (validation_pairs[0], test_pairs[0])
    ]
    assert all(chain.complete for chain in chains), "the chains must resolve"
    return validation_pairs, test_pairs, chains


def _expected(validation_pairs, test_pairs) -> tuple[list[str], list[str]]:
    experiments = sorted(
        {validation_pairs[0][0].experiment_id, test_pairs[0][0].experiment_id}
    )
    evaluations = sorted(
        {validation_pairs[0][1].evaluation_id, test_pairs[0][1].evaluation_id}
    )
    return experiments, evaluations


def _nothing_written(session: Session) -> None:
    assert session.scalar(select(func.count()).select_from(AnalysisReport)) == 0


def _payload(shape: str, validation_pairs, chains, *, as_of=AS_OF):
    return build_payload(
        kind=ReportKind.PROVENANCE
        if shape == "provenance_only"
        else ReportKind.WALK_FORWARD_SUMMARY,
        as_of=as_of,
        filters={},
        aggregates=[] if shape == "provenance_only" else [aggregate_runs(validation_pairs)],
        provenance=chains,
        require_complete_provenance=True,
    )


# --- Case 1 and Case 2: a valid report persists ---------------------------


@pytest.mark.parametrize("shape", ["validation_plus_test", "provenance_only"])
def test_a_valid_multi_source_provenance_report_persists_the_whole_union(
    db_session: Session, shape: str
) -> None:
    history = _history(db_session)
    validation_pairs, test_pairs, chains = _sources(db_session, history)
    experiments, evaluations = _expected(validation_pairs, test_pairs)

    row = persist_report(
        db_session, _payload(shape, validation_pairs, chains), settings=GENEROUS
    )
    db_session.commit()
    identity = row.report_id

    with Session(db_session.get_bind()) as fresh:
        saved = fresh.scalar(
            select(AnalysisReport).where(AnalysisReport.report_id == identity)
        )
        assert verify_report(saved)
        assert saved.payload["citations"]["experiment_ids"] == experiments
        assert saved.payload["citations"]["evaluation_ids"] == evaluations
        assert saved.cited_experiment_ids == experiments
        assert saved.cited_evaluation_ids == evaluations
        # The held-out evidence is named, not hidden: the point of the fix is
        # that the union is persisted rather than that the row is dropped.
        assert test_pairs[0][1].evaluation_id in saved.payload["citations"]["evaluation_ids"]
        assert saved.report_hash == report_hash(saved.payload)


# --- Case 3: the same report over budget ----------------------------------


@pytest.mark.parametrize("shape", ["validation_plus_test", "provenance_only"])
def test_the_same_report_is_refused_when_the_held_out_budget_is_spent(
    db_session: Session, shape: str
) -> None:
    history = _history(db_session)
    validation_pairs, _, chains = _sources(db_session, history)

    with pytest.raises(TestBudgetExceeded):
        persist_report(
            db_session, _payload(shape, validation_pairs, chains), settings=EXHAUSTED
        )
    _nothing_written(db_session)


# --- Case 4: the same report with an as_of before its evidence ------------


@pytest.mark.parametrize("shape", ["validation_plus_test", "provenance_only"])
def test_the_same_report_is_refused_when_as_of_precedes_provenance_evidence(
    db_session: Session, shape: str
) -> None:
    history = _history(db_session)
    validation_pairs, test_pairs, chains = _sources(db_session, history)
    early = validation_pairs[0][1].period_end
    assert early < test_pairs[0][1].period_end, "the held-out window must be later"

    with pytest.raises(ReportError) as refusal:
        persist_report(
            db_session,
            _payload(shape, validation_pairs, chains, as_of=early),
            settings=GENEROUS,
        )
    assert refusal.value.reason == "as_of_precedes_evidence"
    _nothing_written(db_session)


# --- the union is content-based, not insertion-ordered --------------------


def test_the_citation_union_does_not_depend_on_input_order(db_session: Session) -> None:
    """Reversed, duplicated or re-ordered evidence produces the same report.

    A union built by appending would make the report hash depend on the order
    a caller happened to pass its chains in, which is exactly the kind of
    identity leak Phase 3 spent three rounds removing from decimals.
    """
    history = _history(db_session)
    validation_pairs, _, chains = _sources(db_session, history)
    aggregate = aggregate_runs(validation_pairs)

    def body_for(provenance, aggregates) -> dict[str, Any]:
        payload = build_payload(
            kind=ReportKind.WALK_FORWARD_SUMMARY,
            as_of=AS_OF,
            filters={},
            aggregates=aggregates,
            provenance=provenance,
            require_complete_provenance=True,
        )
        from app.evaluation.trusted import reconstruct_report

        trusted = reconstruct_report(db_session, payload.body)
        assert trusted.body is not None
        return trusted.body

    baseline = body_for(chains, [aggregate])
    variants = {
        "reversed_provenance": body_for(list(reversed(chains)), [aggregate]),
        "duplicated_provenance": body_for([*chains, *chains], [aggregate]),
        "reversed_aggregates": body_for(chains, [aggregate]),
    }
    for label, body in variants.items():
        assert body["citations"] == baseline["citations"], label
        assert canonical_json(body) == canonical_json(baseline), label
        assert report_hash(body) == report_hash(baseline), label

    # Deduplicated, and sorted rather than merely consistent.
    citations = baseline["citations"]
    for key in ("experiment_ids", "evaluation_ids"):
        assert citations[key] == sorted(set(citations[key])), key


def test_a_payload_may_not_cite_a_row_the_union_does_not_contain(
    db_session: Session,
) -> None:
    """Citing *less* than the union is allowed; citing more is not."""
    history = _history(db_session)
    validation_pairs, _, chains = _sources(db_session, history)
    development = pairs_for(db_session, history["specification_hash"], "development")

    payload = _payload("validation_plus_test", validation_pairs, chains)
    tampered = copy.deepcopy(payload.body)
    tampered["citations"]["experiment_ids"] = [development[0][0].experiment_id]
    payload.body.update(tampered)

    with pytest.raises(Exception) as refusal:
        persist_report(db_session, payload, settings=GENEROUS)
    assert "citations_disagree" in str(refusal.value)
    _nothing_written(db_session)
