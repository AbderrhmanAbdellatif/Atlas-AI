"""Check documented binary/object policy, not hypothetical bare-text secrecy."""
import io
import json
import logging

import pytest

from app.config import Settings
from app.observability import configure_logging, get_logger

SECRET = "QA_ACCEPTANCE_FAKE_CREDENTIAL"


class Opaque:
    def __repr__(self):
        return "postgresql://u:" + SECRET + "@host/db"


class BrokenRepr:
    def __repr__(self):
        raise RuntimeError("Object repr must not be invoked")


@pytest.mark.parametrize("kind", ["opaque", "broken", "binary", "mixed"])
@pytest.mark.parametrize("channel", ["event", "field", "stdlib-extra"])
def test_supported_serialization_contract(kind, channel):
    values = {
        "opaque": Opaque(),
        "broken": BrokenRepr(),
        "binary": SECRET.encode(),
        "mixed": {"symbol": "BTC/USDT", "count": 42, "ok": True, "empty": None,
                  "items": [bytearray(SECRET.encode()), memoryview(SECRET.encode()), Opaque()]},
    }
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    value = values[kind]
    if channel == "event":
        get_logger("qa.acceptance").warning(value)
    elif channel == "field":
        get_logger("qa.acceptance").warning("diagnostic", details=value)
    else:
        logging.getLogger("qa.acceptance.stdlib").warning("diagnostic", extra={"details": value})
    output = stream.getvalue()
    assert output.strip(), "No emitted record is not a pass"
    assert SECRET not in output, output
    json.loads(output.splitlines()[-1])
    if kind == "mixed":
        assert "BTC/USDT" in output
        assert "42" in output
