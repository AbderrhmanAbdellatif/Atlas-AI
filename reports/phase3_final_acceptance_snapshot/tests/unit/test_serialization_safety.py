"""RF-01 and RF-02: the *final serialized line* must never carry a credential.

Two defects motivated this module, and both were failures of the same kind:
something downstream of the sanitizer could still introduce unchecked text.

* **RF-01** - an IPv6 authority (`@[::1]:5432`) was unparseable by the URL
  redactor, and the detector used the same grammar, so the gate shared the
  blind spot and let the text through. Tests here exercise the replacer and
  the detector separately, and assert the detector is the broader of the two.
* **RF-02** - nested ``bytes`` passed through redaction untouched, and the
  JSON renderer converted them with ``repr`` *after* the last sanitization
  stage, putting ``b'{"password": "..."}'`` in the emitted line.

So every assertion here is made on the rendered output, not on an
intermediate structure, and each one also checks the line is still valid
JSON - an empty or broken log is not a security result.
"""

from __future__ import annotations

import io
import json
import logging

import pytest

from app.config import Settings
from app.observability import configure_logging, get_logger
from app.redaction import (
    contains_credential_marker,
    redact_value,
    sanitize_text,
    to_safe_json_value,
)

SECRET = "QA_LAST_SYNTHETIC_CREDENTIAL"


@pytest.fixture
def stream() -> io.StringIO:
    """Configured inside the test body would be safer, but this fixture is
    only used by tests that log in the call phase, where it holds."""
    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    return sink


def last_line(sink: io.StringIO) -> dict:
    lines = [line for line in sink.getvalue().splitlines() if line.strip()]
    assert lines, "an empty log is not a security result"
    parsed = json.loads(lines[-1])
    assert isinstance(parsed, dict)
    return parsed


# --- RF-01: IPv6 authorities ---------------------------------------------

IPV6_DSNS = [
    f"postgresql+psycopg://atlas:prefix {SECRET}@[::1]:5432/atlas",
    f"postgresql+psycopg://atlas:{SECRET}@[2001:db8::1]:5432/atlas",
    f"postgresql://atlas:{SECRET}@[::ffff:127.0.0.1]/atlas",
    f"postgresql://atlas:pre#fix{SECRET}@[fe80::a:b:c:d]:5432/db",
    f"redis://:{SECRET}@[::1]:6379/0",
    f"database failed: postgresql+psycopg://atlas:prefix {SECRET}@[::1]:5432/atlas",
]


@pytest.mark.parametrize("dsn", IPV6_DSNS)
def test_ipv6_dsn_credentials_are_removed(dsn: str) -> None:
    assert SECRET not in sanitize_text(dsn)


@pytest.mark.parametrize("dsn", IPV6_DSNS)
def test_ipv6_dsn_is_caught_by_the_detector(dsn: str) -> None:
    """The gate must flag it independently of whether the replacer coped."""
    assert contains_credential_marker(dsn) is True


def test_the_detector_does_not_share_the_replacers_host_grammar() -> None:
    """A host shape the replacer cannot parse must still trip the gate.

    This is the property whose absence was RF-01: detection built from the
    replacement grammar inherits every one of its gaps.
    """
    exotic = f"weird://user:{SECRET}@!!not-a-host!!/path"
    assert contains_credential_marker(exotic) is True
    assert SECRET not in sanitize_text(exotic)


def test_redacted_ipv6_dsn_is_not_flagged() -> None:
    """The detector must not suppress an already-safe line."""
    safe = "connecting to postgresql://atlas:***@[::1]:5432/atlas"
    assert contains_credential_marker(safe) is False
    assert sanitize_text(safe) == safe


@pytest.mark.parametrize("dsn", IPV6_DSNS)
@pytest.mark.parametrize("channel", ["event", "field", "stdlib", "exception"])
def test_ipv6_dsn_never_reaches_the_sink(dsn: str, channel: str) -> None:
    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    logger = get_logger("qa.ipv6")

    if channel == "event":
        logger.warning(dsn)
    elif channel == "field":
        logger.warning("connection_failed", details={"dsn": dsn})
    elif channel == "stdlib":
        logging.getLogger("qa.thirdparty").warning("connection failed %s", dsn)
    else:
        try:
            raise RuntimeError(dsn)
        except RuntimeError:
            logger.exception("connection_failed")

    assert SECRET not in sink.getvalue()
    last_line(sink)


# --- RF-02: bytes and other non-JSON types -------------------------------


def test_nested_bytes_are_normalized_before_rendering() -> None:
    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    payload = json.dumps({"password": SECRET}).encode("utf-8")
    get_logger("qa.bytes").warning("upstream_failed", details={"response_body": payload})

    output = sink.getvalue()
    assert SECRET not in output, output
    assert "b'" not in output, "the renderer must not fall back on repr()"
    last_line(sink)


@pytest.mark.parametrize(
    "payload",
    [
        json.dumps({"password": SECRET}).encode("utf-8"),
        bytearray(json.dumps({"api_key": SECRET}), "utf-8"),
        memoryview(json.dumps({"token": SECRET}).encode("utf-8")),
        f"password={SECRET}".encode(),
        b"\xff\xfe" + SECRET.encode("utf-16-le"),  # deliberately not valid UTF-8
    ],
)
def test_every_binary_type_is_safe(payload: object) -> None:
    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    get_logger("qa.bytes").warning("upstream_failed", body=payload)

    assert SECRET not in sink.getvalue()
    last_line(sink)


def test_undecodable_bytes_are_described_not_decoded() -> None:
    assert to_safe_json_value(b"\x80\x81\x82") == "<bytes len=3>"


def test_oversized_bytes_are_summarised() -> None:
    blob = (SECRET + "x").encode() * 1000
    result = to_safe_json_value(blob)
    assert result.startswith("<bytes len=")
    assert SECRET not in result


def test_bytes_nested_several_levels_deep_are_normalized() -> None:
    value = {"a": [{"b": (json.dumps({"password": SECRET}).encode(),)}]}
    assert SECRET not in str(redact_value(value))


def test_arbitrary_objects_are_reduced_to_a_type_name() -> None:
    """An object's repr may contain anything, including a live DSN."""

    class Connection:
        def __repr__(self) -> str:
            return f"<Connection dsn=postgresql://u:{SECRET}@host/db>"

    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    get_logger("qa.obj").warning("handle_failed", handle=Connection())

    output = sink.getvalue()
    assert SECRET not in output
    assert "<Connection>" in output


def test_settings_object_is_never_serialized_verbatim() -> None:
    settings = Settings(
        _env_file=None, database_url=f"postgresql://atlas:{SECRET}@host:5432/atlas"
    )
    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    get_logger("qa.obj").warning("started", config=settings)

    assert SECRET not in sink.getvalue()


def test_an_object_whose_repr_raises_does_not_break_logging() -> None:
    """Diagnostics must survive a hostile object."""

    class Hostile:
        def __repr__(self) -> str:
            raise RuntimeError("repr must not be called")

        def __str__(self) -> str:
            raise RuntimeError("str must not be called")

    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    get_logger("qa.obj").warning("hostile_value", value=Hostile())

    assert last_line(sink)["value"] == "<Hostile>"


# --- mixed payloads, asserted on the final serialized line ---------------


def test_mixed_type_payload_is_safe_and_renders_as_json() -> None:
    payload = {
        "string": f"password={SECRET}",
        "bytes": json.dumps({"password": SECRET}).encode(),
        "number": 42,
        "boolean": True,
        "none": None,
        "list": [SECRET.encode(), {"token": SECRET}, "BTC/USDT"],
        "tuple": (1, b"x"),
        "set": {"a", "b"},
        "nested": {"deep": {"deeper": {"authorization": f"Bearer {SECRET}"}}},
    }
    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    get_logger("qa.mixed").warning("mixed_payload", details=payload)

    output = sink.getvalue()
    assert SECRET not in output, output
    assert "b'" not in output

    line = last_line(sink)
    assert line["event"] == "mixed_payload"
    assert line["details"]["number"] == 42
    assert line["details"]["boolean"] is True
    assert line["details"]["none"] is None
    assert "BTC/USDT" in str(line["details"]["list"]), "harmless context must survive"


SHAPES = {
    "structured": {
        "items": [{"password": SECRET}, {"authorization": f"Bearer {SECRET}"}],
        "symbol": "BTC/USDT",
    },
    "python-repr": repr({"items": [{"password": f"quoted ' {SECRET}"}], "symbol": "BTC/USDT"}),
    "json-escaped": json.dumps({"items": [{"api_key": '\\"' + SECRET}], "symbol": "BTC/USDT"}),
    "embedded-ipv6-url": (
        f"database failed: postgresql+psycopg://atlas:prefix {SECRET}@[::1]:5432/atlas"
    ),
    "bearer": f"Authorization: Bearer {SECRET}",
}


def test_every_emitted_line_is_valid_json_for_every_shape() -> None:
    """The serialized output is what matters, not the intermediate dict."""
    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    logger = get_logger("qa.shapes")
    for name, shape in SHAPES.items():
        logger.warning("shape_check", name=name, value=shape, raw=str(shape).encode())

    output = sink.getvalue()
    assert SECRET not in output, output
    lines = [line for line in output.splitlines() if line.strip()]
    assert len(lines) == len(SHAPES)
    for line in lines:
        assert isinstance(json.loads(line), dict)


def test_to_safe_json_value_is_depth_bounded() -> None:
    payload: object = {"password": SECRET}
    for _ in range(50):
        payload = {"nested": payload}
    assert SECRET not in str(to_safe_json_value(payload))


def test_normalization_keeps_json_scalars_intact() -> None:
    """Normalisation must not damage ordinary diagnostic values."""
    assert to_safe_json_value({"count": 3, "ratio": 1.5, "ok": True, "none": None}) == {
        "count": 3,
        "ratio": 1.5,
        "ok": True,
        "none": None,
    }


# --- the documented allow-list -------------------------------------------


def test_every_field_the_application_logs_is_on_the_allow_list() -> None:
    """The allow-list is only meaningful if the code actually respects it.

    Parses app/ for keyword arguments passed to logger calls and checks each
    against the documented set, so adding an unlisted field fails here
    rather than in a review.
    """
    import ast
    from pathlib import Path

    from app.errors import is_safe_diagnostic_field

    project_root = Path(__file__).resolve().parents[2]
    offenders: list[str] = []

    for path in (project_root / "app").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if not isinstance(node.func.value, ast.Name) or node.func.value.id != "logger":
                continue
            if node.func.attr not in {"debug", "info", "warning", "error", "exception"}:
                continue
            for keyword in node.keywords:
                if keyword.arg is None:
                    continue  # **error_context(...) / **safe_url_summary(...)
                if not is_safe_diagnostic_field(keyword.arg):
                    offenders.append(f"{path.name}:{node.lineno} {keyword.arg}")

    assert not offenders, f"log fields outside the allow-list: {offenders}"


def test_the_application_never_logs_a_raw_exception_message() -> None:
    """str(exc) in a log call is the defect that started this series."""
    from pathlib import Path

    project_root = Path(__file__).resolve().parents[2]
    offenders: list[str] = []
    for path in (project_root / "app").rglob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            code = line.split("#", 1)[0]
            if "logger." in code and ("str(exc" in code or "{exc}" in code):
                offenders.append(f"{path.name}:{number}")
    assert not offenders, f"raw exception messages reach the log at: {offenders}"


# --- AC-01: the binary policy must run before anything decodes -----------
#
# The defect was one of *ordering*, not of the policy itself:
# `UnicodeDecoder` sat in the shared processors, which run before the type
# policy, so top-level bytes arrived at the policy already decoded to str -
# and a str carrying a bare credential is exactly what no sanitizer can
# recognise. So these tests assert the ordering invariant as well as the
# observable behaviour.


AC01_CHANNELS = ["event", "field", "stdlib-extra"]


@pytest.mark.parametrize("channel", AC01_CHANNELS)
def test_top_level_bytes_are_never_decoded(channel: str) -> None:
    """A bare credential in bytes, through each channel that reaches a
    processor chain."""
    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    payload = SECRET.encode()

    if channel == "event":
        get_logger("qa.ac01").warning(payload)
    elif channel == "field":
        get_logger("qa.ac01").warning("diagnostic", details=payload)
    else:
        logging.getLogger("qa.ac01.stdlib").warning("diagnostic", extra={"details": payload})

    output = sink.getvalue()
    assert output.strip(), "an unemitted record is not a pass"
    assert SECRET not in output, output
    assert f"<bytes len={len(payload)}>" in output
    json.loads(output.splitlines()[-1])


def test_unicode_decoder_is_not_installed() -> None:
    """Pins the fix: that processor exists to decode bytes to str, which is
    precisely what the binary policy forbids."""
    import structlog

    from app.observability import configure_logging as configure

    configure(Settings(_env_file=None, log_format="json"), force=True, stream=io.StringIO())
    names = [
        getattr(processor, "__name__", type(processor).__name__)
        for processor in structlog.get_config()["processors"]
    ]
    assert "UnicodeDecoder" not in names, names


# Processors that may legitimately run before the binary policy because
# they neither read nor transform a value: a level filter only inspects the
# log level and either drops the event or passes it through unchanged.
VALUE_NEUTRAL_PROCESSORS = {"filter_by_level"}


def test_the_binary_policy_precedes_every_value_touching_processor() -> None:
    """The ordering invariant itself, which is what AC-01 actually broke.

    Anything that can stringify, decode or render a value must come *after*
    the policy; otherwise the policy sees text where bytes were and cannot
    apply. Asserting "the policy is first" would be wrong - a level filter
    ahead of it is harmless - so the invariant is expressed as a relative
    position against everything that is not value-neutral.
    """
    import structlog

    from app.observability import configure_logging as configure

    configure(Settings(_env_file=None, log_format="json"), force=True, stream=io.StringIO())
    names = [
        getattr(processor, "__name__", type(processor).__name__)
        for processor in structlog.get_config()["processors"]
    ]
    assert "enforce_binary_policy" in names, names
    position = names.index("enforce_binary_policy")

    preceding = set(names[:position])
    assert preceding <= VALUE_NEUTRAL_PROCESSORS, (
        f"these run before the binary policy and may transform a value: "
        f"{sorted(preceding - VALUE_NEUTRAL_PROCESSORS)}"
    )


def test_binary_policy_leaves_exc_info_intact() -> None:
    """The policy runs before format_exc_info, so it must not disturb the
    live exception triple that stage consumes."""
    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        get_logger("qa.ac01").exception("operation_failed", blob=SECRET.encode())

    line = last_line(sink)
    assert SECRET not in sink.getvalue()
    assert "RuntimeError: boom" in str(line["exception"]), "the traceback must survive"
    assert line["blob"] == f"<bytes len={len(SECRET)}>"


def test_normalize_binary_preserves_container_types() -> None:
    """It runs first, on a live event dict, so it must not rewrite shapes."""
    from app.redaction import normalize_binary

    assert normalize_binary((1, b"x", 3)) == (1, "<bytes len=1>", 3)
    assert normalize_binary([b"x"]) == ["<bytes len=1>"]
    assert normalize_binary({"k": {"n": b"xy"}}) == {"k": {"n": "<bytes len=2>"}}
    assert isinstance(normalize_binary(frozenset({b"x"})), frozenset)


def test_normalize_binary_leaves_unknown_objects_alone() -> None:
    """Unlike to_safe_json_value, it must not collapse objects: a later
    stage still needs them."""
    from app.redaction import normalize_binary

    sentinel = object()
    assert normalize_binary(sentinel) is sentinel


@pytest.mark.parametrize(
    "payload",
    [
        SECRET.encode(),
        bytearray(SECRET.encode()),
        memoryview(SECRET.encode()),
        SECRET.encode("utf-16-le"),
        json.dumps({"password": SECRET}).encode(),
    ],
)
def test_no_binary_encoding_survives_any_channel(payload: object) -> None:
    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    get_logger("qa.ac01").warning("diagnostic", details={"nested": [payload]})
    assert SECRET not in sink.getvalue()
    json.loads(sink.getvalue().splitlines()[-1])


def test_mixed_payload_keeps_context_while_describing_binaries() -> None:
    """The AC-01 contract's own mixed case: binaries described, harmless
    context retained."""
    sink = io.StringIO()
    configure_logging(Settings(_env_file=None, log_format="json"), force=True, stream=sink)
    get_logger("qa.ac01").warning(
        "diagnostic",
        details={
            "symbol": "BTC/USDT",
            "count": 42,
            "ok": True,
            "empty": None,
            "items": [bytearray(SECRET.encode()), memoryview(SECRET.encode())],
        },
    )
    output = sink.getvalue()
    assert SECRET not in output
    line = last_line(sink)
    assert line["details"]["symbol"] == "BTC/USDT"
    assert line["details"]["count"] == 42
    assert all(item.startswith("<bytes len=") for item in line["details"]["items"])
