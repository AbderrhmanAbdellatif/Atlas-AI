"""Phase 5 remediation PostgreSQL verification (brief §17), on a disposable database only.

The chain, and what each step is actually for:

* ``upgrade head`` / ``alembic check`` / ``downgrade base`` / ``upgrade head``
  - the migration applies, the models match the schema, and the revision is
  reversible rather than one-way;
* **accepted data survives the new revision.** Phase 1-4 rows are written
  *before* ``0afe4998f42d`` is applied, then compared row by row after the
  upgrade, after the downgrade, and after the second upgrade. A migration
  that quietly rewrites earlier rows is the failure mode this catches;
* the two new tables appear and disappear with the revision;
* the composite references and the immutability triggers are enforced by the
  server, not only by the ORM;
* a failed migration rolls back atomically;
* a real server stop/start leaves every Phase 5 artefact intact, hash
  included.

Nothing here touches a user database: the cluster is the disposable one on
loopback 55432, and the database is created and dropped by this script.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
sys.path.insert(0, str(ROOT))

CLUSTER = "postgresql+psycopg://atlas:atlas_local_test@127.0.0.1:55432/"
DATABASE = "atlas_p5fix_checks"
URL = CLUSTER + DATABASE
PYTHON = str(ROOT / ".venv/Scripts/python.exe")
PHASE5_REVISION = "0afe4998f42d"
PHASE4_REVISION = "d28f2cabc5e3"

from sqlalchemy import create_engine, select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

results: list[dict[str, object]] = []


def gate(name: str, passed: bool, detail: object = None) -> None:
    results.append({"name": name, "status": "PASS" if passed else "FAIL", "detail": detail})
    print(json.dumps(results[-1]), flush=True)
    assert passed, name


def alembic(*args: str) -> int:
    env = os.environ.copy()
    env.update(DATABASE_URL=URL, ATLAS_TEST_DATABASE_URL=URL, PYTHONPATH=str(ROOT))
    log = OUT / ("alembic-" + "-".join(args) + ".log")
    with log.open("w", encoding="utf-8") as sink:
        return subprocess.run(
            [PYTHON, "-m", "alembic", *args],
            cwd=ROOT,
            env=env,
            stdout=sink,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=900,
        ).returncode


def postgres(*args: str) -> int:
    """``pg_ctl start`` inherits its stdout, so never give it a pipe."""
    log = OUT / ("postgres-" + "-".join(args) + ".log")
    with log.open("w", encoding="utf-8") as sink:
        return subprocess.run(
            [PYTHON, "scripts/local_postgres.py", *args],
            cwd=ROOT,
            text=True,
            stdout=sink,
            stderr=subprocess.STDOUT,
            timeout=900,
        ).returncode


def fresh_admin():  # noqa: ANN201
    return create_engine(CLUSTER + "postgres", isolation_level="AUTOCOMMIT", pool_pre_ping=True)


admin = fresh_admin()
with admin.connect() as connection:
    connection.execute(text(f'DROP DATABASE IF EXISTS "{DATABASE}"'))
    connection.execute(text(f'CREATE DATABASE "{DATABASE}"'))
os.environ.update(DATABASE_URL=URL, ATLAS_TEST_DATABASE_URL=URL)

from app.database.models import (  # noqa: E402
    AnalysisReport,
    Experiment,
    HypothesisEvaluation,
    ReportKind,
    SelectionDecision,
    SelectionDecisionKind,
)
from app.evaluation.aggregate import aggregate_runs  # noqa: E402
from app.evaluation.report import (  # noqa: E402
    build_payload,
    persist_report,
    report_hash,
    verify_report,
)
from app.evaluation.selection import (  # noqa: E402
    candidate_from_hash,
    consultation_budget,
    rank_candidates,
    record_decision,
)
from app.evaluation.suitability import judge_suitability  # noqa: E402
from app.tracking import repository as tracking  # noqa: E402
from tests.phase3_helpers import EXCHANGE, SYMBOL, TIMEFRAME  # noqa: E402
from tests.phase5_helpers import AS_OF, PERIODS, pairs_for, research_history  # noqa: E402

from datetime import timedelta  # noqa: E402

state: dict[str, object] = {}


def accepted_snapshot(session: Session) -> dict[str, object]:
    """Every Phase 1-4 row that must survive a Phase 5 migration, verbatim."""
    experiments = {
        row.experiment_id: (row.config_hash, row.status, json.dumps(row.metrics, sort_keys=True))
        for row in session.execute(select(Experiment)).scalars()
    }
    evaluations = {
        row.evaluation_id: (row.specification_hash, row.verdict, row.validation_status)
        for row in session.execute(select(HypothesisEvaluation)).scalars()
    }
    counts = {
        table: session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
        for table in (
            "ohlcv_candles",
            "collection_runs",
            "data_quality_issues",
            "experiments",
            "simulated_orders",
            "simulated_trades",
            "research_hypotheses",
            "research_evidence",
            "strategy_specifications",
            "hypothesis_evaluations",
        )
    }
    return {"experiments": experiments, "evaluations": evaluations, "counts": counts}


try:
    # ------------------------------------------- 1. seed at the Phase 4 head
    gate("upgrade-to-phase4-head", alembic("upgrade", PHASE4_REVISION) == 0)
    engine = create_engine(URL)
    with Session(engine) as session:
        history = research_history(session, roles=("development", "validation"))
        session.commit()
        state["specification_hash"] = history["specification_hash"]
        before = accepted_snapshot(session)
    gate(
        "phase4-data-seeded",
        before["counts"]["experiments"] > 0 and before["counts"]["hypothesis_evaluations"] > 0,
        before["counts"],
    )
    with engine.connect() as connection:
        tables = connection.execute(
            text(
                "SELECT count(*) FROM information_schema.tables WHERE table_name IN "
                "('analysis_reports','selection_decisions')"
            )
        ).scalar_one()
    gate("phase5-tables-absent-before-upgrade", tables == 0, {"tables": tables})

    # ------------------------------------------- 2. the chain
    engine.dispose()
    gate("alembic-upgrade-head", alembic("upgrade", "head") == 0)
    gate("alembic-check", alembic("check") == 0)

    engine = create_engine(URL)
    with Session(engine) as session:
        after_upgrade = accepted_snapshot(session)
    gate(
        "accepted-data-survives-upgrade",
        after_upgrade == before,
        {"experiments": len(after_upgrade["experiments"])},
    )
    with engine.connect() as connection:
        present = connection.execute(
            text(
                "SELECT count(*) FROM information_schema.tables WHERE table_name IN "
                "('analysis_reports','selection_decisions')"
            )
        ).scalar_one()
        triggers = connection.execute(
            text(
                "SELECT tgname FROM pg_trigger WHERE tgname IN "
                "('analysis_reports_immutable','selection_decisions_immutable') ORDER BY tgname"
            )
        ).scalars().all()
        keys = connection.execute(
            text(
                "SELECT conname FROM pg_constraint WHERE conname IN "
                "('decision_hypothesis_version','decision_specification_version') "
                "ORDER BY conname"
            )
        ).scalars().all()
    gate("phase5-tables-appear", present == 2, {"tables": present})
    gate("immutability-triggers-present", len(triggers) == 2, triggers)
    gate("composite-references-present", len(keys) == 2, keys)

    # ------------------------------------------- 3. a real Phase 5 artefact
    with Session(engine) as session:
        pairs = pairs_for(session, str(state["specification_hash"]), "development")
        aggregate = aggregate_runs(pairs)
        judgement = judge_suitability(
            session,
            exchange=EXCHANGE,
            symbol=SYMBOL,
            timeframe=TIMEFRAME,
            window_start=PERIODS[0].start,
            window_end=PERIODS[0].end - timedelta(hours=1),
        )
        payload = build_payload(
            kind=ReportKind.WALK_FORWARD_SUMMARY,
            as_of=AS_OF,
            filters=tracking.ExperimentFilter(exchange=EXCHANGE, symbol=SYMBOL).as_dict(),
            aggregates=[aggregate],
            suitability=[judgement],
        )
        report = persist_report(session, payload)
        validation_pairs = pairs_for(session, str(state["specification_hash"]), "validation")
        validation = aggregate_runs(validation_pairs) if validation_pairs else None
        candidate = candidate_from_hash(
            session, str(state["specification_hash"]), validation=validation
        )
        ranking = rank_candidates(
            [candidate],
            as_of=AS_OF,
            comparability_key=(
                validation.comparability_key if validation else aggregate.comparability_key
            ),
        )
        entries = ranking.ranked + ranking.unrankable
        decision = record_decision(
            session,
            ranking=ranking,
            candidate=entries[0].candidate,
            decision=SelectionDecisionKind.HELD,
            reason_code="migration_verification",
            report_id=report.report_id,
        )
        session.commit()
        state["report_id"] = report.report_id
        state["report_hash"] = report.report_hash
        state["decision_id"] = decision.decision_id
    gate("report-and-decision-written", bool(state["report_id"] and state["decision_id"]))

    # The server refuses to edit either, whatever the writer is.
    with Session(engine) as session:
        refused = 0
        for statement in (
            "UPDATE analysis_reports SET report_hash = '0' WHERE report_id = :id",
            "DELETE FROM analysis_reports WHERE report_id = :id",
        ):
            try:
                session.execute(text(statement), {"id": state["report_id"]})
                session.commit()
            except Exception:  # noqa: BLE001 - any refusal counts; the type is asserted in tests
                refused += 1
                session.rollback()
        gate("server-refuses-report-mutation", refused == 2, {"refused": refused})

    with Session(engine) as session:
        refused = 0
        for statement in (
            "UPDATE selection_decisions SET decision = 'promoted' WHERE decision_id = :id",
            "DELETE FROM selection_decisions WHERE decision_id = :id",
        ):
            try:
                session.execute(text(statement), {"id": state["decision_id"]})
                session.commit()
            except Exception:  # noqa: BLE001
                refused += 1
                session.rollback()
        gate("server-refuses-decision-mutation", refused == 2, {"refused": refused})

    # An orphan reference is refused by the server, and rolls back atomically.
    with Session(engine) as session:
        before_decisions = session.execute(
            text("SELECT count(*) FROM selection_decisions")
        ).scalar_one()
        orphan_refused = False
        try:
            session.execute(
                text(
                    "INSERT INTO selection_decisions (decision_id, hypothesis_id, "
                    "hypothesis_version, specification_id, specification_version, "
                    "specification_hash, decision, decided_by, reason_code, evidence, "
                    "candidates_compared, test_consultations, comparability_key, "
                    "ranking_criterion, as_of, decided_at, selection_hash) VALUES "
                    "(gen_random_uuid()::text, '00000000-0000-0000-0000-000000000000', 1, "
                    "'00000000-0000-0000-0000-000000000000', 1, :hash, 'held', 'system', "
                    "'x', '{}', 1, 0, '{}', 'validation_compounded_excess_return', "
                    "now(), now(), :sh)"
                ),
                {"hash": "0" * 64, "sh": "0" * 64},
            )
            session.commit()
        except Exception as exc:  # noqa: BLE001
            orphan_refused = "23503" in str(exc) or "foreign key" in str(exc).lower()
            session.rollback()
        after_decisions = session.execute(
            text("SELECT count(*) FROM selection_decisions")
        ).scalar_one()
        gate(
            "orphan-reference-refused-and-rolled-back",
            orphan_refused and after_decisions == before_decisions,
            {"before": before_decisions, "after": after_decisions},
        )

    # ------------------------------------------- 4. down and up again
    engine.dispose()
    gate("alembic-downgrade-one", alembic("downgrade", PHASE4_REVISION) == 0)
    engine = create_engine(URL)
    with engine.connect() as connection:
        gone = connection.execute(
            text(
                "SELECT count(*) FROM information_schema.tables WHERE table_name IN "
                "('analysis_reports','selection_decisions')"
            )
        ).scalar_one()
    gate("phase5-tables-disappear", gone == 0, {"tables": gone})
    with Session(engine) as session:
        after_downgrade = accepted_snapshot(session)
    gate("accepted-data-survives-downgrade", after_downgrade == before)

    engine.dispose()
    gate("alembic-downgrade-base", alembic("downgrade", "base") == 0)
    gate("alembic-upgrade-head-again", alembic("upgrade", "head") == 0)
    gate("alembic-check-again", alembic("check") == 0)

    # ------------------------------------------- 5. a failed migration
    # An upgrade to a revision that does not exist must leave the stamped
    # version where it was rather than half-applying anything.
    engine = create_engine(URL)
    with engine.connect() as connection:
        stamped_before = connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()
    engine.dispose()
    failed = alembic("upgrade", "notarevision") != 0
    engine = create_engine(URL)
    with engine.connect() as connection:
        stamped_after = connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()
    gate(
        "failed-migration-changes-nothing",
        failed and stamped_before == stamped_after,
        {"version": stamped_after},
    )

    # ------------------------------------------- 6. restart persistence
    engine.dispose()
    gate("postgres-stop", postgres("stop") == 0)
    gate("postgres-start", postgres("start") == 0)

    engine = create_engine(URL, pool_pre_ping=True)
    with Session(engine) as session:
        # The schema was rebuilt from base above, so re-seed and re-produce
        # one artefact, then prove it survives the bounce we just did.
        history = research_history(session, roles=("development", "validation"))
        session.commit()
        pairs = pairs_for(session, history["specification_hash"], "development")
        payload = build_payload(
            kind=ReportKind.WALK_FORWARD_SUMMARY,
            as_of=AS_OF,
            filters=tracking.ExperimentFilter(exchange=EXCHANGE, symbol=SYMBOL).as_dict(),
            aggregates=[aggregate_runs(pairs)],
        )
        row = persist_report(session, payload)
        session.commit()
        state["restart_report_id"] = row.report_id
        state["restart_hash"] = row.report_hash
        state["restart_specification"] = history["specification_hash"]
    engine.dispose()

    gate("postgres-stop-again", postgres("stop") == 0)
    gate("postgres-start-again", postgres("start") == 0)

    engine = create_engine(URL, pool_pre_ping=True)
    with Session(engine) as session:
        stored = session.execute(
            select(AnalysisReport).where(
                AnalysisReport.report_id == state["restart_report_id"]
            )
        ).scalar_one()
        gate(
            "report-survives-restart",
            stored.report_hash == state["restart_hash"]
            and report_hash(dict(stored.payload)) == stored.report_hash
            and verify_report(stored),
            {"report_hash": stored.report_hash[:12]},
        )
        reading = consultation_budget(session, str(state["restart_specification"]))
        gate(
            "budget-readable-after-restart",
            reading.budget == 1 and reading.used == 0,
            reading.as_dict(),
        )
    engine.dispose()
finally:
    cleanup = fresh_admin()
    with cleanup.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{DATABASE}"'))
    cleanup.dispose()
    admin.dispose()

payload_out = {
    "database": DATABASE,
    "revision": PHASE5_REVISION,
    "gates": results,
    "all_pass": all(row["status"] == "PASS" for row in results),
}
(OUT / "postgres-checks.json").write_text(json.dumps(payload_out, indent=2), encoding="utf-8")
print(json.dumps({"gates": len(results), "all_pass": payload_out["all_pass"]}))
raise SystemExit(0 if payload_out["all_pass"] else 1)
