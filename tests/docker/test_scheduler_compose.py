"""Step 13 (docs/phase-6.md S19 "Docker"): the Compose scheduler service.

Gated: runs only with ``-m docker``, ``ATLAS_ALLOW_DOCKER_TESTS=1`` and a reachable
Docker daemon. It builds the real image and starts ``postgres`` + ``scheduler``
under a throwaway project name.

Safety: an override resets ``env_file`` so the developer's ``.env`` (which may hold
a real bot token) is never read; every value is synthetic. Collection is off and
no research/report/delivery job is defined, so no exchange or Telegram request can
be made. The no-duplicate-fire property across processes is proven against
PostgreSQL by tests/integration/test_scheduler_service_postgres.py, which this
test does not repeat.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.docker

ROOT = Path(__file__).resolve().parents[2]
PROJECT = "atlas-step13-qa"
OVERRIDE = """\
services:
  postgres:
    ports: !reset []
  scheduler:
    env_file: !reset []
    environment:
      POSTGRES_PASSWORD: qa_synthetic_password
      DATABASE_URL: postgresql+psycopg://atlas:qa_synthetic_password@postgres:5432/atlas
      SCHEDULER_ENABLED: "true"
      SCHEDULER_COLLECTION_ENABLED: "false"
      SCHEDULER_PIPELINE_INTERVAL_SECONDS: "3600"
      SCHEDULER_RECONCILIATION_INTERVAL_SECONDS: "600"
      SCHEDULER_ATTEMPT_LEASE_SECONDS: "3600"
      SCHEDULER_LONGEST_EXPECTED_JOB_SECONDS: "1800"
      TELEGRAM_ENABLED: "false"
"""


def _docker_ready() -> bool:
    if os.environ.get("ATLAS_ALLOW_DOCKER_TESTS") != "1" or shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode == 0


@pytest.fixture
def compose(tmp_path):
    if not _docker_ready():
        pytest.skip("needs ATLAS_ALLOW_DOCKER_TESTS=1 and a running Docker daemon")
    override = tmp_path / "override.yml"
    override.write_text(OVERRIDE, encoding="utf-8")
    env = dict(os.environ, POSTGRES_PASSWORD="qa_synthetic_password")
    base = ["docker", "compose", "-p", PROJECT, "-f", str(ROOT / "docker-compose.yml"),
            "-f", str(override)]

    def run(*args, timeout=900):
        return subprocess.run([*base, *args], cwd=ROOT, env=env, capture_output=True,
                              text=True, timeout=timeout)

    try:
        yield run
    finally:
        run("down", "-v", "--remove-orphans", timeout=300)


def _logs_contain(run, needle, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        logs = run("logs", "scheduler", timeout=60).stdout
        if needle in logs:
            return logs
        time.sleep(2)
    raise AssertionError(f"{needle!r} never appeared in the scheduler logs")


def test_the_scheduler_service_starts_survives_restart_and_stops(compose):
    built = compose("up", "-d", "--build", "postgres", "scheduler")
    assert built.returncode == 0, built.stderr[-3000:]
    logs = _logs_contain(compose, "scheduler.started")
    assert "scheduler.reconciled" in logs  # the boot hook ran before the timers
    assert compose("restart", "scheduler").returncode == 0
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if compose("logs", "scheduler").stdout.count("scheduler.started") >= 2:
            break
        time.sleep(2)
    else:
        raise AssertionError("the scheduler did not start again after restart")
    state = compose("ps", "--format", "{{.Service}} {{.State}}").stdout
    assert "scheduler running" in state
    assert "qa_synthetic_password" not in compose("logs", "scheduler").stdout
    stopped = compose("stop", "scheduler", timeout=120)
    assert stopped.returncode == 0
    assert "scheduler.stopped" in compose("logs", "scheduler").stdout
