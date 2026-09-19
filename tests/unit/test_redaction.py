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
from sqlalchemy.engine import make_url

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


# --- F-01: SQLAlchemy is the authority on what the password is -----------


@pytest.mark.parametrize(
    "separator",
    ["#", "/", "?", ":", "&", "=", "%", " ", "[", "]", "'", '"', "\\"],
)
def test_passwords_sqlalchemy_accepts_are_redacted(separator: str) -> None:
    """A generic URL splitter disagrees with SQLAlchemy on these characters,
    and the disagreement used to leak the password (F-01)."""
    password = f"prefix{separator}{SECRET}"
    url = f"postgresql+psycopg://atlas:{password}@localhost/atlas"
    # Guard: only meaningful while SQLAlchemy really does accept this form.
    assert make_url(url).password == password

    settings = Settings(_env_file=None, database_url=url)
    client = TestClient(create_app(settings))
    rendered = client.get("/info").text + repr(settings) + str(settings.safe_dump())
    assert SECRET not in rendered


@pytest.mark.parametrize("encoded", ["%40", "%23", "%2F", "%25"])
def test_percent_encoded_passwords_are_redacted(encoded: str) -> None:
    """SQLAlchemy decodes these before the driver sees them; whatever it
    decodes to must still never be printed."""
    url = f"postgresql+psycopg://atlas:prefix{encoded}{SECRET}@localhost/atlas"
    redacted = redact_url(url)
    assert SECRET not in redacted


def test_ambiguous_authority_is_redacted_wholesale() -> None:
    """Two '@' before the path: parsers disagree on where the password ends,
    so the whole authority goes rather than guessing."""
    url = f"postgresql+psycopg://atlas:prefix@{SECRET}@localhost/atlas"
    redacted = redact_url(url)
    assert SECRET not in redacted
    assert redacted == "postgresql+psycopg://***"


def test_username_and_host_survive_redaction() -> None:
    """Fail-closed must not mean fail-useless for ordinary URLs."""
    redacted = redact_url("postgresql+psycopg://atlas:pw@db.internal:5432/atlas")
    assert redacted == "postgresql+psycopg://atlas:***@db.internal:5432/atlas"


def test_short_password_does_not_collapse_the_whole_url() -> None:
    """A one-character password must not match a letter of the driver name
    and trigger the conservative fallback."""
    assert redact_url("postgresql://u:p@host/db") == "postgresql://u:***@host/db"


# --- F-02: credential formats that appear in real log lines --------------


@pytest.mark.parametrize(
    "message",
    [
        f"password='{SECRET}'",
        f'password="{SECRET}"',
        f'password="two words {SECRET}"',
        f"password='two words {SECRET}'",
        f"Authorization: Bearer {SECRET}",
        f"authorization={SECRET}",
        f"Proxy-Authorization: Basic {SECRET}",
        f"bearer {SECRET}",
        f"api_key = {SECRET}",
        f'{{"secret": "{SECRET}"}}',
        f"token:{SECRET}",
        f"access_key={SECRET}",
    ],
)
def test_credential_formats_are_scrubbed_from_text(message: str) -> None:
    assert SECRET not in scrub_text(message)


@pytest.mark.parametrize(
    "message",
    [
        f"password='{SECRET}'",
        f"Authorization: Bearer {SECRET}",
        f'password="two words {SECRET}"',
    ],
)
def test_credential_formats_are_scrubbed_from_logs(
    message: str, log_stream: io.StringIO
) -> None:
    get_logger("qa.final").warning(message)
    assert SECRET not in log_stream.getvalue()


@pytest.mark.parametrize(
    "message",
    [
        f"password='{SECRET}'",
        f"Authorization: Bearer {SECRET}",
        f'password="two words {SECRET}"',
    ],
)
def test_credential_formats_are_scrubbed_from_exceptions(
    message: str, log_stream: io.StringIO
) -> None:
    try:
        raise RuntimeError(message)
    except RuntimeError:
        get_logger("qa.final").exception("operation_failed")
    assert SECRET not in log_stream.getvalue()


@pytest.mark.parametrize(
    "message",
    [f"password='{SECRET}'", f"Authorization: Bearer {SECRET}"],
)
def test_credential_formats_are_scrubbed_from_stdlib_logging(
    message: str, log_stream: io.StringIO
) -> None:
    logging.getLogger("qa.thirdparty").warning(message)
    assert SECRET not in log_stream.getvalue()


def test_scrubbing_keeps_the_surrounding_message_readable() -> None:
    scrubbed = scrub_text(f"connecting to broker with password='{SECRET}' after 3 retries")
    assert "connecting to broker" in scrubbed
    assert "after 3 retries" in scrubbed
    assert SECRET not in scrubbed
