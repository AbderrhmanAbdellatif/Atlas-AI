"""Run each independent QA file against its own disposable PostgreSQL database.

The reviewer's harness gives every file its own database (run_*_postgres.py).
Running all 22 in one process against one database is not the same test: the
research and experiment tables are append-only, so one file's rows make
another file's cleanup fixture fail on the trigger. That is an artefact of
the shared database, not a defect - this script removes the artefact by
giving each file a fresh database on the same disposable cluster.

Nothing here touches a user database: the cluster is the one
``scripts/local_postgres.py`` created on loopback 55432, and every database
this script makes is dropped again at the end.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
QA = ROOT / "reports/evidence/phase4_final_acceptance"
PYTHON = str(ROOT / ".venv/Scripts/python.exe")
PSQL_DSN = "postgresql+psycopg://atlas:atlas_local_test@127.0.0.1:55432/"
ADMIN = "postgresql+psycopg://atlas:atlas_local_test@127.0.0.1:55432/postgres"

FILES = sorted(
    path.name
    for path in QA.glob("test_*.py")
    if path.name != "test_live_http.py"  # network-marked, run separately
)

sys.path.insert(0, str(ROOT))
from sqlalchemy import create_engine, text  # noqa: E402

admin = create_engine(ADMIN, isolation_level="AUTOCOMMIT")
results: list[dict[str, object]] = []
databases: list[str] = []


def summarise(path: Path) -> dict[str, int]:
    root = ET.parse(path).getroot()
    suite = root[0] if root.tag == "testsuites" else root
    total = int(suite.attrib["tests"])
    failures = int(suite.attrib["failures"])
    errors = int(suite.attrib["errors"])
    skipped = int(suite.attrib["skipped"])
    return {
        "tests": total,
        "passed": total - failures - errors - skipped,
        "failed": failures,
        "errors": errors,
        "skipped": skipped,
    }


try:
    for index, name in enumerate(FILES):
        database = f"atlas_qa_f{index:02d}"
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
            connection.execute(text(f'CREATE DATABASE "{database}"'))
        databases.append(database)
        url = PSQL_DSN + database
        env = os.environ.copy()
        env.update(ATLAS_TEST_DATABASE_URL=url, DATABASE_URL=url, PYTHONPATH=str(ROOT))
        xml = OUT / f"per-file-{name}.xml"
        log = OUT / f"per-file-{name}.log"
        with log.open("w", encoding="utf-8") as sink:
            proc = subprocess.run(
                [
                    PYTHON,
                    "-m",
                    "pytest",
                    str(QA / name),
                    "-p",
                    "no:cacheprovider",
                    "-q",
                    "-rs",
                    f"--junitxml={xml}",
                ],
                cwd=ROOT,
                env=env,
                stdout=sink,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=1800,
            )
        row = {"file": name, "database": database, "exit_code": proc.returncode}
        row.update(summarise(xml) if xml.exists() else {"tests": 0})
        results.append(row)
        print(json.dumps(row), flush=True)
finally:
    for database in databases:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{database}"'))
    admin.dispose()

totals = {
    key: sum(int(row.get(key, 0)) for row in results)
    for key in ("tests", "passed", "failed", "errors", "skipped")
}
payload = {
    "files": len(results),
    "totals": totals,
    "all_exit_zero": all(row["exit_code"] == 0 for row in results),
    "results": results,
}
(OUT / "per-file-postgres.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
print(json.dumps({"totals": totals, "all_exit_zero": payload["all_exit_zero"]}, indent=2))
raise SystemExit(0 if payload["all_exit_zero"] else 1)
