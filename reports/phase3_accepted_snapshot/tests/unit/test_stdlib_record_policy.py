"""R6-01: the binary policy must reach LogRecord.msg and .args.

``ProcessorFormatter`` builds its event by calling ``LogRecord.getMessage()``,
which runs ``str(self.msg)`` and ``self.msg % self.args``. Both happen inside
the formatter — after every structlog processor — so bytes passed as a stdlib
message or as a ``%s`` argument were rendered as ``b'...'`` and reached the
sink. A handler filter is the narrowest hook that still runs first, and these
tests pin both the behaviour and the narrowness: ordinary formatting,
exception info and structured fields must be untouched.

Assertions are made on the final emitted JSON line.
"""

from __future__ import annotations

import io
import json
import logging

import pytest

from app.config import Settings
from app.observability import BinaryPolicyFilter, configure_logging, get_logger

SECRET = "QA_ROUND6_SYNTHETIC_CREDENTIAL"


def configured() -> io.StringIO:
    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    return sink


def last_line(sink: io.StringIO) -> dict:
    lines = [line for line in sink.getvalue().splitlines() if line.strip()]
    assert lines, "an unemitted record is not a pass"
    payload = json.loads(lines[-1])
    assert isinstance(payload, dict)
    return payload


# --- the two failing cases ------------------------------------------------


def test_binary_as_the_stdlib_message_is_described() -> None:
    sink = configured()
    logging.getLogger("qa.r601").warning(SECRET.encode())

    assert SECRET not in sink.getvalue()
    assert last_line(sink)["event"] == f"<bytes len={len(SECRET)}>"


def test_binary_as_a_stdlib_argument_is_described() -> None:
    sink = configured()
    logging.getLogger("qa.r601").warning("payload=%s", SECRET.encode())

    assert SECRET not in sink.getvalue()
    assert last_line(sink)["event"] == f"payload=<bytes len={len(SECRET)}>"


@pytest.mark.parametrize(
    "payload",
    [
        b"raw",
        bytearray(b"raw"),
        memoryview(b"raw"),
        SECRET.encode("utf-16-le"),
        b"\x80\x81",
    ],
)
def test_every_binary_type_is_handled_in_msg_and_args(payload: object) -> None:
    sink = configured()
    logger = logging.getLogger("qa.r601")
    logger.warning(payload)
    logger.warning("value=%s", payload)
    logger.warning("nested=%s", {"body": payload})

    output = sink.getvalue()
    assert SECRET not in output
    assert "b'" not in output, output
    assert "bytearray(" not in output
    for line in output.splitlines():
        json.loads(line)


# --- narrowness: ordinary logging must be unaffected ----------------------


@pytest.mark.parametrize(
    ("template", "args", "expected"),
    [
        ("count=%d", (3,), "count=3"),
        ("ratio=%.2f", (1.5,), "ratio=1.50"),
        ("symbol=%s", ("BTC/USDT",), "symbol=BTC/USDT"),
        ("%s/%s", ("a", "b"), "a/b"),
        ("mapping %(a)s-%(b)s", {"a": "x", "b": "y"}, "mapping x-y"),
        ("no arguments", (), "no arguments"),
        # No args means logging does not apply %-formatting at all, so
        # the template is emitted verbatim - %% included.
        ("literal %% sign", (), "literal %% sign"),
    ],
)
def test_percent_formatting_still_works(
    template: str, args: object, expected: str
) -> None:
    sink = configured()
    logging.getLogger("qa.r601").warning(template, *(args if isinstance(args, tuple) else (args,)))

    assert last_line(sink)["event"] == expected


def test_non_binary_args_are_not_rewritten() -> None:
    """The filter must return the very same objects when nothing is binary."""
    record = logging.LogRecord(
        name="qa", level=logging.WARNING, pathname=__file__, lineno=1,
        msg="value=%s", args=("plain",), exc_info=None,
    )
    original_msg, original_args = record.msg, record.args

    assert BinaryPolicyFilter().filter(record) is True
    assert record.msg is original_msg
    assert record.args is original_args


def test_filter_is_installed_on_the_handler_not_globally() -> None:
    """Scoped: Python's logging machinery is not modified for anyone else."""
    configured()
    root = logging.getLogger()
    assert len(root.handlers) == 1
    handler = root.handlers[0]
    assert any(isinstance(f, BinaryPolicyFilter) for f in handler.filters), handler.filters
    # The root logger itself carries no filter of ours.
    assert not any(isinstance(f, BinaryPolicyFilter) for f in root.filters)


# --- exception information must survive -----------------------------------


def test_stdlib_exception_info_survives_the_filter() -> None:
    sink = configured()
    try:
        raise ValueError("ordinary failure")
    except ValueError:
        logging.getLogger("qa.r601").exception("operation_failed")

    payload = last_line(sink)
    assert payload["event"] == "operation_failed"
    assert "Traceback" in str(payload["exception"])
    assert "ValueError: ordinary failure" in str(payload["exception"])


def test_traceback_keeps_its_frames_when_a_line_is_suppressed() -> None:
    """Per-line sanitization: one unsafe line must not discard the frames.

    Suppressing the whole field threw away the traceback structure, which is
    the only reason to log it at all.
    """
    sink = configured()
    try:
        raise RuntimeError(f"password={SECRET}")
    except RuntimeError:
        get_logger("qa.r601").exception("operation_failed")

    rendered = str(last_line(sink)["exception"])
    assert SECRET not in sink.getvalue()
    assert "Traceback" in rendered
    assert "RuntimeError" in rendered


def test_stdlib_traceback_keeps_frames_too() -> None:
    sink = configured()
    try:
        raise RuntimeError(f"password={SECRET}")
    except RuntimeError:
        logging.getLogger("qa.r601").exception("operation_failed")

    rendered = str(last_line(sink)["exception"])
    assert SECRET not in sink.getvalue()
    assert "Traceback" in rendered
    assert "RuntimeError" in rendered


def test_binary_in_msg_and_exception_together() -> None:
    sink = configured()
    try:
        raise ValueError("ordinary failure")
    except ValueError:
        logging.getLogger("qa.r601").exception(SECRET.encode())

    payload = last_line(sink)
    assert SECRET not in sink.getvalue()
    assert payload["event"] == f"<bytes len={len(SECRET)}>"
    assert "Traceback" in str(payload["exception"])


# --- structured fields and request context are unaffected -----------------


def test_structured_fields_and_context_still_arrive() -> None:
    import structlog

    sink = configured()
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id="trace-me")
    try:
        get_logger("qa.r601").info("request_completed", status_code=200, duration_ms=1.5)
    finally:
        structlog.contextvars.clear_contextvars()

    payload = last_line(sink)
    assert payload["request_id"] == "trace-me"
    assert payload["status_code"] == 200
    assert payload["duration_ms"] == 1.5


def test_stdlib_extra_fields_still_arrive() -> None:
    sink = configured()
    logging.getLogger("qa.r601").warning("diagnostic", extra={"status_code": 503})

    assert last_line(sink)["status_code"] == 503
