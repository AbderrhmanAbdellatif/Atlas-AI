"""Step 10 final remediation: quoted credentials (P6S10-01) and the value budget (P6S10R-01)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import app.reporting.formatter as formatter
from app.evaluation.report import report_hash
from app.reporting.formatter import (
    ABSENT,
    DEPTH_TRUNCATED,
    EMPTY,
    MAX_RENDERED_NODES,
    OUTPUT_TRUNCATED,
    TRUNCATED,
    format_report,
)
from tests.unit.test_report_formatter import load

HEAD = "QA_FINAL_HEAD_31"
MID = "QA_FINAL_MID_52"
TAIL = "QA_FINAL_TAIL_73"
FRAGMENTS = (HEAD, MID, TAIL)
UUID = "3f2a9c1e-1b2c-4d5e-8f90-123456789abc"
HASH = "b" * 64


def row_for(payload, **overrides):
    """No deepcopy: several payloads here are very wide."""
    fixture = load("walk_forward_summary")
    fixture["payload"] = payload
    fixture["report_hash"] = report_hash(payload)
    fixture.update(overrides)
    return SimpleNamespace(**fixture)


def assert_no_fragment(text):
    for fragment in FRAGMENTS:
        assert fragment not in text, fragment


# --- P6S10-01: the whole quoted value is masked ------------------------------------

QUOTED = {
    "spaces": json.dumps({"password": f"{HEAD} {MID} {TAIL}", "citation": "c-safe"}),
    "comma": json.dumps({"password": f"{HEAD},{MID},{TAIL}", "citation": "c-safe"}),
    "semicolon": json.dumps({"password": f"{HEAD};{MID};{TAIL}", "citation": "c-safe"}),
    "escaped_quote": json.dumps({"password": f'{HEAD}"{MID}"{TAIL}', "citation": "c-safe"}),
    "single_quoted": f"password='{HEAD} {MID} {TAIL}' citation=c-safe",
    "single_escaped": f"password='{HEAD}\\' {MID} {TAIL}' citation=c-safe",
    "double_quoted_eq": f'password="{HEAD}; {MID}, {TAIL}" citation=c-safe',
    "colon_quoted": f'api_key: "{HEAD} {MID} {TAIL}", citation: c-safe',
    "json_in_json": json.dumps(json.dumps({"token": f"{HEAD} {MID} {TAIL}"})),
    "repr_mixed": repr({"password": f"{HEAD} '{MID}' {TAIL}", "citation": "c-safe"}),
    "multiple": f'password="{HEAD} x" and secret="{MID} y" and token={TAIL} citation c-safe',
    "unterminated": f'password="{HEAD} {MID} {TAIL}',
    "url_at_in_password": f"postgresql://qa:{HEAD}@{MID}{TAIL}@db.example/atlas",
}


@pytest.mark.parametrize("case", sorted(QUOTED))
def test_every_fragment_of_a_quoted_credential_is_masked(case):
    stored = QUOTED[case]
    message = format_report(row_for({"filters": {"note": stored}}))
    assert_no_fragment(message.text)
    assert message.integrity_verified


def test_masking_keeps_the_adjacent_safe_citation_text():
    stored = json.dumps({"password": f"{HEAD} {MID}", "citation": "c-safe"}, separators=(",", ":"))
    message = format_report(row_for({"filters": {"note": stored}}))
    assert 'note: {"password":"***","citation":"c-safe"}' in message.text.splitlines()


@pytest.mark.parametrize("report_id", [
    f"password='{HEAD} {MID} {TAIL}'",
    f'password="{HEAD}, {MID}; {TAIL}"',
    json.dumps({"password": f"{HEAD} {MID} {TAIL}"}),
])
def test_quoted_credential_in_report_id_is_fully_masked(report_id):
    message = format_report(row_for({"k": "v"}, report_id=report_id))
    assert_no_fragment(message.text)
    assert_no_fragment(message.report_id)


@pytest.mark.parametrize("safe", [
    '{"ratio":0.12345678901234567890123456789,"citation":"c-safe"}',
    'reviewer="Ana Lee"',  # quoted, but no sensitive name
    f"{UUID} {HASH} c-safe-0123",
    '{"a": "x y", "b": "c; d"}',
])
def test_non_secret_quoted_text_is_unchanged(safe):
    message = format_report(row_for({"filters": {"note": safe}}))
    assert f"note: {safe}" in message.text.splitlines()


# --- P6S10R-01: one budget, exact boundaries ---------------------------------------

MARKERS = {TRUNCATED, DEPTH_TRUNCATED, OUTPUT_TRUNCATED}


def rendered_units(text):
    """Count rendered payload values from the text alone.

    Every budgeted value is exactly one line inside a section: ``k: v``,
    ``k:``, ``- v`` or ``-``. Section headers, blank lines, markers, section
    roots rendered as absent/empty, the header block and the disclaimer are not.
    """
    lines = text.splitlines()
    start = lines.index("== Filters ==")
    end = lines.index("== Disclaimer ==")
    units = 0
    for line in lines[start:end]:
        bare = line.strip()
        if not bare or bare.startswith("== ") or bare in MARKERS:
            continue
        if line in (ABSENT, EMPTY):  # an absent or empty section root, at column 0
            continue
        units += 1
    return units


def mapping_of_scalars(total):
    return {"filters": {f"k{i:06d}": f"V{i:06d}" for i in range(total)}}


def lists_of_scalars(total):
    """Full 20-item lists cost 21 units each; the remainder is scalar entries."""
    groups, rest = divmod(total, 21)
    filters = {f"l{g:05d}": [f"V{g:05d}_{j:02d}" for j in range(20)] for g in range(groups)}
    filters.update({f"z{r:02d}": f"R{r:02d}" for r in range(rest)})
    return {"filters": filters}


def nested_mixture(total):
    """Each group costs 23: its entry, a scalar, an 18-item list and a nested map."""
    groups, rest = divmod(total, 23)
    filters = {
        f"g{g:05d}": {"a": f"A{g}", "b": [f"B{g}_{j}" for j in range(18)], "c": {"d": f"D{g}"}}
        for g in range(groups)
    }
    filters.update({f"z{r:02d}": f"R{r:02d}" for r in range(rest)})
    return {"filters": filters}


@pytest.mark.parametrize("total", [99_999, 100_000, 100_001, 100_005])
@pytest.mark.parametrize("shape", [mapping_of_scalars, lists_of_scalars, nested_mixture])
def test_exact_value_budget_boundaries(shape, total):
    assert MAX_RENDERED_NODES == 100_000
    payload = shape(total)
    first = format_report(row_for(payload))
    assert format_report(row_for(payload)) == first  # deterministic
    over = total > MAX_RENDERED_NODES
    assert rendered_units(first.text) == min(total, MAX_RENDERED_NODES)
    assert first.text.count(OUTPUT_TRUNCATED) == (1 if over else 0)
    assert first.truncated == over
    assert first.text.endswith("\n")


def test_value_one_hundred_thousand_and_one_is_never_rendered():
    message = format_report(row_for(mapping_of_scalars(100_005)))
    assert "V099999" in message.text  # the 100000th value (0-based 99999)
    for index in range(100_000, 100_005):
        assert f"V{index:06d}" not in message.text
    # Nothing is rendered after the marker, from any path.
    lines = message.text.splitlines()
    after = lines[lines.index(OUTPUT_TRUNCATED) + 1:lines.index("== Disclaimer ==")]
    assert all(not line or line.startswith("== ") for line in after)


def test_unknown_fields_spend_the_same_budget():
    payload = {f"u{i:06d}": i for i in range(100_003)}  # all under "Other"
    message = format_report(row_for(payload))
    assert message.truncated and message.text.count(OUTPUT_TRUNCATED) == 1
    assert "u100000" not in message.text


# --- combined security and fidelity matrix -------------------------------------------

def test_combined_report_masks_preserves_and_truncates_at_once():
    deep = "evidence-deep-leaf"
    for _ in range(14):
        deep = {"child": deep}
    safe_json = '{"ratio":0.12345678901234567890123456789,"citation":"c-safe"}'
    payload = {
        "filters": {
            "a_note": json.dumps({"password": f"{HEAD} {MID}, {TAIL}", "citation": "c-safe"}),
            "b_safe": safe_json,
            "c_list": [f"item-{i:03d}" for i in range(25)],
            "d_deep": deep,
        },
        "citations": {"experiment_ids": [UUID], "config_hashes": [HASH]},
    }
    message = format_report(row_for(payload, report_id=UUID))
    text = message.text
    assert_no_fragment(text)
    assert f"b_safe: {safe_json}" in text.splitlines()
    assert "evidence-deep-leaf" in text
    assert "item-019" in text and "item-020" not in text and TRUNCATED in text
    assert f"  - {UUID}" in text.splitlines() and f"  - {HASH}" in text.splitlines()
    assert f"report_id: {UUID}" in text.splitlines()
    assert message.truncated and OUTPUT_TRUNCATED not in text
    assert message.integrity_verified


def test_combined_report_over_budget_still_masks_the_early_credential():
    payload = mapping_of_scalars(100_005)
    payload["filters"]["a_note"] = f'password="{HEAD} {MID} {TAIL}"'
    message = format_report(row_for(payload))
    assert_no_fragment(message.text)
    assert message.truncated and message.text.count(OUTPUT_TRUNCATED) == 1
    assert formatter.display_text(payload["filters"]["a_note"]) == 'password="***"'
