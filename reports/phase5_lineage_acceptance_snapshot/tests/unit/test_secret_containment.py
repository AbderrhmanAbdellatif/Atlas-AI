"""R-01: no synthetic credential may reach emitted output, in any shape.

The release review's finding was that regex-over-text is the wrong primary
boundary. These tests assert the replacement design, in two halves:

* **Containment at the source** - the application never puts a credential
  into a log field in the first place (`app/errors.py`, `safe_url_summary`).
* **Sanitization as defence in depth** - text that arrives from elsewhere is
  parsed where it can be parsed, and suppressed entirely where it cannot.

Every credential here is synthetic. The single assertion that matters is
that ``SECRET`` never appears in the emitted stream.
"""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path

import pytest

from app.config import Settings
from app.database.session import check_database_connection, dispose_engine
from app.errors import ErrorCode, classify_database_error, error_context
from app.observability import configure_logging, get_logger
from app.redaction import (
    SUPPRESSED,
    contains_credential_marker,
    safe_url_summary,
    sanitize_text,
)

SECRET = "QA_RELEASE_SYNTHETIC_SECRET"


@pytest.fixture
def log_stream() -> io.StringIO:
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    return stream


def emitted(stream: io.StringIO) -> str:
    return stream.getvalue()


# --- the six R-01 shapes, through every channel --------------------------

SHAPES = {
    "python-dict-repr": repr({"password": SECRET}),
    "python-dict-repr-nested": repr({"db": {"password": SECRET}}),
    "json-escaped-quote": json.dumps({"password": 'prefix"' + SECRET}),
    "json-escaped-backslash": json.dumps({"password": "prefix\\" + SECRET}),
    "json-nested": json.dumps({"outer": {"token": SECRET}}),
    "dsn-with-space": (
        f"connection failed: postgresql+psycopg://atlas:prefix {SECRET}@localhost/atlas"
    ),
    "dsn-with-hash": f"postgresql+psycopg://atlas:prefix#{SECRET}@localhost/atlas",
    "dsn-with-at": f"postgresql+psycopg://atlas:prefix@{SECRET}@localhost/atlas",
    "dsn-in-sentence": (
        f"could not connect to postgresql://atlas:{SECRET}@db:5432/atlas, retrying"
    ),
    "single-quoted": f"password='{SECRET}'",
    "double-quoted-spaces": f'password="two words {SECRET}"',
    "bearer": f"Authorization: Bearer {SECRET}",
    "kv-bare": f"api_key={SECRET}",
}


@pytest.mark.parametrize("shape", list(SHAPES))
def test_sanitize_text_removes_the_secret(shape: str) -> None:
    assert SECRET not in sanitize_text(SHAPES[shape])


@pytest.mark.parametrize("shape", list(SHAPES))
def test_structured_log_message_never_carries_the_secret(
    shape: str, log_stream: io.StringIO
) -> None:
    get_logger("qa.release").warning(SHAPES[shape])
    assert SECRET not in emitted(log_stream)


@pytest.mark.parametrize("shape", list(SHAPES))
def test_exception_traceback_never_carries_the_secret(
    shape: str, log_stream: io.StringIO
) -> None:
    try:
        raise RuntimeError(SHAPES[shape])
    except RuntimeError:
        get_logger("qa.release").exception("operation_failed")
    output = emitted(log_stream)
    assert SECRET not in output
    assert "operation_failed" in output, "the event itself must still be logged"


@pytest.mark.parametrize("shape", list(SHAPES))
def test_stdlib_logging_never_carries_the_secret(shape: str, log_stream: io.StringIO) -> None:
    logging.getLogger("qa.thirdparty").warning(SHAPES[shape])
    assert SECRET not in emitted(log_stream)


@pytest.mark.parametrize("shape", list(SHAPES))
def test_structured_field_values_never_carry_the_secret(
    shape: str, log_stream: io.StringIO
) -> None:
    get_logger("qa.release").warning("third_party_output", detail=SHAPES[shape])
    assert SECRET not in emitted(log_stream)


# --- structural parsing beats pattern matching ---------------------------

def test_python_literal_is_parsed_not_pattern_matched() -> None:
    """A repr() dict is re-serialised from parsed values, so quoting cannot
    be got wrong."""
    result = sanitize_text(repr({"password": SECRET, "symbol": "BTC/USDT"}))
    assert SECRET not in result
    assert "BTC/USDT" in result, "non-sensitive context must survive"


def test_json_document_is_parsed_not_pattern_matched() -> None:
    result = sanitize_text(json.dumps({"password": 'a"b' + SECRET, "symbol": "ETH/USDT"}))
    assert SECRET not in result
    assert "ETH/USDT" in result
    json.loads(result)  # must still be valid JSON


def test_embedded_dsn_password_with_any_character_is_removed() -> None:
    for separator in ["#", "/", " ", "?", "%", ":", "[", "'", '"']:
        message = (
            f"connect failed postgresql://atlas:pre{separator}{SECRET}@host:5432/db (retry 1)"
        )
        assert SECRET not in sanitize_text(message), separator


# --- the suppression boundary --------------------------------------------

def test_ambiguous_text_is_suppressed_entirely_not_partially() -> None:
    """A fragment of a secret is still a secret: suppress the whole field."""
    partially_redacted = f'{{"password": "***"{SECRET}"}}'
    assert sanitize_text(partially_redacted) == SUPPRESSED


def test_marker_detection_requires_a_properly_terminated_value() -> None:
    assert contains_credential_marker('{"password": "***"}') is False
    assert contains_credential_marker('{"password": "***"leftover"}') is True
    assert contains_credential_marker("postgresql://u:***@host/db") is False
    assert contains_credential_marker(f"postgresql://u:{SECRET}@host/db") is True


def test_ordinary_text_is_never_suppressed() -> None:
    """Suppression must not swallow normal diagnostics."""
    for message in [
        "fetched 100 candles for BTC/USDT",
        "database_engine_created dialect=postgresql host=db port=5432",
        "backtest finished: 42 trades, profit factor 1.3",
        "GET /health/ready -> 503",
    ]:
        assert sanitize_text(message) == message


# --- containment at the source -------------------------------------------

def test_database_failure_reports_a_code_not_a_driver_message() -> None:
    """The root cause: check_database_connection used to return str(exc),
    which embeds the DSN."""
    dispose_engine()
    settings = Settings(
        _env_file=None,
        database_url=f"postgresql+psycopg://atlas:{SECRET}@127.0.0.1:1/atlas?connect_timeout=1",
    )
    ok, error_code = check_database_connection(settings)
    dispose_engine()

    assert ok is False
    assert error_code == ErrorCode.DATABASE_UNAVAILABLE
    assert SECRET not in str(error_code)


def test_database_failure_log_line_carries_no_credential(log_stream: io.StringIO) -> None:
    dispose_engine()
    settings = Settings(
        _env_file=None,
        database_url=f"postgresql+psycopg://atlas:{SECRET}@127.0.0.1:1/atlas?connect_timeout=1",
    )
    check_database_connection(settings)
    dispose_engine()
    assert SECRET not in emitted(log_stream)


def test_engine_lifecycle_logs_carry_no_credential(tmp_path) -> None:
    """Configured inside the test body, not in a fixture: pytest's logging
    plugin restores root handlers after the setup phase, which would discard
    a handler installed by a fixture."""
    from app.database.session import get_engine

    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)

    dispose_engine()
    settings = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'x.sqlite3'}")
    get_engine(settings)
    dispose_engine(settings)

    output = stream.getvalue()
    assert "database_engine_created" in output, output
    assert "***" not in output, "a summary has nothing to redact in the first place"
    assert "sqlite" in output


def test_safe_url_summary_never_reads_the_password() -> None:
    summary = safe_url_summary(
        f"postgresql+psycopg://atlas:{SECRET}@db.internal:5432/atlas?password={SECRET}"
    )
    assert SECRET not in str(summary)
    assert summary == {
        "dialect": "postgresql+psycopg",
        "host": "db.internal",
        "port": 5432,
        "database": "atlas",
    }


def test_error_context_excludes_the_exception_message() -> None:
    exc = RuntimeError(f"connect failed with password={SECRET}")
    context = error_context(exc, ErrorCode.DATABASE_UNAVAILABLE)
    assert SECRET not in str(context)
    assert context["error_type"] == "RuntimeError"
    assert context["error_code"] == "database_unavailable"


@pytest.mark.parametrize(
    ("exception", "expected"),
    [
        (ValueError("bad port"), ErrorCode.DATABASE_CONFIG_INVALID),
        (OSError("connection refused"), ErrorCode.DATABASE_UNAVAILABLE),
    ],
)
def test_database_errors_are_classified_without_reading_the_message(
    exception: Exception, expected: ErrorCode
) -> None:
    assert classify_database_error(exception) is expected


# --- logging must survive running migrations in the same process ---------


def test_running_migrations_does_not_silence_application_logging(tmp_path) -> None:
    """Found while fixing R-01, and a production bug in its own right.

    ``fileConfig`` defaults to ``disable_existing_loggers=True``, so Alembic
    silenced every logger already created in the process. A deploy that runs
    migrations and then serves in the same process would lose all of its
    logging - and therefore its audit trail - with no error anywhere.
    """
    from alembic import command
    from alembic.config import Config

    from app.database.session import get_engine

    project_root = Path(__file__).resolve().parents[2]
    database_url = f"sqlite:///{tmp_path / 'migrated.sqlite3'}"

    alembic_config = Config(str(project_root / "alembic.ini"))
    alembic_config.set_main_option(
        "script_location", str(project_root / "app" / "database" / "migrations")
    )
    alembic_config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(alembic_config, "head")

    # Configure logging *after* the migration, exactly as a startup sequence
    # would, and confirm application events still reach the sink.
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    assert logging.getLogger("app.database.session").disabled is False

    dispose_engine()
    get_engine(Settings(_env_file=None, database_url=database_url))
    dispose_engine()

    assert "database_engine_created" in stream.getvalue()
