"""PostgreSQL integration tests.

Deselected by default (`-m "not integration"`); they need a live server:

    docker compose up -d postgres
    ATLAS_TEST_DATABASE_URL=postgresql+psycopg://atlas:<pw>@127.0.0.1:5432/atlas_test \
        pytest -m integration

These cover exactly what SQLite cannot prove, which is why the QA review
recorded PostgreSQL verification as BLOCKED rather than passed:
JSONB storage, real ``timestamptz`` round-tripping, server-side CHECK
enforcement, transaction rollback under a real MVCC engine, and pool
recovery after the server drops a connection.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.database.base import Base
from app.database.models import EventSeverity, SystemEvent
from tests.unit.test_migrations import PROJECT_ROOT

pytestmark = pytest.mark.integration

DATABASE_URL_ENV = "ATLAS_TEST_DATABASE_URL"


def _database_url() -> str:
    url = os.getenv(DATABASE_URL_ENV)
    if not url:
        pytest.skip(
            f"{DATABASE_URL_ENV} is not set; start PostgreSQL and point this "
            "variable at a disposable test database"
        )
    if not url.startswith("postgresql"):
        pytest.fail(f"{DATABASE_URL_ENV} must be a PostgreSQL URL, got {url.split('://')[0]}")
    return url


@pytest.fixture(scope="module")
def pg_engine() -> Iterator[Engine]:
    engine = create_engine(_database_url(), pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:  # pragma: no cover - environment dependent
        engine.dispose()
        pytest.skip(f"PostgreSQL is not reachable: {type(exc).__name__}")
    yield engine
    engine.dispose()


@pytest.fixture
def pg_schema(pg_engine: Engine) -> Iterator[Engine]:
    """A clean schema per test, created through Alembic, not create_all.

    Using the migrations here is the point: it proves the migration chain
    applies to PostgreSQL, not just to SQLite.
    """
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "app" / "database" / "migrations"))
    config.set_main_option(
        "sqlalchemy.url", pg_engine.url.render_as_string(hide_password=False)
    )

    command.downgrade(config, "base")
    command.upgrade(config, "head")
    yield pg_engine
    command.downgrade(config, "base")


@pytest.fixture
def pg_session(pg_schema: Engine) -> Iterator[Session]:
    factory = sessionmaker(bind=pg_schema, expire_on_commit=False)
    session = factory()
    yield session
    session.rollback()
    session.close()


# --- migrations -----------------------------------------------------------


def test_migration_chain_applies_to_postgresql(pg_schema: Engine) -> None:
    inspector = inspect(pg_schema)
    assert "system_events" in inspector.get_table_names()
    indexes = {index["name"] for index in inspector.get_indexes("system_events")}
    assert "ix_system_events_component_occurred_at" in indexes


def test_migrations_match_the_models_on_postgresql(pg_schema: Engine) -> None:
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    with pg_schema.connect() as connection:
        context = MigrationContext.configure(connection)
        diff = compare_metadata(context, Base.metadata)
    assert diff == [], f"models and migrations have drifted on PostgreSQL: {diff}"


def test_downgrade_removes_the_schema_on_postgresql(pg_engine: Engine) -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "app" / "database" / "migrations"))
    config.set_main_option("sqlalchemy.url", pg_engine.url.render_as_string(hide_password=False))
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    assert "system_events" not in inspect(pg_engine).get_table_names()


# --- types that differ from SQLite ---------------------------------------


def test_details_column_is_jsonb(pg_schema: Engine) -> None:
    columns = {c["name"]: c for c in inspect(pg_schema).get_columns("system_events")}
    assert str(columns["details"]["type"]).upper().startswith("JSONB")


def test_jsonb_round_trip_and_query(pg_session: Session) -> None:
    pg_session.add(
        SystemEvent(
            component="collector",
            event_type="ohlcv_fetched",
            message="fetched",
            details={"symbol": "BTC/USDT", "candles": 100, "nested": {"ok": True}},
        )
    )
    pg_session.commit()

    stored = pg_session.execute(select(SystemEvent)).scalar_one()
    assert stored.details == {"symbol": "BTC/USDT", "candles": 100, "nested": {"ok": True}}

    # JSONB containment: only meaningful on PostgreSQL.
    found = pg_session.execute(
        select(SystemEvent).where(SystemEvent.details.op("@>")(
            text("""'{"symbol": "BTC/USDT"}'::jsonb""")
        ))
    ).scalar_one()
    assert found.id == stored.id


def test_timestamptz_round_trips_with_offset(pg_session: Session) -> None:
    istanbul = timezone(timedelta(hours=3))
    original = datetime(2026, 1, 1, 15, 0, 0, tzinfo=istanbul)
    pg_session.add(
        SystemEvent(
            occurred_at=original, component="qa", event_type="tz", message="offset test"
        )
    )
    pg_session.commit()
    pg_session.expire_all()

    stored = pg_session.execute(select(SystemEvent)).scalar_one()
    assert stored.occurred_at == original
    assert stored.occurred_at.utcoffset() == timedelta(0)
    assert stored.occurred_at.hour == 12


def test_naive_datetime_is_rejected_on_postgresql(pg_session: Session) -> None:
    pg_session.add(
        SystemEvent(
            occurred_at=datetime(2026, 1, 1, 12, 0, 0),
            component="qa",
            event_type="naive",
            message="should not be stored",
        )
    )
    with pytest.raises(Exception, match="naive datetime rejected"):
        pg_session.flush()
    pg_session.rollback()


# --- constraints ----------------------------------------------------------


def test_severity_check_constraint_is_enforced_by_the_server(pg_schema: Engine) -> None:
    """QA-008 on the real engine, bypassing the ORM validator entirely."""
    with pg_schema.connect() as connection, pytest.raises((IntegrityError, DBAPIError)):
        connection.execute(
            text(
                "INSERT INTO system_events "
                "(occurred_at, component, event_type, severity, message, created_at, updated_at) "
                "VALUES (now(), 'qa', 'test', 'INVALID', 'synthetic', now(), now())"
            )
        )
        connection.commit()


@pytest.mark.parametrize("severity", list(EventSeverity))
def test_declared_severities_are_accepted_by_the_server(
    pg_schema: Engine, severity: EventSeverity
) -> None:
    with pg_schema.connect() as connection:
        connection.execute(
            text(
                "INSERT INTO system_events "
                "(occurred_at, component, event_type, severity, message, created_at, updated_at) "
                "VALUES (now(), 'qa', 'test', :severity, 'synthetic', now(), now())"
            ),
            {"severity": severity.value},
        )
        connection.commit()


def test_not_null_violation_rolls_back(pg_session: Session) -> None:
    with pytest.raises(IntegrityError):
        pg_session.add(SystemEvent(component="qa", event_type="t", message=None))
        pg_session.flush()
    pg_session.rollback()
    assert pg_session.execute(select(SystemEvent)).all() == []


# --- durability and recovery ---------------------------------------------


def test_committed_rows_survive_engine_disposal(pg_schema: Engine) -> None:
    """Restart-equivalent at the client side: drop every pooled connection."""
    factory = sessionmaker(bind=pg_schema)
    with factory() as session:
        session.add(SystemEvent(component="qa", event_type="restart", message="persist"))
        session.commit()

    pg_schema.dispose()  # every connection closed, pool emptied

    with factory() as session:
        assert session.execute(select(SystemEvent)).scalar_one().message == "persist"


def test_pool_recovers_after_the_server_closes_a_connection(pg_schema: Engine) -> None:
    """pool_pre_ping must replace a connection the server terminated.

    The backend is killed from a *separate* administrative engine while the
    pooled connection is still checked out. Issuing the kill from the same
    engine risks the pool handing back the very connection being terminated,
    which would make this test pass without proving anything - a limitation
    the QA review flagged in the previous version of this test.
    """
    admin = create_engine(_database_url(), poolclass=NullPool)
    try:
        with pg_schema.connect() as pooled:
            backend_pid = pooled.execute(text("SELECT pg_backend_pid()")).scalar_one()

            with admin.connect() as administrative:
                administrative.execute(
                    text("SELECT pg_terminate_backend(:pid)"), {"pid": backend_pid}
                )
                administrative.commit()
    except OperationalError:
        pass  # the checked-out connection dies with the backend; expected

    # A fresh checkout must succeed, on a different backend.
    with pg_schema.connect() as connection:
        new_pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
        assert connection.execute(text("SELECT 1")).scalar_one() == 1
        assert new_pid != backend_pid, "the terminated backend must not be reused"
    admin.dispose()


def test_uncommitted_work_is_invisible_to_other_sessions(pg_schema: Engine) -> None:
    factory = sessionmaker(bind=pg_schema)
    writer = factory()
    reader = factory()
    try:
        writer.add(SystemEvent(component="qa", event_type="isolation", message="pending"))
        writer.flush()  # written, not committed
        assert reader.execute(select(SystemEvent)).all() == []
        writer.rollback()
        assert reader.execute(select(SystemEvent)).all() == []
    finally:
        writer.close()
        reader.close()


def test_check_constraint_has_the_conventional_name(pg_schema: Engine) -> None:
    """The name must match the naming convention exactly, once.

    Found by running the migration against a real server: the revision
    passed an already-prefixed name to create_check_constraint, so the
    metadata convention applied a second time and PostgreSQL ended up with
    `ck_system_events_ck_system_events_severity_allowed_values`. SQLite's
    schema dump does not surface constraint names, which is why six rounds
    of SQLite-only runs never showed it.
    """
    with pg_schema.connect() as connection:
        names = connection.execute(
            text(
                "SELECT conname FROM pg_constraint "
                "WHERE contype = 'c' AND conrelid = 'system_events'::regclass"
            )
        ).scalars().all()

    assert "ck_system_events_severity_allowed_values" in names, names
    assert not [name for name in names if name.count("ck_system_events") > 1], (
        f"the naming convention was applied twice: {names}"
    )


def test_server_restart_preserves_committed_rows(pg_schema: Engine) -> None:
    """A committed row and its JSONB survive a genuine server restart.

    The engine-disposal test proves only that the client reconnects; taking
    the server down is what proves the data reached disk.

    **Opt-in** via ``ATLAS_PG_ALLOW_RESTART=1``. Restarting a server that
    other tests in this module share is disruptive, and the runner does not
    guarantee this test goes last - so it is off by default rather than
    left to destabilise the suite. The same property is verified
    standalone; see reports/evidence/postgres-verified/.
    """
    import os
    import shutil
    import subprocess
    import time
    from pathlib import Path

    if os.getenv("ATLAS_PG_ALLOW_RESTART") != "1":
        pytest.skip("set ATLAS_PG_ALLOW_RESTART=1 to allow restarting the test server")

    data_dir = Path(
        os.getenv("ATLAS_PG_STATE", Path.home() / "pgtools" / "atlas-test-cluster")
    ) / "data"
    pg_ctl = shutil.which("pg_ctl") or str(
        Path.home() / "pgtools" / "pgsql" / "bin" / "pg_ctl.exe"
    )
    if not data_dir.exists() or not Path(pg_ctl).exists():
        pytest.skip("no locally managed cluster to restart")

    with pg_schema.connect() as connection:
        connection.execute(
            text(
                "INSERT INTO system_events "
                "(occurred_at, component, event_type, severity, message, "
                " details, created_at, updated_at) "
                "VALUES (now(), 'infra', 'restart', 'info', 'survives', "
                " '{\"verified\": true}'::jsonb, now(), now())"
            )
        )
        connection.commit()

    pg_schema.dispose()
    subprocess.run(  # noqa: S603
        # -l keeps the restarted server logging to the same file; without it
        # the new postmaster inherits DEVNULL and its log is discarded.
        [pg_ctl, "-D", str(data_dir), "-l", str(data_dir.parent / "server.log"),
         "restart", "-m", "fast", "-w"],
        check=True,
        timeout=180,
        # Not capture_output: pg_ctl starts the server as a child that
        # inherits the pipe and never closes it, so a captured run never
        # returns on Windows.
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(30):
        try:
            with pg_schema.connect() as connection:
                connection.execute(text("SELECT 1"))
            break
        except Exception:  # noqa: BLE001 - waiting for the server to come back
            time.sleep(1)
    else:
        pytest.fail("the server did not come back after restart")

    with pg_schema.connect() as connection:
        row = connection.execute(
            text(
                "SELECT message, details->>'verified' FROM system_events "
                "WHERE event_type = 'restart'"
            )
        ).one()
    assert row[0] == "survives"
    assert row[1] == "true", "the JSONB value must survive too"
