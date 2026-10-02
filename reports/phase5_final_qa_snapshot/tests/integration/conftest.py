"""Shared fixtures for the PostgreSQL integration suite.

They live here rather than in one test module so that every integration
module gets them without importing across test files — importing a fixture
and then shadowing it as a parameter works, but it reads as a redefinition
and hides where the fixture really comes from.

Every fixture insists on a **disposable** database: the schema is dropped
and rebuilt around each test, so pointing these at anything real would
destroy it. Hence the explicit environment variable, and the refusal to run
against a non-PostgreSQL URL.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATABASE_URL_ENV = "ATLAS_TEST_DATABASE_URL"


def database_url() -> str:
    """The disposable test database, or a skip explaining how to provide one."""
    url = os.getenv(DATABASE_URL_ENV)
    if not url:
        pytest.skip(
            f"{DATABASE_URL_ENV} is not set; start PostgreSQL "
            "(scripts/local_postgres.py start) and point this variable at a "
            "disposable test database"
        )
    if not url.startswith("postgresql"):
        pytest.fail(f"{DATABASE_URL_ENV} must be a PostgreSQL URL, got {url.split('://')[0]}")
    return url


@pytest.fixture(scope="module")
def pg_engine() -> Iterator[Engine]:
    engine = create_engine(database_url(), pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - environment dependent
        engine.dispose()
        pytest.skip(f"PostgreSQL is not reachable: {type(exc).__name__}")
    yield engine
    engine.dispose()


def _alembic_config(engine: Engine) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option(
        "script_location", str(PROJECT_ROOT / "app" / "database" / "migrations")
    )
    config.set_main_option("sqlalchemy.url", engine.url.render_as_string(hide_password=False))
    return config


def _reset(engine: Engine) -> None:
    """Return the disposable database to empty, whatever left it dirty.

    ``downgrade base`` only removes what Alembic put there. Another suite
    that built tables with ``create_all`` leaves them behind with no
    ``alembic_version`` row, and the next ``upgrade head`` then fails with
    "relation already exists" - a test-order dependency rather than a real
    defect, but one that makes a red run mean nothing.

    Only the tables this project declares are dropped, plus Alembic's own
    version table. An unrelated table in the same database is left alone.
    """
    from app.database import models  # noqa: F401 - populate the metadata
    from app.database.base import Base

    Base.metadata.drop_all(engine)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS alembic_version"))


@pytest.fixture
def pg_schema(pg_engine: Engine) -> Iterator[Engine]:
    """A clean schema per test, built by Alembic rather than create_all.

    Using the migrations is the point: it proves the migration chain applies
    to PostgreSQL, not just to SQLite, on every single test.
    """
    config = _alembic_config(pg_engine)
    _reset(pg_engine)
    command.upgrade(config, "head")
    yield pg_engine
    command.downgrade(config, "base")
    _reset(pg_engine)


@pytest.fixture
def pg_session(pg_schema: Engine) -> Iterator[Session]:
    factory = sessionmaker(bind=pg_schema, expire_on_commit=False)
    session = factory()
    yield session
    session.rollback()
    session.close()
