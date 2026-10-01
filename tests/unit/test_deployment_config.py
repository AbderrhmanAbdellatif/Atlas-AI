"""Static checks on the deployment definition.

Docker is not installed on the current development machine, so these cannot
replace an executed `docker compose up`. What they do give is a regression
net for the properties a review would otherwise have to re-read the YAML for:
no publicly bound ports, no root user, a healthcheck, and a build that
installs pinned dependencies.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
COMPOSE = PROJECT_ROOT / "docker-compose.yml"
DOCKERFILE = PROJECT_ROOT / "Dockerfile"


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def test_compose_file_is_valid_yaml_with_the_expected_services(compose: dict) -> None:
    # Amended in Phase 6 step 13, not deleted: docs/phase-6.md S7 adds exactly one
    # service, the scheduler, and this set still pins everything else.
    assert set(compose["services"]) == {"postgres", "api", "scheduler"}


def test_the_scheduler_is_its_own_process_in_the_same_image(compose: dict) -> None:
    scheduler = compose["services"]["scheduler"]
    assert scheduler["command"] == ["python", "-m", "app.scheduler.service"]
    assert scheduler["build"] == compose["services"]["api"]["build"]
    assert scheduler["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert "ports" not in scheduler  # no ingress (S13)
    # The API keeps its own command: it never runs the scheduler.
    assert "command" not in compose["services"]["api"]


def test_every_published_port_is_bound_to_loopback(compose: dict) -> None:
    """A research box must not publish PostgreSQL or an unauthenticated
    /info to the network."""
    for name, service in compose["services"].items():
        for mapping in service.get("ports", []):
            assert str(mapping).startswith("127.0.0.1:"), (
                f"service {name} publishes {mapping} on all interfaces"
            )


def test_api_waits_for_a_healthy_database(compose: dict) -> None:
    assert compose["services"]["api"]["depends_on"]["postgres"]["condition"] == "service_healthy"


def test_postgres_has_a_healthcheck_and_a_persistent_volume(compose: dict) -> None:
    postgres = compose["services"]["postgres"]
    assert "healthcheck" in postgres
    assert any("/var/lib/postgresql/data" in volume for volume in postgres["volumes"])
    assert "postgres_data" in compose["volumes"]


def test_services_restart_unless_stopped(compose: dict) -> None:
    for name, service in compose["services"].items():
        assert service.get("restart") == "unless-stopped", f"{name} would not survive a reboot"


def test_no_service_declares_trading_credentials(compose: dict) -> None:
    forbidden = ("exchange_api_key", "exchange_secret", "api_secret", "withdraw")
    raw = COMPOSE.read_text(encoding="utf-8").lower()
    for token in forbidden:
        assert token not in raw


def test_dockerfile_runs_as_a_non_root_user() -> None:
    content = DOCKERFILE.read_text(encoding="utf-8")
    assert "USER atlas" in content
    assert content.index("USER atlas") < content.index("CMD")


def test_dockerfile_declares_a_healthcheck() -> None:
    assert "HEALTHCHECK" in DOCKERFILE.read_text(encoding="utf-8")


def test_dockerfile_pins_the_python_version() -> None:
    content = DOCKERFILE.read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in content


def test_env_example_contains_no_real_secret() -> None:
    """The template must stay a template."""
    content = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    for line in content.splitlines():
        if line.startswith(("LLM_API_KEY", "TELEGRAM_BOT_TOKEN")):
            assert line.split("=", 1)[1].strip() == "", f"{line} looks like a real value"
    assert "EXCHANGE_API_KEY" not in content, "no trading credential belongs in this project"


# --- CI workflow ----------------------------------------------------------
#
# The workflow exists to run the gates that are blocked locally. It has never
# been executed, so these checks only assert that it is well-formed and that
# it cannot silently pass on a skip. They are not evidence that CI works.

WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "ci.yml"


@pytest.fixture(scope="module")
def workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_workflow_is_valid_yaml_with_the_required_jobs(workflow: dict) -> None:
    assert {"tests", "postgres", "docker"} <= set(workflow["jobs"])


def test_workflow_runs_the_untouched_independent_qa_suites(workflow: dict) -> None:
    commands = " ".join(
        str(step.get("run", "")) for step in workflow["jobs"]["tests"]["steps"]
    )
    for suite in [
        "reports/qa_tests/test_independent.py",
        "reports/evidence/final/test_release_edges.py",
        "reports/evidence/release/test_additional_edges.py",
        "reports/evidence/release/test_live_http.py",
    ]:
        assert suite in commands, f"CI does not re-run {suite}"


def test_postgres_job_uses_a_disposable_service_container(workflow: dict) -> None:
    job = workflow["jobs"]["postgres"]
    assert job["services"]["postgres"]["image"].startswith("postgres:16")
    urls = " ".join(
        str(step.get("env", {}).get("ATLAS_TEST_DATABASE_URL", ""))
        for step in job["steps"]
    )
    assert "127.0.0.1:5432" in urls, "must target the job's own service, never a remote host"


def test_postgres_job_refuses_to_pass_on_skips(workflow: dict) -> None:
    """A skipped integration suite must fail the job, not pass it."""
    steps = " ".join(str(step.get("run", "")) for step in workflow["jobs"]["postgres"]["steps"])
    assert "integration tests did not execute" in steps


def test_docker_job_verifies_build_health_restart_and_persistence(workflow: dict) -> None:
    steps = workflow["jobs"]["docker"]["steps"]
    names = " ".join(str(step.get("name", "")).lower() for step in steps)
    commands = " ".join(str(step.get("run", "")) for step in steps)
    for expected in ["build", "health", "restart", "persist"]:
        assert expected in names, f"the docker job does not cover: {expected}"
    assert "docker build" in commands
    assert "docker compose up -d" in commands
    assert "pip check" in commands
    assert "docker compose down -v" in commands, "the job must clean up after itself"


def test_docker_job_asserts_no_credential_leaks_into_container_output(workflow: dict) -> None:
    commands = " ".join(str(step.get("run", "")) for step in workflow["jobs"]["docker"]["steps"])
    assert "grep -q \"ci_only_not_a_real_secret\" stack.log" in commands
    assert "info.json" in commands


def test_workflow_never_references_a_production_database() -> None:
    """Every database URL in CI must point at a host the job itself starts.

    Checks the URLs, not prose: the word "production" legitimately appears in
    a comment stating that no production database is reachable.
    """
    raw = WORKFLOW.read_text(encoding="utf-8")
    urls = re.findall(r"postgresql(?:\+\w+)?://[^\s\"']+", raw)
    assert urls, "the workflow should exercise a database"
    for url in urls:
        host = url.split("@", 1)[1].split("/", 1)[0]
        assert host.startswith(("127.0.0.1", "localhost", "postgres:")), (
            f"CI database URL points outside the job's own services: {host}"
        )
    for forbidden in ["rds.amazonaws", "supabase", "neon.tech", "azure.com", "render.com"]:
        assert forbidden not in raw.lower(), forbidden
