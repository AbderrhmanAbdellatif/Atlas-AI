"""Regression tests for QA-001 and QA-004: redaction must have no gaps.

Every test here maps to a defect that reached QA. The synthetic marker
``QA_FAKE_SECRET`` is used throughout - if it appears in any output, a real
credential would have appeared there too.
"""

from __future__ import annotations

import io
import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.config import Settings
from app.observability import configure_logging, get_logger
from app.redaction import is_sensitive_key, redact_url, redact_value, scrub_text

SECRET = "QA_FAKE_SECRET"


# --- QA-001: URL redaction ------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        f"postgresql+psycopg://atlas:{SECRET}@localhost:5432/atlas",
        f"postgresql+psycopg://atlas@localhost/atlas?password={SECRET}",
        f"postgresql+psycopg://atlas@localhost/atlas?sslmode=require&password={SECRET}",
        f"postgresql+psycopg://atlas:{SECRET}@localhost/atlas?token={SECRET}",
        f"postgresql://atlas@host/db?PASSWORD={SECRET}",
    ],
)
def test_redact_url_removes_credentials_wherever_they_hide(url: str) -> None:
    assert SECRET not in redact_url(url)


def test_redact_url_keeps_non_credential_information() -> None:
    """Redaction must not destroy what makes the value useful for support."""
    redacted = redact_url(f"postgresql+psycopg://atlas@db.internal:5432/atlas?password={SECRET}")
    assert "db.internal:5432" in redacted
    assert "/atlas" in redacted
    assert SECRET not in redacted


@pytest.mark.parametrize(
    "url",
    ["sqlite+pysqlite:///./local.sqlite3", "sqlite://", "not-a-url", ""],
)
def test_redact_url_leaves_credential_free_values_untouched(url: str) -> None:
    assert redact_url(url) == url


def test_query_password_is_redacted_from_safe_dump_and_repr() -> None:
    settings = Settings(
        _env_file=None,
        database_url=f"postgresql+psycopg://atlas@localhost/atlas?password={SECRET}",
    )
    assert SECRET not in str(settings.safe_dump())
    assert SECRET not in repr(settings)
    assert SECRET not in str(settings)


def test_query_password_is_redacted_from_the_info_endpoint() -> None:
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=f"postgresql+psycopg://atlas@localhost/atlas?password={SECRET}",
    )
    client = TestClient(create_app(settings), raise_server_exceptions=False)
    response = client.get("/info")
    assert response.status_code == 200
    assert SECRET not in response.text


# --- QA-004: log redaction ------------------------------------------------


@pytest.fixture
def log_stream() -> io.StringIO:
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    return stream


def test_nested_secrets_are_redacted(log_stream: io.StringIO) -> None:
    get_logger("qa").info(
        "collector_failed",
        details={"credentials": {"password": SECRET}, "symbol": "BTC/USDT"},
    )
    output = log_stream.getvalue()
    assert SECRET not in output
    assert "BTC/USDT" in output, "redaction must not swallow non-sensitive context"


def test_secrets_inside_lists_are_redacted(log_stream: io.StringIO) -> None:
    get_logger("qa").info("batch", items=[{"api_key": SECRET}, {"symbol": "ETH/USDT"}])
    assert SECRET not in log_stream.getvalue()


def test_exception_text_is_redacted(log_stream: io.StringIO) -> None:
    try:
        raise RuntimeError(f"connection failed: password={SECRET}")
    except RuntimeError:
        get_logger("qa").exception("operation_failed")
    output = log_stream.getvalue()
    assert SECRET not in output
    assert "RuntimeError" in output, "the traceback itself must still be logged"


def test_dsn_inside_an_exception_is_redacted(log_stream: io.StringIO) -> None:
    try:
        raise ValueError(f"bad dsn postgresql://atlas:{SECRET}@localhost/atlas")
    except ValueError:
        get_logger("qa").exception("dsn_rejected")
    assert SECRET not in log_stream.getvalue()


def test_interpolated_message_is_scrubbed(log_stream: io.StringIO) -> None:
    get_logger("qa").warning(f"retrying with token={SECRET}")
    assert SECRET not in log_stream.getvalue()


# --- QA-005: stdlib logging shares the pipeline ---------------------------


def test_stdlib_records_are_rendered_as_json(log_stream: io.StringIO) -> None:
    logging.getLogger("qa.thirdparty").warning("plain message")
    payload = json.loads(log_stream.getvalue().strip().splitlines()[-1])
    assert payload["event"] == "plain message"
    assert payload["level"] == "warning"
    assert payload["logger"] == "qa.thirdparty"


def test_stdlib_extra_fields_are_redacted(log_stream: io.StringIO) -> None:
    logging.getLogger("qa.thirdparty").warning("connecting", extra={"password": SECRET})
    assert SECRET not in log_stream.getvalue()


# --- primitives -----------------------------------------------------------


@pytest.mark.parametrize(
    "key", ["password", "PASSWORD", "db_password", "api_key", "TELEGRAM_BOT_TOKEN", "dsn"]
)
def test_sensitive_key_detection(key: str) -> None:
    assert is_sensitive_key(key) is True


@pytest.mark.parametrize("key", ["symbol", "timeframe", "candles", "component", 42, None])
def test_non_sensitive_keys_are_left_alone(key: object) -> None:
    assert is_sensitive_key(key) is False


def test_redact_value_is_depth_bounded() -> None:
    """Deeply nested input must terminate rather than recurse without bound."""
    payload: dict[str, object] = {"password": SECRET}
    for _ in range(50):
        payload = {"nested": payload}
    assert SECRET not in str(redact_value(payload))


def test_scrub_text_preserves_ordinary_text() -> None:
    assert scrub_text("fetched 100 candles for BTC/USDT") == "fetched 100 candles for BTC/USDT"
