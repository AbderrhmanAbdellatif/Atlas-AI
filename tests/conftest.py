"""Shared test fixtures.

The suite runs against a file-backed SQLite database so it needs no
PostgreSQL server. Tests that require real PostgreSQL behaviour (JSONB,
concurrent writers) are marked ``integration``.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

import app.database.session as session_module
from app.api.app import create_app
from app.config import Settings, reset_settings_cache
from app.database.base import Base

# Environment variables that must not leak in from the developer's shell.
_ISOLATED_ENV_KEYS = (
    "ENVIRONMENT",
    "DATABASE_URL",
    "LOG_FORMAT",
    "LOG_LEVEL",
    "TELEGRAM_ENABLED",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "LLM_PROVIDER",
    "LLM_API_KEY",
)


@pytest.fixture
def test_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    for key in _ISOLATED_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    db_path = tmp_path / "atlas_test.sqlite3"
    settings = Settings(
        _env_file=None,
        environment="test",
        log_format="console",
        database_url=f"sqlite+pysqlite:///{db_path}",
    )
    return settings


@pytest.fixture
def db_engine(test_settings: Settings) -> Iterator[None]:
    """Point the global session module at the test database and create tables."""
    session_module.dispose_engine()
    engine = session_module.get_engine(test_settings)
    Base.metadata.create_all(engine)
    # Make the module-level factory use the test engine for get_db().
    session_module.get_session_factory(test_settings)
    yield
    Base.metadata.drop_all(engine)
    session_module.dispose_engine()
    reset_settings_cache()


@pytest.fixture
def db_session(db_engine: None, test_settings: Settings) -> Iterator[Session]:
    with session_module.session_scope(test_settings) as session:
        yield session


@pytest.fixture
def client(
    test_settings: Settings, db_engine: None, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    """API client wired to the test settings.

    Two mechanisms are needed: FastAPI's dependency_overrides for injected
    settings, and a monkeypatch for the routes that call get_settings()
    directly at request time.
    """
    from app.config import get_settings as real_get_settings

    monkeypatch.setattr("app.api.routes.health.get_settings", lambda: test_settings)
    application = create_app(test_settings)
    application.dependency_overrides[real_get_settings] = lambda: test_settings
    with TestClient(application) as test_client:
        yield test_client
    application.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _clean_engine_state() -> Iterator[None]:
    """Never let engine state leak between tests."""
    yield
    session_module.dispose_engine()
    reset_settings_cache()
    os.environ.pop("ATLAS_TEST_MARKER", None)
