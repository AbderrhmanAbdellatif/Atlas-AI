"""The Phase 4 research layer on real PostgreSQL.

What SQLite cannot establish: that the migration builds the four research
tables on the server, that the immutability **triggers** refuse an UPDATE or
DELETE issued outside the ORM, that the JSONB documents round-trip, that
uniqueness is the server's, and that a full research cycle - hypothesis,
specification, backtest, evaluation - survives a commit and reads back
identically.

    .venv/Scripts/python.exe scripts/local_postgres.py start
    ATLAS_TEST_DATABASE_URL=... pytest -m integration
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.backtest.config import BacktestConfig
from app.database.models import (
    HypothesisEvaluation,
    HypothesisRecord,
    ResearchVerdict,
    SpecificationRecord,
)
from app.research import repository
from app.research.hypothesis import HypothesisStatus
from app.research.model import DeterministicResearchModel, context_from_periods
from app.research.service import run_research_cycle, submit_specification
from app.strategies.spec import StrategySpecification
from tests.phase3_helpers import EXCHANGE, NOW, PRICES, SYMBOL, TIMEFRAME, seed_candles
from tests.phase4_helpers import PERIODS, hypothesis_draft, spec_payload

pytestmark = pytest.mark.integration

CONFIG = BacktestConfig(
    initial_capital=Decimal(1000),
    fee_bps=Decimal(10),
    slippage_bps=Decimal(5),
    min_order_quote=Decimal(1),
)

RESEARCH_TABLES = (
    "research_hypotheses",
    "research_evidence",
    "strategy_specifications",
    "hypothesis_evaluations",
)


def context():  # noqa: ANN201
    return context_from_periods([SYMBOL], TIMEFRAME, PERIODS, observations={"bars": len(PRICES)})


def cycle(session: Session):  # noqa: ANN201
    seed_candles(session)
    run = run_research_cycle(
        session,
        DeterministicResearchModel(fast=2, slow=4),
        context(),
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )
    session.commit()
    return run


# --- schema --------------------------------------------------------------


def test_the_migration_creates_the_research_tables(pg_schema: Engine) -> None:
    tables = set(inspect(pg_schema).get_table_names())
    assert set(RESEARCH_TABLES) <= tables


def test_the_documents_are_jsonb(pg_schema: Engine) -> None:
    inspector = inspect(pg_schema)
    for table, columns in (
        ("research_hypotheses", ("content", "provenance")),
        ("strategy_specifications", ("document", "validation_issues", "provenance")),
        ("hypothesis_evaluations", ("metrics",)),
    ):
        found = {c["name"]: str(c["type"]).upper() for c in inspector.get_columns(table)}
        for column in columns:
            assert found[column] == "JSONB", f"{table}.{column} is {found[column]}"


def test_the_signed_metric_columns_are_numeric(pg_schema: Engine) -> None:
    columns = {
        c["name"]: str(c["type"]).upper()
        for c in inspect(pg_schema).get_columns("hypothesis_evaluations")
    }
    for column in ("total_return", "benchmark_return", "excess_return", "sharpe_ratio"):
        assert "NUMERIC" in columns[column]
        assert "38" in columns[column] and "18" in columns[column]


def test_the_immutability_triggers_cover_every_research_table(pg_schema: Engine) -> None:
    with pg_schema.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT event_object_table, event_manipulation "
                "FROM information_schema.triggers WHERE trigger_name LIKE '%_immutable'"
            )
        ).all()
    found = {(table, action) for table, action in rows}
    for table in RESEARCH_TABLES:
        assert (table, "UPDATE") in found
        assert (table, "DELETE") in found


# --- persistence ---------------------------------------------------------


def test_a_full_cycle_persists_and_reads_back(pg_session: Session) -> None:
    run = cycle(pg_session)
    pg_session.expire_all()

    assert run.proposal.accepted
    assert run.evaluation is not None

    versions = repository.hypothesis_versions(pg_session, run.hypothesis.hypothesis_id)
    assert [version.status for version in versions] == ["draft", "validated", "tested"]
    assert versions[0].content == run.draft.canonical()

    specification = repository.latest_specification(
        pg_session, run.proposal.stored.specification_id
    )
    assert specification is not None
    assert specification.status == "accepted"
    rebuilt = StrategySpecification.from_canonical(dict(specification.document))
    assert rebuilt.specification_hash == specification.specification_hash

    evaluations = repository.evaluations_of(pg_session, run.hypothesis.hypothesis_id)
    assert len(evaluations) == 1
    assert evaluations[0].verdict in set(ResearchVerdict.values())
    assert evaluations[0].simulated is True
    assert evaluations[0].experiment_id == run.evaluation.experiment_id


def test_the_evidence_rows_keep_their_epistemic_kind(pg_session: Session) -> None:
    run = cycle(pg_session)
    evidence = repository.evidence_of(pg_session, run.hypothesis.hypothesis_id, version=1)
    assert evidence
    kinds = {item.kind for item in evidence}
    assert kinds <= {"fact", "source_claim", "hypothesis", "inference"}
    assert "hypothesis" in kinds  # the model's own note


def test_a_signed_metric_survives_the_server(pg_session: Session) -> None:
    run = cycle(pg_session)
    record = repository.evaluations_of(pg_session, run.hypothesis.hypothesis_id)[0]
    if record.total_return is not None:
        assert isinstance(record.total_return, Decimal)
    # Ordering through zero is the SignedExactDecimal property, on the server.
    ordered = list(
        pg_session.execute(
            select(HypothesisEvaluation.total_return).order_by(
                HypothesisEvaluation.total_return
            )
        ).scalars()
    )
    assert ordered == sorted(ordered, key=lambda value: (value is None, value))


# --- immutability at the server -----------------------------------------


def test_a_raw_update_of_a_hypothesis_is_refused(pg_session: Session) -> None:
    run = cycle(pg_session)
    with pytest.raises(DBAPIError, match="append-only"):
        pg_session.execute(
            text("UPDATE research_hypotheses SET status = 'archived' WHERE hypothesis_id = :id"),
            {"id": run.hypothesis.hypothesis_id},
        )
    pg_session.rollback()

    surviving = repository.hypothesis_versions(pg_session, run.hypothesis.hypothesis_id)
    assert [version.status for version in surviving] == ["draft", "validated", "tested"]


@pytest.mark.parametrize("table", list(RESEARCH_TABLES))
def test_a_raw_delete_is_refused_for_every_research_table(
    pg_session: Session, table: str
) -> None:
    cycle(pg_session)
    with pytest.raises(DBAPIError, match="append-only"):
        pg_session.execute(text(f"DELETE FROM {table}"))
    pg_session.rollback()
    assert pg_session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() > 0


def test_a_refused_mutation_rolls_back_without_losing_the_research(
    pg_session: Session,
) -> None:
    run = cycle(pg_session)
    with pytest.raises(DBAPIError):
        pg_session.execute(text("UPDATE strategy_specifications SET status = 'rejected'"))
    pg_session.rollback()

    # The session is usable again and the record is untouched.
    specification = repository.latest_specification(
        pg_session, run.proposal.stored.specification_id
    )
    assert specification is not None and specification.status == "accepted"


# --- uniqueness ----------------------------------------------------------


def test_a_duplicate_hypothesis_version_is_refused_by_the_server(
    pg_session: Session,
) -> None:
    stored = repository.record_hypothesis(pg_session, hypothesis_draft())
    pg_session.commit()
    original = repository.latest_hypothesis(pg_session, stored.hypothesis_id)
    assert original is not None

    pg_session.add(
        HypothesisRecord(
            hypothesis_id=stored.hypothesis_id,
            version=1,
            content_hash=original.content_hash,
            title=original.title,
            statement=original.statement,
            rationale=original.rationale,
            content=original.content,
            symbol_list=original.symbol_list,
            timeframe=original.timeframe,
            status="draft",
            author_type=original.author_type,
        )
    )
    with pytest.raises(IntegrityError):
        pg_session.flush()
    pg_session.rollback()


def test_a_duplicate_specification_version_is_refused(pg_session: Session) -> None:
    stored = repository.record_hypothesis(pg_session, hypothesis_draft())
    proposal = submit_specification(pg_session, spec_payload(), stored)
    pg_session.commit()
    record = repository.latest_specification(pg_session, proposal.stored.specification_id)
    assert record is not None

    pg_session.add(
        SpecificationRecord(
            specification_id=record.specification_id,
            version=record.version,
            specification_hash=record.specification_hash,
            hypothesis_id=record.hypothesis_id,
            hypothesis_version=record.hypothesis_version,
            name=record.name,
            declared_version=record.declared_version,
            schema_version=record.schema_version,
            timeframe=record.timeframe,
            symbol_list=record.symbol_list,
            document=record.document,
            status=record.status,
            validator_version=record.validator_version,
            author_type=record.author_type,
        )
    )
    with pytest.raises(IntegrityError):
        pg_session.flush()
    pg_session.rollback()


def test_a_duplicate_evaluation_id_is_refused(pg_session: Session) -> None:
    run = cycle(pg_session)
    existing = repository.evaluations_of(pg_session, run.hypothesis.hypothesis_id)[0]

    with pytest.raises(IntegrityError):
        repository.record_evaluation(
            pg_session,
            evaluation_id=existing.evaluation_id,
            hypothesis_id=existing.hypothesis_id,
            hypothesis_version=existing.hypothesis_version,
            specification_id=existing.specification_id,
            specification_version=existing.specification_version,
            specification_hash=existing.specification_hash,
            validator_version=existing.validator_version,
            compiler_version=existing.compiler_version,
            split_role="validation",
            verdict=ResearchVerdict.NOT_SUPPORTED.value,
            data_quality_verdict="ok",
            validation_status="accepted",
        )
    pg_session.rollback()


def test_an_unknown_verdict_is_refused_by_the_check_constraint(pg_session: Session) -> None:
    run = cycle(pg_session)
    existing = repository.evaluations_of(pg_session, run.hypothesis.hypothesis_id)[0]

    with pytest.raises((IntegrityError, DBAPIError)):
        pg_session.execute(
            text(
                "INSERT INTO hypothesis_evaluations (evaluation_id, hypothesis_id, "
                "hypothesis_version, specification_id, specification_version, "
                "specification_hash, validator_version, compiler_version, split_role, "
                "verdict, data_quality_verdict, validation_status, trades, simulated, "
                "evaluated_at) VALUES (:id, :h, 1, :s, 1, :hash, '1', '1', 'development', "
                "'definitely_profitable', 'ok', 'accepted', 0, true, now())"
            ),
            {
                "id": str(uuid.uuid4()),
                "h": existing.hypothesis_id,
                "s": existing.specification_id,
                "hash": existing.specification_hash,
            },
        )
    pg_session.rollback()


# --- reproducibility on the server --------------------------------------


def test_two_cycles_on_the_server_reproduce_the_same_identity(pg_session: Session) -> None:
    first = cycle(pg_session)
    second = run_research_cycle(
        pg_session,
        DeterministicResearchModel(fast=2, slow=4),
        context(),
        exchange=EXCHANGE,
        config=CONFIG,
        now=NOW,
    )
    pg_session.commit()

    assert first.evaluation is not None and second.evaluation is not None
    assert (
        first.proposal.stored.specification_hash == second.proposal.stored.specification_hash
    )
    one, two = first.evaluation.outcome, second.evaluation.outcome
    assert one is not None and two is not None
    assert one.config_hash == two.config_hash
    assert one.dataset_fingerprint == two.dataset_fingerprint
    assert one.metrics == two.metrics


def test_the_stored_specification_replays_to_the_same_hash(pg_session: Session) -> None:
    run = cycle(pg_session)
    record = repository.latest_specification(pg_session, run.proposal.stored.specification_id)
    assert record is not None

    rebuilt = StrategySpecification.from_canonical(dict(record.document))
    assert rebuilt.specification_hash == record.specification_hash
    assert rebuilt.canonical() == dict(record.document)


def test_a_hypothesis_transition_is_append_only_on_the_server(
    pg_session: Session,
) -> None:
    stored = repository.record_hypothesis(pg_session, hypothesis_draft())
    repository.transition_hypothesis(
        pg_session, stored.hypothesis_id, to=HypothesisStatus.VALIDATED, reason="reviewed"
    )
    pg_session.commit()

    rows = pg_session.execute(
        text(
            "SELECT version, status FROM research_hypotheses "
            "WHERE hypothesis_id = :id ORDER BY version"
        ),
        {"id": stored.hypothesis_id},
    ).all()
    assert [(version, status) for version, status in rows] == [(1, "draft"), (2, "validated")]
