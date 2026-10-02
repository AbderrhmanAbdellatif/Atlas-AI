"""Logging pipeline: JSON shape and secret redaction."""

from __future__ import annotations

import io
import json
from collections.abc import Iterator

import pytest
import structlog

from app.config import Settings
from app.observability import configure_logging, get_logger


@pytest.fixture
def log_stream() -> Iterator[io.StringIO]:
    """Configure JSON logging into an in-memory sink and restore afterwards."""
    stream = io.StringIO()
    configure_logging(
        Settings(_env_file=None, log_format="json", log_level="INFO"),
        force=True,
        stream=stream,
    )
    yield stream
    structlog.reset_defaults()


def _last_event(stream: io.StringIO) -> dict[str, object]:
    lines = [line for line in stream.getvalue().splitlines() if line.strip()]
    assert lines, "no log output was produced"
    return json.loads(lines[-1])


def test_events_are_json_with_expected_fields(log_stream: io.StringIO) -> None:
    get_logger("test").info("collector_started", symbol="BTC/USDT")
    payload = _last_event(log_stream)
    assert payload["event"] == "collector_started"
    assert payload["symbol"] == "BTC/USDT"
    assert payload["level"] == "info"
    assert payload["logger"] == "test"
    assert str(payload["timestamp"]).endswith("Z")


def test_sensitive_keys_are_redacted(log_stream: io.StringIO) -> None:
    get_logger("test").info(
        "config_loaded",
        api_key="sk-leak",
        telegram_bot_token="123:leak",
        database_url="postgresql://u:p@h/db",
        symbol="ETH/USDT",
    )
    raw = log_stream.getvalue()
    assert "sk-leak" not in raw
    assert "123:leak" not in raw
    assert "u:p@h" not in raw
    payload = _last_event(log_stream)
    assert payload["api_key"] == "***"
    assert payload["symbol"] == "ETH/USDT"


def test_contextvars_are_included(log_stream: io.StringIO) -> None:
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id="abc123")
    try:
        get_logger("test").info("request_completed")
        assert _last_event(log_stream)["request_id"] == "abc123"
    finally:
        structlog.contextvars.clear_contextvars()


def test_level_filtering_drops_debug_when_level_is_info(log_stream: io.StringIO) -> None:
    get_logger("test").debug("should_not_appear")
    assert "should_not_appear" not in log_stream.getvalue()


def test_exceptions_are_rendered_with_traceback(log_stream: io.StringIO) -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        get_logger("test").exception("operation_failed")
    payload = _last_event(log_stream)
    assert payload["event"] == "operation_failed"
    assert "ValueError: boom" in str(payload["exception"])
