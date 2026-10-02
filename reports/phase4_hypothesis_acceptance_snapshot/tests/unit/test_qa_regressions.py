"""Regression tests for the remaining QA findings.

One test (or group) per defect, named after it, so that a future failure
points straight at the original report entry.
"""

from __future__ import annotations

import io
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

import app.database.session as session_module
from app.api.app import create_app
from app.config import Settings
from app.database.base import Base
from app.database.models import EventSeverity, SystemEvent

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SECRET = "QA_FAKE_SECRET"


# --- QA-002: readiness must not expose driver internals -------------------


def test_readiness_does_not_expose_dsn_details_to_the_client() -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=f"postgresql+psycopg://atlas:{SECRET}@localhost:BADPORT/atlas",
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["components"]["database"]["status"] == "error"
    # Neither the credential, the malformed port, nor the driver's exception
    # class may reach an unauthenticated caller.
    assert SECRET not in response.text
    assert "BADPORT" not in response.text
    assert "ValueError" not in response.text


def test_readiness_still_reports_which_component_failed() -> None:
    """Opaque to the client, but not useless: the failing component is named."""
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url="postgresql+psycopg://a@127.0.0.1:1/x?connect_timeout=2",
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        body = client.get("/health/ready").json()
    assert body["status"] == "degraded"
    assert body["components"]["database"]["detail"] == "dependency unavailable"


# --- QA-003: routes must serve the settings the app was built with --------


def test_routes_use_the_settings_passed_to_the_factory() -> None:
    settings = Settings(
        _env_file=None, app_name="QA isolated app", environment="test", database_url="sqlite://"
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/info").json()["app"] == "QA isolated app"
        assert client.get("/health").json()["app"] == "QA isolated app"


def test_two_apps_with_different_settings_do_not_interfere() -> None:
    first = create_app(Settings(_env_file=None, app_name="App One", database_url="sqlite://"))
    second = create_app(Settings(_env_file=None, app_name="App Two", database_url="sqlite://"))
    assert TestClient(first).get("/info").json()["app"] == "App One"
    assert TestClient(second).get("/info").json()["app"] == "App Two"


# --- QA-006: migrations with URL-encoded passwords ------------------------


@pytest.mark.parametrize("encoded_password", ["fake%40password", "fake%25password", "fake%23pw"])
def test_offline_migration_survives_percent_encoded_passwords(
    encoded_password: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A '%' in a DSN must not be read as ConfigParser interpolation."""
    monkeypatch.chdir(PROJECT_ROOT)
    monkeypatch.setenv(
        "DATABASE_URL", f"postgresql+psycopg://atlas:{encoded_password}@localhost/atlas"
    )
    buffer = io.StringIO()
    config = Config("alembic.ini", output_buffer=buffer)
    command.upgrade(config, "head", sql=True)

    sql = buffer.getvalue()
    assert "CREATE TABLE system_events" in sql
    # Offline SQL generation must never embed the credential either.
    assert encoded_password not in sql


def test_migration_failure_does_not_echo_the_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(PROJECT_ROOT)
    # connect_timeout keeps the test bounded; the DSN is otherwise realistic.
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql+psycopg://atlas:{SECRET}@127.0.0.1:1/atlas?connect_timeout=2",
    )
    config = Config("alembic.ini")
    with pytest.raises(Exception) as excinfo:
        command.upgrade(config, "head")
    assert SECRET not in str(excinfo.value)


# --- QA-007: numeric bounds ----------------------------------------------


@pytest.mark.parametrize("port", [0, -1, 65536, 100000])
def test_api_port_outside_the_valid_range_is_rejected(port: int) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, api_port=port)


@pytest.mark.parametrize("port", [1, 8000, 65535])
def test_api_port_inside_the_valid_range_is_accepted(port: int) -> None:
    assert Settings(_env_file=None, api_port=port).api_port == port


def test_other_numeric_settings_are_bounded() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_pool_size=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_request_timeout_seconds=0)


def test_api_host_defaults_to_loopback() -> None:
    """An unauthenticated /info must not be served on every interface by
    default; the container opts in explicitly via API_HOST."""
    assert Settings(_env_file=None).api_host == "127.0.0.1"


# --- QA-008: severity is constrained --------------------------------------


def test_invalid_severity_is_rejected_by_the_application() -> None:
    with pytest.raises(ValueError, match="invalid severity"):
        SystemEvent(component="qa", event_type="test", message="synthetic", severity="INVALID")


def test_invalid_severity_is_rejected_on_write(db_session: Session) -> None:
    with pytest.raises((ValueError, SQLAlchemyError)):
        db_session.add(
            SystemEvent(component="qa", event_type="t", message="m", severity="CRITICAL")
        )
        db_session.flush()
    db_session.rollback()


@pytest.mark.parametrize("severity", list(EventSeverity))
def test_every_declared_severity_is_accepted(db_session: Session, severity: EventSeverity) -> None:
    db_session.add(
        SystemEvent(component="qa", event_type="t", message="m", severity=severity)
    )
    db_session.flush()
    assert db_session.execute(select(SystemEvent)).scalar_one().severity == severity.value


def test_database_rejects_invalid_severity_even_without_the_orm(tmp_path: Path) -> None:
    """The CHECK constraint must hold for writers that bypass the model."""
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'check.sqlite3'}")
    Base.metadata.create_all(engine)
    with engine.connect() as connection:
        connection.execute(text("PRAGMA foreign_keys=ON"))
        with pytest.raises(IntegrityError):
            connection.execute(
                text(
                    "INSERT INTO system_events "
                    "(occurred_at, component, event_type, severity, message, "
                    " created_at, updated_at) "
                    "VALUES ('2026-01-01', 'qa', 't', 'INVALID', 'm', "
                    "'2026-01-01', '2026-01-01')"
                )
            )
    engine.dispose()


# --- QA-009: request id on error responses --------------------------------


@pytest.mark.parametrize("supplied_id", ["qa-request", None])
def test_error_responses_carry_a_request_id(
    supplied_id: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(settings: Settings | None = None) -> tuple[bool, str | None]:
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr("app.api.routes.health.check_database_connection", fail)
    client = TestClient(
        create_app(Settings(_env_file=None, database_url="sqlite://")),
        raise_server_exceptions=False,
    )
    headers = {"x-request-id": supplied_id} if supplied_id else {}
    response = client.get("/health/ready", headers=headers)

    assert response.status_code == 500
    assert response.headers.get("x-request-id")
    if supplied_id:
        assert response.headers["x-request-id"] == supplied_id
        assert response.json()["request_id"] == supplied_id
    assert "synthetic failure" not in response.text


# --- QA-010: the image installs from the lock file ------------------------


def test_dockerfile_installs_from_the_lock_file() -> None:
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "requirements.lock.txt" in dockerfile
    assert "-r requirements.lock.txt" in dockerfile
    # The project itself must not re-resolve the pinned dependency tree.
    assert "--no-deps" in dockerfile


def test_lock_file_covers_the_declared_runtime_dependencies() -> None:
    lock = (PROJECT_ROOT / "requirements.lock.txt").read_text(encoding="utf-8").lower()
    for package in ("fastapi", "uvicorn", "sqlalchemy", "alembic", "psycopg", "structlog"):
        assert f"{package}==" in lock, f"{package} is not pinned in the lock file"


def test_dockerignore_does_not_exclude_the_lock_file() -> None:
    ignored = (PROJECT_ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert "requirements.lock.txt" not in ignored


# --- guard: engine state never leaks between apps -------------------------


def test_dispose_engine_is_idempotent() -> None:
    session_module.dispose_engine()
    session_module.dispose_engine()
    assert session_module.active_engine_count() == 0


# --- F-03: one process, several apps, no shared engine --------------------


def test_each_app_checks_its_own_database(tmp_path: Path) -> None:
    """The defect: the first app to start decided which database every later
    app talked to, so a misconfigured app reported the other one's health."""
    good = create_app(
        Settings(
            _env_file=None, app_name="Good", database_url=f"sqlite:///{tmp_path / 'good.sqlite3'}"
        )
    )
    bad = create_app(
        Settings(
            _env_file=None,
            app_name="Bad",
            database_url=f"sqlite:///{tmp_path / 'missing' / 'absent.sqlite3'}",
        )
    )
    with TestClient(good) as healthy:
        assert healthy.get("/health/ready").status_code == 200
        with TestClient(bad, raise_server_exceptions=False) as unhealthy:
            assert unhealthy.get("/health/ready").status_code == 503


def test_engines_are_keyed_by_configuration(tmp_path: Path) -> None:
    first = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'one.sqlite3'}")
    second = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'two.sqlite3'}")

    session_module.dispose_engine()
    engine_one = session_module.get_engine(first)
    engine_two = session_module.get_engine(second)

    assert engine_one is not engine_two
    assert session_module.get_engine(first) is engine_one, "same settings must reuse the pool"
    assert session_module.active_engine_count() == 2
    session_module.dispose_engine()


def test_writes_land_in_the_configured_database(tmp_path: Path) -> None:
    """Not just readiness: a write must reach this app's database only."""
    first = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'first.sqlite3'}")
    second = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'second.sqlite3'}")
    session_module.dispose_engine()
    Base.metadata.create_all(session_module.get_engine(first))
    Base.metadata.create_all(session_module.get_engine(second))

    with session_module.session_scope(first) as session:
        session.add(SystemEvent(component="qa", event_type="isolation", message="only in first"))

    with session_module.session_scope(first) as session:
        assert session.execute(select(SystemEvent)).scalar_one().message == "only in first"
    with session_module.session_scope(second) as session:
        assert session.execute(select(SystemEvent)).all() == []
    session_module.dispose_engine()


def test_disposing_one_app_leaves_the_other_usable(tmp_path: Path) -> None:
    """Shutting one app down must not close the pool another app is serving
    from - that is the flip side of sharing a module-level engine."""
    first = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'a.sqlite3'}")
    second = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'b.sqlite3'}")
    session_module.dispose_engine()
    session_module.get_engine(first)
    session_module.get_engine(second)

    session_module.dispose_engine(first)

    assert session_module.active_engine_count() == 1
    assert session_module.check_database_connection(second) == (True, None)
    session_module.dispose_engine()


# --- F-04: the image's install command must actually be valid -------------


def test_dockerfile_lock_install_command_is_accepted_by_pip() -> None:
    """A static grep for the filename proved nothing: the previous command
    contained `--require-hashes=false` and pip exited 2 before installing."""
    install_line = next(
        line
        for line in (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
        if line.startswith("RUN pip install") and "-r requirements.lock.txt" in line
    )
    arguments = shlex.split(install_line.removeprefix("RUN pip "))
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-m", "pip", *arguments, "--dry-run", "--no-index"],
        text=True,
        capture_output=True,
        timeout=120,
    )
    assert "does not take a value" not in result.stderr, result.stderr
    assert "no such option" not in result.stderr, result.stderr
    assert "unrecognized arguments" not in result.stderr, result.stderr


def test_every_dockerfile_pip_command_is_syntactically_valid() -> None:
    """Covers the project-install line too, not only the lock line."""
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    pip_lines = [
        line.rstrip(" \\")
        for line in dockerfile.splitlines()
        if line.startswith("RUN pip ") or line.strip().startswith("&& pip ")
    ]
    assert pip_lines, "the image must install something"
    for line in pip_lines:
        arguments = shlex.split(line.removeprefix("RUN pip ").removeprefix("&& pip ").strip())
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [sys.executable, "-m", "pip", *arguments, "--help"],
            text=True,
            capture_output=True,
            timeout=60,
        )
        assert "no such option" not in result.stderr, f"{line}: {result.stderr}"
        assert "does not take a value" not in result.stderr, f"{line}: {result.stderr}"
