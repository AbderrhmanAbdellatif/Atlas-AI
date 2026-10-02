"""The deployment smoke sequence, end to end on a disposable PostgreSQL.

P5A-06 was a script, not a boundary: ``scripts/evaluation_smoke.py`` filed a
ranking under ``key_of(runs[0])`` - a Phase 3 experiment's comparability key,
which carries no Phase 4 specification identity - while the candidate was
built from its own validation aggregate. The trusted reconstruction rebuilt
the ranking from the candidate's evidence, the two keys disagreed, and the
decision was refused. The refusal was correct; the smoke script was wrong.

Nothing caught it because the three scripts had never been run *in sequence
against a real database* by the suite. They are a deployment check, so this
is the only place where "it works" means anything: a clean migrated schema,
the three scripts in order, each exiting 0.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.engine import Engine

pytestmark = pytest.mark.integration

PROJECT_ROOT = Path(__file__).resolve().parents[2]

#: Order matters: each script builds the history the next one reads.
SEQUENCE = ("backtest_smoke.py", "research_smoke.py", "evaluation_smoke.py")


def test_the_deployment_smoke_sequence_runs_clean(pg_schema: Engine) -> None:
    """All three scripts exit 0, in order, on a freshly migrated database."""
    url = pg_schema.url.render_as_string(hide_password=False)
    environment = dict(os.environ, DATABASE_URL=url)
    # The scripts read DATABASE_URL through Settings. A stray test-database
    # variable in the ambient environment must not redirect them, and a
    # developer's .env must not either - hence an explicit, complete value.
    environment.pop("ATLAS_TEST_DATABASE_URL", None)

    for name in SEQUENCE:
        completed = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "scripts" / name)],
            cwd=str(PROJECT_ROOT),
            env=environment,
            capture_output=True,
            text=True,
            timeout=900,
        )
        assert completed.returncode == 0, (
            f"{name} exited {completed.returncode}\n"
            f"--- stdout tail ---\n{completed.stdout[-3000:]}\n"
            f"--- stderr tail ---\n{completed.stderr[-3000:]}"
        )
