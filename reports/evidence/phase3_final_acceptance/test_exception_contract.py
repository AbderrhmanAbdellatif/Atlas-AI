"""Separate functional benign tracebacks from documented suppression of unsafe text."""
import io
import json
import logging

import pytest

from app.config import Settings
from app.observability import configure_logging, get_logger


@pytest.mark.parametrize("channel", ["structlog", "stdlib"])
@pytest.mark.parametrize("sensitive", [False, True])
def test_exception_contract(channel, sensitive):
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    logger = get_logger("qa.round6") if channel == "structlog" else logging.getLogger("qa.round6")
    message = "password=QA_ROUND6_EXCEPTION_SECRET" if sensitive else "disposable operation failed"
    try:
        raise RuntimeError(message)
    except RuntimeError:
        logger.exception("operation_failed")
    output = stream.getvalue()
    assert output.strip()
    assert "QA_ROUND6_EXCEPTION_SECRET" not in output
    record = json.loads(output.splitlines()[-1])
    assert record["event"] == "operation_failed"
    assert record["exception"]
    if not sensitive:
        assert "Traceback" in record["exception"]
        assert "RuntimeError" in record["exception"]
        assert message in record["exception"]
