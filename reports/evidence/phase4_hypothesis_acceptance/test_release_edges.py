"""Independent final QA: synthetic data only; never modify product source."""

import io
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from app.api.app import create_app
from app.config import Settings, reset_settings_cache
from app.database import session as db
from app.observability import configure_logging, get_logger

SECRET = "QA_FINAL_SYNTHETIC_SECRET"


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for key in list(os.environ):
        if key.lower() in Settings.model_fields:
            monkeypatch.delenv(key)
    reset_settings_cache()
    db.dispose_engine()
    yield
    db.dispose_engine()
    reset_settings_cache()


@pytest.mark.parametrize("message", [
    f"password='{SECRET}'",
    f"Authorization: Bearer {SECRET}",
    f'password="two words {SECRET}"',
])
def test_log_redaction_common_credential_formats(message):
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    get_logger("qa.final").warning(message)
    assert SECRET not in stream.getvalue(), stream.getvalue()


@pytest.mark.parametrize("separator", ["#", "/"])
def test_sqlalchemy_accepted_passwords_are_redacted(separator):
    password = f"prefix{separator}{SECRET}"
    url = f"postgresql+psycopg://atlas:{password}@localhost/atlas"
    assert make_url(url).password == password, "Ensure this is a valid SQLAlchemy credential"
    settings = Settings(_env_file=None, database_url=url)
    client = TestClient(create_app(settings))
    response = client.get("/info")
    assert response.status_code == 200
    assert SECRET not in response.text + repr(settings) + str(settings.safe_dump())


def test_docker_pip_arguments_parse_without_installing():
    install_line = next(line for line in Path("Dockerfile").read_text().splitlines()
                        if line.startswith("RUN pip install") and "-r requirements.lock.txt" in line)
    arguments = shlex.split(install_line.removeprefix("RUN pip "))
    result = subprocess.run(
        [sys.executable, "-m", "pip", *arguments, "--dry-run", "--no-index"],
        text=True, capture_output=True, timeout=30,
    )
    assert "does not take a value" not in result.stderr, result.stderr
    assert "no such option" not in result.stderr, result.stderr


def test_each_app_readiness_checks_its_own_database(tmp_path):
    good = create_app(Settings(_env_file=None, app_name="Good", database_url=f"sqlite:///{tmp_path / 'good.sqlite3'}"))
    bad = create_app(Settings(_env_file=None, app_name="Bad", database_url=f"sqlite:///{tmp_path / 'missing' / 'absent.sqlite3'}"))
    with TestClient(good) as healthy:
        assert healthy.get("/health/ready").status_code == 200
        with TestClient(bad) as unhealthy:
            response = unhealthy.get("/health/ready")
            assert response.status_code == 503, response.text
