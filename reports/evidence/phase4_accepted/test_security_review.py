"""Independent checks of final serialized outputs; synthetic secrets only."""

import io
import json
import logging
import os

import pytest

from app.config import Settings, reset_settings_cache
from app.database import session as db
from app.errors import ErrorCode, error_context
from app.observability import configure_logging, get_logger

SECRET = "QA_LAST_SYNTHETIC_CREDENTIAL"
CASES = {
    "structured": {"items": [{"password": SECRET}, {"authorization": "Bearer " + SECRET}], "symbol": "BTC/USDT"},
    "python-repr": repr({"items": [{"password": "quoted ' " + SECRET}], "symbol": "BTC/USDT"}),
    "json-escaped": json.dumps({"items": [{"api_key": '\\"' + SECRET}], "symbol": "BTC/USDT"}),
    "embedded-url": "database failed: postgresql+psycopg://atlas:prefix " + SECRET + "@[::1]:5432/atlas",
    "bearer": "Authorization: Bearer " + SECRET,
}


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for key in list(os.environ):
        if key.lower() in Settings.model_fields:
            monkeypatch.delenv(key)
    reset_settings_cache()
    db.dispose_engine()
    yield
    db.dispose_engine()
    reset_settings_cache()


@pytest.mark.parametrize("shape", list(CASES))
@pytest.mark.parametrize("channel", ["event", "field", "stdlib", "exception"])
def test_final_output_contains_no_credential(shape, channel):
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None), force=True, stream=stream)
    logger = get_logger("qa.independent.final")
    value = CASES[shape]
    if channel == "event":
        logger.warning(value)
    elif channel == "field":
        logger.warning("operation_failed", details={"payload": value})
    elif channel == "stdlib":
        logging.getLogger("qa.independent.stdlib").warning("operation_failed %s", value)
    else:
        try:
            raise RuntimeError(str(value))
        except RuntimeError:
            logger.exception("operation_failed")
    output = stream.getvalue()
    assert output.strip(), "Empty logs are not a successful security result"
    assert SECRET not in output, output
    assert isinstance(json.loads(output.splitlines()[-1]), dict)


def test_nested_serialized_bytes_are_safe_after_json_rendering():
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None), force=True, stream=stream)
    serialized = json.dumps({"password": SECRET}).encode("utf-8")
    get_logger("qa.independent.final").warning("upstream_failed", details={"response_body": serialized})
    output = stream.getvalue()
    assert output.strip()
    assert SECRET not in output, output


def test_database_error_boundary_never_reads_exception_message(monkeypatch):
    class SensitiveDriverError(Exception):
        def __str__(self):
            raise AssertionError("Driver exception text must not be read")

    def fail(settings=None):
        raise SensitiveDriverError()

    stream = io.StringIO()
    configure_logging(Settings(_env_file=None), force=True, stream=stream)
    monkeypatch.setattr(db, "get_engine", fail)
    ok, code = db.check_database_connection(Settings(_env_file=None))
    assert ok is False
    assert code == ErrorCode.DATABASE_UNAVAILABLE
    assert error_context(SensitiveDriverError(), ErrorCode.INTERNAL_ERROR)["error_code"] == "internal_error"
    assert "Driver exception text must not be read" not in stream.getvalue()
