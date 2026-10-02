"""Dropped detail names are content, not inherently safe diagnostics."""

import io
import json

import pytest

from app.config import Settings
from app.observability import configure_logging
from app.scheduler.runner import safe_detail

MARKER = "QA_PRIVATE_BODY_SYNTHETIC_7C"


@pytest.mark.parametrize("name", [
    '{"report_payload":{"content":"' + MARKER + '"}}',
    '{"response_body":"' + MARKER + '"}',
    '{"config":{"content":"' + MARKER + '"}}',
    "report body: " + MARKER,
    "report\n" + MARKER,
    "\u062a\u0642\u0631\u064a\u0631" + MARKER,
    "\x00\x1b\t" + MARKER,
    "a" * 65 + MARKER,
    "password=" + MARKER,
    "Bearer " + MARKER,
    "postgresql://user:" + MARKER + "@127.0.0.1/db",
    "ending_newline\n",
    123,
])
def test_unsafe_names_and_values_never_enter_final_json_logs(name):
    stream = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=stream)
    try:
        assert safe_detail({name: MARKER, "safe_unknown": MARKER, "rows": 1}) == {"rows": 1}
        output = stream.getvalue()
        diagnostic = next(json.loads(line) for line in output.splitlines()
                          if json.loads(line).get("event") == "runner.detail_fields_dropped")
        assert diagnostic["dropped_fields"] == ["safe_unknown"]
        assert diagnostic["unsafe_dropped_field_count"] == 1
        assert MARKER not in output
        assert str(name) not in diagnostic["dropped_fields"]
    finally:
        configure_logging(Settings(_env_file=None), force=True)


def test_non_string_key_is_not_stringified_for_diagnostics():
    class UntrustedKey:
        def __str__(self):
            pytest.fail("untrusted key was stringified")

    assert safe_detail({UntrustedKey(): MARKER, "rows": 1}) == {"rows": 1}


@pytest.mark.parametrize("name", ["_", "A", "a" * 64, "normal_unknown_123"])
def test_safe_unknown_names_remain_compatible(name):
    from app.scheduler.runner import sanitize_durable_detail

    assert sanitize_durable_detail({name: MARKER}) == (None, [name])
