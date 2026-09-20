"""Migrations must be runnable, reversible, and match the models exactly.

A schema drift between models and migrations is invisible until deployment,
so it is asserted in CI instead.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from app.database import models  # noqa: F401 - populate metadata
from app.database.base import Base

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def alembic_config(tmp_path: Path) -> tuple[Config, str]:
    db_url = f"sqlite+pysqlite:///{tmp_path / 'migrations.sqlite3'}"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "app" / "database" / "migrations"))
    config.set_main_option("sqlalchemy.url", db_url)
    return config, db_url


def test_upgrade_head_creates_the_expected_schema(alembic_config: tuple[Config, str]) -> None:
    config, db_url = alembic_config
    command.upgrade(config, "head")

    engine = create_engine(db_url)
    inspector = inspect(engine)
    assert "system_events" in inspector.get_table_names()
    columns = {c["name"] for c in inspector.get_columns("system_events")}
    expected = {"id", "occurred_at", "component", "event_type", "severity", "message", "details"}
    assert expected <= columns
    index_names = {i["name"] for i in inspector.get_indexes("system_events")}
    assert "ix_system_events_component_occurred_at" in index_names
    engine.dispose()


def test_migrations_match_the_models(alembic_config: tuple[Config, str]) -> None:
    """After upgrade head there must be zero autogenerate diffs."""
    config, db_url = alembic_config
    command.upgrade(config, "head")

    engine = create_engine(db_url)
    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        diff = compare_metadata(context, Base.metadata)
    engine.dispose()
    assert diff == [], f"models and migrations have drifted: {diff}"


def test_downgrade_is_reversible(alembic_config: tuple[Config, str]) -> None:
    config, db_url = alembic_config
    command.upgrade(config, "head")
    command.downgrade(config, "base")

    engine = create_engine(db_url)
    assert "system_events" not in inspect(engine).get_table_names()
    engine.dispose()
