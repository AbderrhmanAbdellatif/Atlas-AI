"""Static checks on the deployment definition.

Docker is not installed on the current development machine, so these cannot
replace an executed `docker compose up`. What they do give is a regression
net for the properties a review would otherwise have to re-read the YAML for:
no publicly bound ports, no root user, a healthcheck, and a build that
installs pinned dependencies.
"""

from __future__ import annotations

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
    assert set(compose["services"]) == {"postgres", "api"}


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
