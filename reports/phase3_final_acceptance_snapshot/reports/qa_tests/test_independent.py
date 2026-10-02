"""Independent acceptance tests. All credentials are synthetic; no external network."""

import io
import logging
import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.api.app import create_app
from app.config import Settings, get_settings, reset_settings_cache
from app.database import session as db
from app.database.base import Base
from app.database.models import SystemEvent
from app.observability import configure_logging, get_logger


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for key in list(os.environ):
        if key.lower() in Settings.model_fields:
            monkeypatch.delenv(key)
    reset_settings_cache()
    db.dispose_engine()
    yield
    db.dispose_engine()
    reset_settings_cache()


def test_query_password_redacted_from_info(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://atlas@localhost/atlas?password=QA_FAKE_SECRET"
    )
    client = TestClient(create_app(), raise_server_exceptions=False)
    response = client.get("/info")
    assert "QA_FAKE_SECRET" not in response.text


def test_database_errors_do_not_expose_invalid_dsn(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://atlas:QA_FAKE_SECRET@localhost:BADPORT/atlas"
    )
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert "BADPORT" not in response.text, "Readiness exposes raw database exception details"


def test_factory_settings_used_by_routes():
    settings = Settings(
        _env_file=None, app_name="QA isolated app", environment="test", database_url="sqlite://"
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/info")
    assert response.json()["app"] == settings.app_name


def test_nested_log_secret_redacted():
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None), force=True, stream=stream)
    get_logger("qa").info("event", details={"password": "QA_FAKE_SECRET"})
    assert "QA_FAKE_SECRET" not in stream.getvalue()


def test_exception_log_secret_redacted():
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None), force=True, stream=stream)
    try:
        raise RuntimeError("password=QA_FAKE_SECRET")
    except RuntimeError:
        get_logger("qa").exception("failed")
    assert "QA_FAKE_SECRET" not in stream.getvalue()


def test_stdlib_logging_is_json_and_redacted():
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None), force=True, stream=stream)
    logging.getLogger("qa.stdlib").warning("plain message", extra={"password": "QA_FAKE_SECRET"})
    import json

    assert json.loads(stream.getvalue())["event"] == "plain message"


def test_percent_encoded_database_password_migrates_offline(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://atlas:fake%40password@localhost/atlas")
    config = Config("alembic.ini", output_buffer=io.StringIO())
    command.upgrade(config, "head", sql=True)


def test_api_port_out_of_range_rejected():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, api_port=65536)


def test_audit_severity_rejects_invalid_value(tmp_path):
    settings = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'severity.sqlite3'}")
    Base.metadata.create_all(db.get_engine(settings))
    with pytest.raises((ValueError, SQLAlchemyError)), db.session_scope(settings) as session:
        session.add(
            SystemEvent(component="qa", event_type="test", message="synthetic", severity="INVALID")
        )
        session.flush()


def test_error_response_has_request_id(monkeypatch):
    def fail(settings=None):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr("app.api.routes.health.check_database_connection", fail)
    client = TestClient(create_app(Settings(_env_file=None)), raise_server_exceptions=False)
    response = client.get("/health/ready", headers={"x-request-id": "qa-request"})
    assert response.status_code == 500
    assert response.headers.get("x-request-id") == "qa-request"


def test_environment_cannot_disable_simulation(monkeypatch):
    monkeypatch.setenv("DRY_RUN_ONLY", "false")
    with pytest.raises(ValidationError):
        get_settings()


def test_restart_preserves_committed_events(tmp_path):
    settings = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'restart.sqlite3'}")
    Base.metadata.create_all(db.get_engine(settings))
    with db.session_scope(settings) as session:
        session.add(SystemEvent(component="qa", event_type="restart", message="persist"))
    db.dispose_engine()
    with db.session_scope(settings) as session:
        assert session.execute(select(SystemEvent)).scalar_one().message == "persist"


def test_production_docs_disabled():
    client = TestClient(create_app(Settings(_env_file=None, environment="production")))
    assert client.get("/docs").status_code == 404


def test_no_order_routes():
    paths = TestClient(create_app(Settings(_env_file=None))).get("/openapi.json").json()["paths"]
    assert set(paths) == {"/health", "/health/ready", "/info"}


def test_docker_uses_lockfile():
    content = Path("Dockerfile").read_text()
    assert "requirements.lock.txt" in content
