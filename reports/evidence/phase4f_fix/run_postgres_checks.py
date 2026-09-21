"""PostgreSQL checks for the P4F round (brief §6).

On a disposable database of the loopback cluster only:

* the migration chain: upgrade head, ``alembic check``, downgrade base,
  upgrade head again;
* the trusted specification identity persists - the evaluation row, the
  returned result and the experiment parameters agree after a reconnect;
* an inconsistent handle cannot corrupt the metadata, and the transaction
  rolls back with nothing written;
* the TEST eligibility query returns only qualifying in-sample evaluations,
  read back through a brand-new engine;
* restart persistence: the same facts hold after the server is stopped and
  started again.

Nothing here touches a user database; the database is created and dropped by
this script.
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
sys.path.insert(0, str(ROOT))

CLUSTER = "postgresql+psycopg://atlas:atlas_local_test@127.0.0.1:55432/"
DATABASE = "atlas_p4f_checks"
URL = CLUSTER + DATABASE
PYTHON = str(ROOT / ".venv/Scripts/python.exe")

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
        proc = subprocess.run(
            [PYTHON, "-m", "alembic", *args],
            cwd=ROOT,
            env=env,
            stdout=sink,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=600,
        )
    return proc.returncode


def postgres(*args: str) -> int:
    """Drive scripts/local_postgres.py, writing output to a file.

    Not to a pipe: ``pg_ctl start`` hands the server its own stdout, so a
    captured pipe is only closed when the server exits - the wrapper would
    wait for the thing it just started to stop.
    """
    log = OUT / ("postgres-" + "-".join(args) + ".log")
    with log.open("w", encoding="utf-8") as sink:
        return subprocess.run(
            [PYTHON, "scripts/local_postgres.py", *args],
            cwd=ROOT,
            text=True,
            stdout=sink,
            stderr=subprocess.STDOUT,
            timeout=600,
        ).returncode


admin = create_engine(CLUSTER + "postgres", isolation_level="AUTOCOMMIT")
with admin.connect() as connection:
    connection.execute(text(f'DROP DATABASE IF EXISTS "{DATABASE}"'))
    connection.execute(text(f'CREATE DATABASE "{DATABASE}"'))

os.environ.update(DATABASE_URL=URL, ATLAS_TEST_DATABASE_URL=URL)

from app.backtest.config import BacktestConfig  # noqa: E402
from app.database.models import Experiment, ResearchVerdict  # noqa: E402
from app.research import repository  # noqa: E402
from app.research.hypothesis import HypothesisStatus, ResearchPeriod  # noqa: E402
from app.research.service import (  # noqa: E402
    EVALUATED_VERDICTS,
    IN_SAMPLE_ROLES,
    LifecycleError,
    SpecificationIdentityError,
    evaluate_specification,
    submit_specification,
)
from tests.phase3_helpers import EXCHANGE, NOW, START, seed_candles  # noqa: E402
from tests.phase4_helpers import hypothesis_draft, threshold_payload  # noqa: E402

from datetime import timedelta  # noqa: E402

CONFIG = BacktestConfig(
    initial_capital=__import__("decimal").Decimal(1000),
    fee_bps=__import__("decimal").Decimal(10),
    slippage_bps=__import__("decimal").Decimal(5),
    min_order_quote=__import__("decimal").Decimal(1),
)
PERIODS = (
    ResearchPeriod(role="development", start=START, end=START + timedelta(hours=6)),
    ResearchPeriod(
        role="validation", start=START + timedelta(hours=6), end=START + timedelta(hours=12)
    ),
    ResearchPeriod(role="test", start=START + timedelta(hours=12), end=START + timedelta(hours=18)),
)

state: dict[str, object] = {}

try:
    # ---------------------------------------------------- 1. the chain
    gate("alembic-upgrade-head", alembic("upgrade", "head") == 0)
    gate("alembic-check", alembic("check") == 0)
    gate("alembic-downgrade-base", alembic("downgrade", "base") == 0)
    gate("alembic-upgrade-head-again", alembic("upgrade", "head") == 0)

    engine = create_engine(URL)
    with engine.connect() as connection:
        constraints = connection.execute(
            text(
                "SELECT conname FROM pg_constraint WHERE conname IN "
                "('specification_hypothesis_version','evaluation_hypothesis_version',"
                "'evaluation_specification_version')"
            )
        ).scalars().all()
    gate("composite-foreign-keys", len(constraints) == 3, sorted(constraints))

    # ---------------------------------------------------- 2. a real run
    with Session(engine) as session:
        seed_candles(session)
        draft = hypothesis_draft(periods=PERIODS)
        stored = repository.record_hypothesis(session, draft)
        proposal = submit_specification(session, threshold_payload(), stored)
        validated = repository.transition_hypothesis(
            session, stored.hypothesis_id, to=HypothesisStatus.VALIDATED, reason="reviewed"
        )
        session.commit()
        handle = proposal.stored
        hypothesis_id = validated.hypothesis_id

        result = evaluate_specification(
            session,
            draft=draft,
            stored_hypothesis=validated,
            stored_specification=handle,
            split_role="development",
            exchange=EXCHANGE,
            config=CONFIG,
            now=NOW,
        )
        session.commit()
        state["evaluation_id"] = result.evaluation_id
        state["hash"] = result.specification_hash
        state["experiment_id"] = result.experiment_id

    # Read back through a brand-new engine: no identity map, no caching.
    verify = create_engine(URL)
    with Session(verify) as session:
        row = session.execute(
            text(
                "SELECT specification_id, specification_version, specification_hash, "
                "validation_status, experiment_id FROM hypothesis_evaluations "
                "WHERE evaluation_id = :id"
            ),
            {"id": state["evaluation_id"]},
        ).one()
        experiment = session.execute(
            select(Experiment).where(Experiment.experiment_id == state["experiment_id"])
        ).scalar_one()
        gate(
            "identity-persists",
            row.specification_hash
            == experiment.strategy_parameters["specification_hash"]
            == state["hash"],
            {
                "recorded": row.specification_hash[:12],
                "executed": experiment.strategy_parameters["specification_hash"][:12],
            },
        )
        gate("identity-version", row.specification_version == handle.version)
        gate("evaluation-accepted", row.validation_status == "accepted")

    # ---------------------------------------------------- 3. a bad handle
    with Session(verify) as session:
        before = session.execute(text("SELECT count(*) FROM hypothesis_evaluations")).scalar_one()
        refused = False
        try:
            evaluate_specification(
                session,
                draft=draft,
                stored_hypothesis=validated,
                stored_specification=dataclasses.replace(handle, specification_hash="0" * 64),
                split_role="development",
                exchange=EXCHANGE,
                config=CONFIG,
                now=NOW,
            )
        except SpecificationIdentityError:
            refused = True
        session.rollback()
        after = session.execute(text("SELECT count(*) FROM hypothesis_evaluations")).scalar_one()
        gate("bad-handle-refused", refused and before == after, {"rows": after})

    # ---------------------------------------------------- 4. eligibility
    with Session(verify) as session:
        qualifying = repository.qualifying_evaluations(
            session, str(state["hash"]), roles=IN_SAMPLE_ROLES, verdicts=EVALUATED_VERDICTS
        )
        gate(
            "eligibility-returns-only-qualifying",
            len(qualifying) == 1 and qualifying[0].split_role == "development",
            {"count": len(qualifying)},
        )
        # A refused row for the same rule changes nothing.
        repository.record_evaluation(
            session,
            hypothesis_id=hypothesis_id,
            hypothesis_version=validated.version,
            specification_id=handle.specification_id,
            specification_version=handle.version,
            specification_hash=str(state["hash"]),
            validator_version="1.0.0",
            compiler_version="1.0.0",
            split_role="development",
            verdict=ResearchVerdict.INVALID_DATA.value,
            data_quality_verdict="invalid",
            validation_status="rejected",
        )
        session.commit()
        again = repository.qualifying_evaluations(
            session, str(state["hash"]), roles=IN_SAMPLE_ROLES, verdicts=EVALUATED_VERDICTS
        )
        gate("rejected-row-is-ignored", len(again) == 1, {"count": len(again)})

    # A rule with no history at all cannot reach the test window.
    with Session(verify) as session:
        other = submit_specification(
            session,
            threshold_payload(
                name="close_above_other",
                entry={
                    "kind": "compare",
                    "left": {"kind": "price", "field": "close"},
                    "op": "gt",
                    "right": {"kind": "constant", "value": "999"},
                },
            ),
            validated,
        )
        session.commit()
        denied = False
        try:
            evaluate_specification(
                session,
                draft=draft,
                stored_hypothesis=validated,
                stored_specification=other.stored,
                split_role="test",
                exchange=EXCHANGE,
                config=CONFIG,
                now=NOW,
            )
        except LifecycleError:
            denied = True
        session.rollback()
        gate("test-denied-without-history", denied)

    # ---------------------------------------------------- 5. restart
    verify.dispose()
    engine.dispose()
    gate("postgres-stop", postgres("stop") == 0)
    gate("postgres-start", postgres("start") == 0)
    after_restart = create_engine(URL)
    with Session(after_restart) as session:
        row = session.execute(
            text(
                "SELECT specification_hash, validation_status FROM hypothesis_evaluations "
                "WHERE evaluation_id = :id"
            ),
            {"id": state["evaluation_id"]},
        ).one()
        gate(
            "identity-survives-restart",
            row.specification_hash == state["hash"] and row.validation_status == "accepted",
        )
        qualifying = repository.qualifying_evaluations(
            session, str(state["hash"]), roles=IN_SAMPLE_ROLES, verdicts=EVALUATED_VERDICTS
        )
        gate("eligibility-survives-restart", len(qualifying) == 1)

        # And the test window opens for the rule that earned it, still.
        result = evaluate_specification(
            session,
            draft=draft,
            stored_hypothesis=validated,
            stored_specification=handle,
            split_role="test",
            exchange=EXCHANGE,
            config=CONFIG,
            now=NOW,
        )
        session.commit()
        gate(
            "test-opens-after-restart",
            result.split_role == "test" and result.specification_hash == state["hash"],
        )
    after_restart.dispose()
finally:
    # A fresh engine: the restart above closed every pooled connection the
    # original admin engine held, so reusing it here fails on a dead socket.
    admin.dispose()
    cleanup = create_engine(CLUSTER + "postgres", isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    with cleanup.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{DATABASE}"'))
    cleanup.dispose()

payload = {
    "database": DATABASE,
    "gates": results,
    "all_pass": all(row["status"] == "PASS" for row in results),
}
(OUT / "postgres-checks.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
print(json.dumps({"gates": len(results), "all_pass": payload["all_pass"]}))
raise SystemExit(0 if payload["all_pass"] else 1)
