"""Step 10: the deterministic report formatter (docs/phase-6.md S15, S6, S19).

Golden inputs in ``tests/golden/formatter/*.json`` are real rows captured from
the Phase 5 pipeline (``tests/phase5_helpers.research_history`` -> build ->
persist -> ``verify_report``), frozen with ``ATLAS_CODE_VERSION=golden-fixture``.
Edge cases are derived from them in code, with hashes recomputed by Phase 5's
own ``report_hash`` so only the intended difference remains.

Set ``ATLAS_REGENERATE_GOLDEN=1`` to rewrite the ``.txt`` files deliberately;
a normal run only ever reads them.
"""
from __future__ import annotations

import ast
import copy
import inspect
import json
import os
import re
import socket
import subprocess
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import app.reporting.formatter as formatter
from app.evaluation.report import report_hash, verify_report
from app.reporting.formatter import (
    MAX_LIST_ITEMS,
    MessagePayload,
    format_report,
    payload_matches_hash,
)

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "formatter"
REAL = ("walk_forward_summary", "selection_ranking", "suitability", "provenance")
SECRET = "SYNTHETIC-STEP10-SECRET"


def load(name: str) -> dict:
    fixture = json.loads((GOLDEN / f"{name}.json").read_text(encoding="utf-8"))
    fixture["as_of"] = datetime.fromisoformat(fixture["as_of"])
    return fixture


def row(fixture: dict) -> SimpleNamespace:
    return SimpleNamespace(**copy.deepcopy(fixture))


def rehashed(fixture: dict) -> dict:
    fixture = copy.deepcopy(fixture)
    fixture["report_hash"] = report_hash(fixture["payload"])
    return fixture


def edge_cases() -> dict[str, dict]:
    base = load("walk_forward_summary")
    stats = base["payload"]["aggregates"][0]["statistics"]

    absent = copy.deepcopy(base)
    for key in absent["payload"]["aggregates"][0]["statistics"]:
        absent["payload"]["aggregates"][0]["statistics"][key] = None
    absent["payload"]["suitability"] = []
    absent["payload"]["ranking"] = None

    truncated = copy.deepcopy(base)
    ids = [f"00000000-0000-4000-8000-{n:012d}" for n in range(MAX_LIST_ITEMS + 5)]
    truncated["payload"]["citations"]["experiment_ids"] = ids

    tampered = copy.deepcopy(base)  # not rehashed: the stored hash no longer matches
    tampered["payload"]["aggregates"][0]["statistics"]["compounded_total_return"] = "9.99"

    hostile = copy.deepcopy(base)
    hostile["payload"]["filters"] = {
        "api_secret": SECRET, "note": f"postgresql://atlas:{SECRET}@db/atlas",
        "label": "line one\nline two", "unicode": "été → 漢",
    }
    hostile["payload"]["as_of"] = "2020-01-01T00:00:00+00:00"  # disagrees with the row
    hostile["payload"]["extra_section"] = {"kept": True}

    assert stats  # the real fixture has statistics to blank out
    return {"edge_absent": rehashed(absent), "edge_truncated": rehashed(truncated),
            "edge_tampered": tampered, "edge_hostile": rehashed(hostile)}


def all_cases() -> dict[str, dict]:
    return {**{name: load(name) for name in REAL}, **edge_cases()}


# --- golden files and determinism ----------------------------------------------

@pytest.mark.parametrize("name", sorted(all_cases()))
def test_golden_output_is_byte_identical(name):
    text = format_report(row(all_cases()[name])).text
    path = GOLDEN / f"{name}.txt"
    if os.environ.get("ATLAS_REGENERATE_GOLDEN") == "1":
        path.write_bytes(text.encode("utf-8"))
    assert path.read_bytes() == text.encode("utf-8")


def test_repeated_formatting_is_identical_and_does_not_mutate_the_row():
    for fixture in all_cases().values():
        before = copy.deepcopy(fixture)
        source = row(fixture)
        first = format_report(source)
        assert format_report(source) == first == format_report(row(fixture))
        assert vars(source) == before


def test_output_is_identical_under_other_locale_timezone_and_hash_seed():
    script = (
        "import json,sys\n"
        "from datetime import datetime\n"
        "from types import SimpleNamespace\n"
        "from app.reporting.formatter import format_report\n"
        f"f=json.loads(open({str(GOLDEN / 'walk_forward_summary.json')!r},"
        "encoding='utf-8').read())\n"
        "f['as_of']=datetime.fromisoformat(f['as_of'])\n"
        "sys.stdout.buffer.write(format_report(SimpleNamespace(**f)).text.encode('utf-8'))\n"
    )
    env = dict(os.environ, PYTHONHASHSEED="12345", TZ="Asia/Tokyo", LC_ALL="tr_TR.UTF-8",
               LANG="tr_TR.UTF-8")
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, env=env,
                         check=True, cwd=Path(__file__).resolve().parents[2]).stdout
    assert out == (GOLDEN / "walk_forward_summary.txt").read_bytes()


# --- S15: identity, absence, truncation ------------------------------------------

@pytest.mark.parametrize("name", REAL)
def test_every_message_carries_report_id_hash_and_canonical_as_of(name):
    fixture = load(name)
    shifted = dict(fixture, as_of=fixture["as_of"].astimezone(timezone(timedelta(hours=3))))
    message = format_report(row(shifted))
    assert isinstance(message, MessagePayload)
    assert message.report_id == fixture["report_id"]
    assert message.report_hash == fixture["report_hash"]
    assert message.as_of == fixture["as_of"].astimezone(UTC).isoformat()
    assert message.as_of.endswith("+00:00")
    for line in (f"report_id: {fixture['report_id']}", f"report_hash: {fixture['report_hash']}",
                 f"as_of: {message.as_of}"):
        assert line in message.text.splitlines()
    assert message.integrity_verified and not message.truncated


def test_absence_is_explicit_never_zero_or_a_dash():
    text = format_report(row(edge_cases()["edge_absent"])).text
    lines = text.splitlines()
    assert "  compounded_total_return: not available" in "\n".join(lines)
    assert "== Suitability ==\nnone" in text and "== Ranking ==\nnot available" in text
    assert "—" not in text and ": -\n" not in text


def test_truncation_says_so_and_keeps_stored_order():
    fixture = edge_cases()["edge_truncated"]
    message = format_report(row(fixture))
    ids = fixture["payload"]["citations"]["experiment_ids"]
    lines = message.text.splitlines()
    start = lines.index("experiment_ids:")
    shown = [line.strip()[2:] for line in lines[start + 1:start + 1 + MAX_LIST_ITEMS]]
    assert shown == ids[:MAX_LIST_ITEMS]
    assert lines[start + 1 + MAX_LIST_ITEMS].strip() == formatter.TRUNCATED
    assert message.truncated is True
    assert all(ident not in message.text for ident in ids[MAX_LIST_ITEMS:])


# --- S6: no recomputation ----------------------------------------------------------

def test_numbers_render_exactly_as_stored_never_normalised():
    fixture = load("walk_forward_summary")
    stats = fixture["payload"]["aggregates"][0]["statistics"]
    stats.update(compounded_total_return="0E-12", mean_excess_return="1.50",
                 compounded_excess_return="-0.000100")
    text = format_report(row(rehashed(fixture))).text
    for spelled in ("compounded_total_return: 0E-12", "mean_excess_return: 1.50",
                    "compounded_excess_return: -0.000100"):
        assert spelled in text


def test_ranking_order_is_the_stored_order_even_when_unsorted():
    fixture = load("selection_ranking")
    entry = fixture["payload"]["ranking"]["ranked"][0]
    ranked = []
    for rank, value in ((3, "0.5"), (1, "0.9"), (2, "0.7")):
        clone = copy.deepcopy(entry)
        clone.update(rank=rank, criterion_value=value, specification_id=f"spec-{rank}")
        ranked.append(clone)
    fixture["payload"]["ranking"]["ranked"] = ranked
    text = format_report(row(rehashed(fixture))).text
    order = [line.split(": ")[1] for line in text.splitlines()
             if line.strip().startswith("specification_id: spec-")]
    assert order == ["spec-3", "spec-1", "spec-2"]


@pytest.mark.parametrize("name", sorted(all_cases()))
def test_property_no_number_in_the_output_is_absent_from_the_row(name):
    """S19: every numeric token comes from a value the row stores."""
    fixture = all_cases()[name]
    stored: list[str] = [fixture["report_id"], fixture["report_hash"],
                         fixture["as_of"].astimezone(UTC).isoformat()]

    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                stored.append(str(key))
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif value is not None and not isinstance(value, bool):
            stored.append(str(value))
    walk(fixture["payload"])
    text = format_report(row(fixture)).text
    for token in re.findall(r"\d+", text):
        assert any(token in value for value in stored), (name, token)


def test_formatter_imports_no_evaluation_session_scheduler_or_network():
    tree = ast.parse(inspect.getsource(formatter))
    modules = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    modules |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert modules <= {"__future__", "hashlib", "json", "re", "dataclasses", "datetime",
                       "typing", "app.redaction"}, modules
    signature = inspect.signature(format_report)
    assert list(signature.parameters) == ["row"]


def test_formatter_reaches_no_forbidden_module_transitively():
    from tests.import_graph import build_import_graph, find_path

    graph = build_import_graph(Path(__file__).resolve().parents[2], scope="all")
    forbidden = {m for m in graph if m.startswith((
        "app.evaluation", "app.scheduler", "app.research", "app.collectors",
        "app.database.session", "app.api"))}
    assert find_path(graph, "app.reporting.formatter", forbidden) is None


# --- integrity, totality, safety -------------------------------------------------------

@pytest.mark.parametrize("name", REAL)
def test_integrity_agrees_with_phase_5_verify_report(name):
    fixture = load(name)
    assert payload_matches_hash(fixture["payload"], fixture["report_hash"])
    assert verify_report(SimpleNamespace(payload=fixture["payload"],
                                         report_hash=fixture["report_hash"]))
    tampered = edge_cases()["edge_tampered"]
    assert not payload_matches_hash(tampered["payload"], tampered["report_hash"])
    assert not verify_report(SimpleNamespace(**tampered))


def test_a_tampered_row_is_rendered_but_flagged_not_verified():
    message = format_report(row(edge_cases()["edge_tampered"]))
    assert message.integrity_verified is False
    assert f"integrity: {formatter.UNVERIFIED}" in message.text


def test_secrets_are_masked_and_hostile_text_cannot_break_lines():
    message = format_report(row(edge_cases()["edge_hostile"]))
    text = message.text
    assert SECRET not in text
    assert "api_secret: ***" in text
    assert 'label: "line one\\nline two"' in text
    assert "unicode: été → 漢" in text
    # A payload header that disagrees with the row is shown, not hidden.
    assert "payload_as_of: 2020-01-01T00:00:00+00:00" in text
    assert "== Other ==\nextra_section:\n  kept: true" in text


@pytest.mark.parametrize("payload", [
    None, [], "text", 7, {}, {"citations": None}, {"aggregates": "not a list"},
    {"filters": {1: "non-string key", "b": b"bytes"}}, {"x": 1.5}, {"x": float("nan")},
    {"deep": json.loads("[" * 40 + "]" * 40)}, {"citations": {"experiment_ids": [[], {}]}},
])
def test_total_any_payload_renders_without_raising(payload):
    fixture = dict(report_id=None, report_hash=None, report_kind=None, as_of=None,
                   simulated=None, payload=payload)
    first = format_report(SimpleNamespace(**fixture))
    assert first == format_report(SimpleNamespace(**fixture))
    assert first.integrity_verified is False
    assert first.text.endswith("\n") and "report_id: not available" in first.text


def test_total_for_an_object_without_attributes():
    message = format_report(object())
    assert message.report_id == "not available" and not message.integrity_verified


def test_no_network_is_touched(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("the formatter opened a socket")
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    for fixture in all_cases().values():
        format_report(row(fixture))


# --- remediation: P6S10-01 .. P6S10-04 and DOC-01 --------------------------------------

UUID = "3f2a9c1e-1b2c-4d5e-8f90-123456789abc"
HASH = "a" * 64


def fx(payload, **overrides):
    """A walk-forward fixture with a replaced payload and a matching hash."""
    fixture = load("walk_forward_summary")
    fixture["payload"] = payload
    fixture["report_hash"] = report_hash(payload)
    fixture.update(overrides)
    return row(fixture)


@pytest.mark.parametrize("key", [
    f"password={SECRET}",
    f"https://qa:{SECRET}@example.invalid/x",
    f"postgresql://atlas:{SECRET}@db:5432/atlas",
    f"note Authorization: Bearer {SECRET}",
])
def test_p6s10_01_secret_in_a_mapping_key_is_masked(key):
    message = format_report(fx({"filters": {key: "ordinary-value", "citation": "c-safe"}}))
    assert SECRET not in message.text
    assert "citation: c-safe" in message.text and message.integrity_verified


@pytest.mark.parametrize("field", ["report_id", "report_kind", "report_hash"])
def test_p6s10_01_secret_in_an_identity_field_is_masked(field):
    message = format_report(fx({"k": "v"}, **{field: f"password={SECRET}"}))
    assert SECRET not in message.text
    assert f"{field}: password=***" in message.text.splitlines()


@pytest.mark.parametrize("breaker", ["\n", "\r", "\r\n", "\x0b", "\x0c", "\x1c", "\x1d",
                                     "\x1e", "\x85", " ", " ", "\x00", "\x7f"])
def test_p6s10_01_no_stored_key_or_id_can_start_a_new_line(breaker):
    injected = f"ok{breaker}INJECTED_HEADER: true"
    message = format_report(fx({"filters": {injected: injected}}, report_id=injected))
    assert all(not line.startswith("INJECTED_HEADER") for line in message.text.splitlines())
    assert len(message.text.split("\n")) == len(message.text.splitlines()) + 1


def test_p6s10_01_safe_identifiers_hashes_and_citations_are_untouched():
    payload = {"citations": {"experiment_ids": [UUID], "config_hashes": [HASH]},
               "filters": {"symbol": "BTC/USDT", "tokens_counted": "12", UUID: HASH}}
    message = format_report(fx(payload, report_id=UUID))
    for expected in (f"report_id: {UUID}", f"  - {UUID}", f"  - {HASH}", "symbol: BTC/USDT",
                     f"{UUID}: {HASH}"):
        assert expected in message.text.splitlines(), expected


@pytest.mark.parametrize("stored", [
    '{"ratio":0.12345678901234567890123456789,"citation":"c-safe"}',
    "0E-12", "-0.0", "1E-999", "12.50%", '{"a": [1, 2.50, "x"]}', "key=value; other=thing",
    "https://example.invalid/public/path?q=1",
])
def test_p6s10_02_nonsecret_text_is_kept_byte_for_byte(stored):
    message = format_report(fx({"filters": {"note": stored}}))
    assert f"note: {stored}" in message.text.splitlines()


@pytest.mark.parametrize("levels", [14, 20, 31])
def test_p6s10_02_deep_nonsecret_data_is_rendered_not_masked(levels):
    nested = "evidence-reference-deep"
    for _ in range(levels):
        nested = {"child": nested}
    message = format_report(fx({"filters": {"trace": nested}}))
    assert "evidence-reference-deep" in message.text and "***" not in message.text


@pytest.mark.parametrize("value", [
    f"password={SECRET}", f"RuntimeError: password={SECRET}", f"Authorization: Bearer {SECRET}",
    f"Basic {SECRET}", json.dumps({"api_key": SECRET}), repr({"password": SECRET}),
    f"postgresql://qa:{SECRET}@[::1]/qa", f"db_password : {SECRET}",
])
def test_p6s10_02_secrets_inside_values_are_still_masked(value):
    message = format_report(fx({"filters": {"note": value}}))
    assert SECRET not in message.text


@pytest.mark.parametrize("levels", [0, 1, 9, 25])
def test_p6s10_03_twenty_item_rule_holds_at_every_depth(levels):
    nested = [f"entry-{i:03d}" for i in range(25)]
    for _ in range(levels):
        nested = {"child": nested}
    message = format_report(fx({"filters": {"trace": nested}}))
    assert message.truncated and formatter.TRUNCATED in message.text
    assert "entry-019" in message.text and "entry-020" not in message.text


def test_p6s10_03_nesting_past_the_limit_is_stated_not_dropped_silently():
    nested = "deep-leaf"
    for _ in range(formatter.MAX_DEPTH + 5):
        nested = [nested]
    message = format_report(fx({"filters": {"trace": nested}}))
    assert message.truncated and formatter.DEPTH_TRUNCATED in message.text


@pytest.mark.parametrize("levels", [600, 5_000, 100_000])
def test_p6s10_04_deep_rows_never_crash_and_are_unverified(levels):
    nested = "ordinary-leaf"
    for _ in range(levels):
        nested = [nested]
    fixture = load("walk_forward_summary")
    fixture["payload"] = {"unknown": nested}
    fixture["report_hash"] = "0" * 64
    # No deepcopy here: copy.deepcopy itself recurses, the formatter must not.
    message = format_report(SimpleNamespace(**fixture))
    assert not message.integrity_verified and message.truncated
    assert message == format_report(SimpleNamespace(**fixture))


def test_p6s10_04_a_deep_but_valid_payload_still_verifies_below_the_limit():
    nested = "leaf"
    for _ in range(100):
        nested = {"child": nested}
    message = format_report(fx({"deep": nested}))
    assert message.integrity_verified and message.truncated  # rendered to MAX_DEPTH


def test_p6s10_04_shared_structure_is_bounded_by_the_render_budget():
    layer = ["x"] * MAX_LIST_ITEMS
    for _ in range(12):  # 20**12 paths if expanded: must stop at the budget
        layer = [layer] * MAX_LIST_ITEMS
    fixture = load("walk_forward_summary")
    fixture["payload"] = {"shared": layer}
    message = format_report(SimpleNamespace(**fixture))
    assert message.truncated and formatter.OUTPUT_TRUNCATED in message.text
    assert not message.integrity_verified


@pytest.mark.parametrize("value", [
    datetime(2026, 9, 27, 12, 0), datetime(2026, 9, 27, 12, 0, tzinfo=UTC),
    datetime(2026, 9, 27, 15, 0, 0, 123456, tzinfo=timezone(timedelta(hours=3))),
])
def test_doc_01_local_as_of_spelling_agrees_with_the_shared_identity_rule(value):
    from app.database.identity import canonical_utc

    fixture = load("walk_forward_summary")
    fixture["as_of"] = value
    assert format_report(row(fixture)).as_of == canonical_utc(value)


def test_doc_01_importing_and_running_the_formatter_loads_no_database_module():
    script = (
        "import sys, json\n"
        "from datetime import datetime\n"
        "from types import SimpleNamespace\n"
        "from app.reporting.formatter import format_report\n"
        f"f=json.loads(open({str(GOLDEN / 'provenance.json')!r},encoding='utf-8').read())\n"
        "f['as_of']=datetime.fromisoformat(f['as_of'])\n"
        "format_report(SimpleNamespace(**f))\n"
        "print(sorted(m for m in sys.modules if m.startswith(('app.database','app.evaluation',"
        "'app.scheduler','app.research','app.api','app.config'))))\n"
    )
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                         check=True, cwd=Path(__file__).resolve().parents[2]).stdout
    assert out.strip() == "[]"
