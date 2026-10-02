"""Independent release acceptance probes; synthetic credentials and temporary DBs."""

import io
import json
import os

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.app import create_app
from app.api.dependencies import get_db
from app.config import Settings, reset_settings_cache
from app.database import session as db
from app.database.base import Base
from app.database.models import SystemEvent
from app.observability import configure_logging, get_logger

SECRET = "QA_RELEASE_SYNTHETIC_SECRET"
MESSAGES = {
    "python-dict-repr": repr({"password": SECRET}),
    "json-escaped-quote": json.dumps({"password": 'prefix"' + SECRET}),
    "dsn-with-space": f"connection failed: postgresql+psycopg://atlas:prefix {SECRET}@localhost/atlas",
}


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for key in list(os.environ):
        if key.lower() in Settings.model_fields:
            monkeypatch.delenv(key)
    db.dispose_engine()
    reset_settings_cache()
    yield
    db.dispose_engine()
    reset_settings_cache()


@pytest.mark.parametrize("shape", list(MESSAGES))
@pytest.mark.parametrize("channel", ["log", "exception"])
def test_credentials_in_serialized_text_are_redacted(shape, channel):
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None), force=True, stream=stream)
    logger = get_logger("qa.release")
    if channel == "log":
        logger.warning(MESSAGES[shape])
    else:
        try:
            raise RuntimeError(MESSAGES[shape])
        except RuntimeError:
            logger.exception("operation_failed")
    assert SECRET not in stream.getvalue(), stream.getvalue()


def test_request_database_dependency_is_isolated(tmp_path):
    clients = []
    for name in ["first", "second"]:
        settings = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / (name + '.sqlite3')}")
        Base.metadata.create_all(db.get_engine(settings))
        with db.session_scope(settings) as session:
            session.add(SystemEvent(component="qa", event_type="isolated", message=name))
        app = create_app(settings)

        @app.get("/qa-database")
        def read_database(session: Session = Depends(get_db)):
            return {"message": session.execute(select(SystemEvent)).scalar_one().message}

        clients.append(TestClient(app))
    with clients[0] as first, clients[1] as second:
        assert first.get("/qa-database").json() == {"message": "first"}
        assert second.get("/qa-database").json() == {"message": "second"}
    assert db.active_engine_count() == 0


def test_unparseable_url_does_not_break_info():
    settings = Settings(_env_file=None, database_url="postgresql+psycopg://atlas:[bad@host/db")
    response = TestClient(create_app(settings)).get("/info")
    assert response.status_code == 200
    assert "[bad" not in response.text
