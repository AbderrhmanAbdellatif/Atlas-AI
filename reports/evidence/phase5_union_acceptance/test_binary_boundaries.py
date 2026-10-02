"""Target the stdlib getMessage boundary omitted by the earlier extra-only tests."""
import io
import json
import logging

import pytest
import structlog

from app.config import Settings
from app.observability import configure_logging, get_logger

SECRET = "QA_ROUND6_SYNTHETIC_CREDENTIAL"


@pytest.mark.parametrize("channel", ["stdlib-message", "stdlib-argument", "structlog-bound", "contextvars"])
def test_binary_before_message_rendering(channel):
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    value = SECRET.encode()
    if channel == "stdlib-message":
        logging.getLogger("qa.round6").warning(value)
    elif channel == "stdlib-argument":
        logging.getLogger("qa.round6").warning("payload=%s", value)
    elif channel == "structlog-bound":
        get_logger("qa.round6").bind(details=value).warning("diagnostic")
    else:
        with structlog.contextvars.bound_contextvars(details=value):
            get_logger("qa.round6").warning("diagnostic")
    output = stream.getvalue()
    assert output.strip()
    assert SECRET not in output, output
    assert "<bytes len=" in output
    assert isinstance(json.loads(output.splitlines()[-1]), dict)


@pytest.mark.parametrize("channel", ["structlog", "stdlib"])
def test_exception_traceback_remains_useful_and_redacted(channel):
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    logger = get_logger("qa.round6") if channel == "structlog" else logging.getLogger("qa.round6")
    try:
        raise RuntimeError("password=" + SECRET)
    except RuntimeError:
        logger.exception("operation_failed")
    output = stream.getvalue()
    assert output.strip()
    assert SECRET not in output, output
    record = json.loads(output.splitlines()[-1])
    assert "Traceback" in record["exception"]
    assert "RuntimeError" in record["exception"]
