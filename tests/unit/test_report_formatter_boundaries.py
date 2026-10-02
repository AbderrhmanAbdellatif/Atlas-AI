"""Final Step 10 credential spans and terminal global output boundaries."""
import json

import pytest

from app.reporting.formatter import OUTPUT_TRUNCATED, TRUNCATED, display_text, format_report
from tests.unit.test_report_formatter_final import (
    FRAGMENTS,
    HASH,
    UUID,
    assert_no_fragment,
    row_for,
)


def wrapped(text, layers):
    for _ in range(layers):
        text = json.dumps(text)
    return text


@pytest.mark.parametrize("layers", range(4))
@pytest.mark.parametrize("slashes", range(6))
def test_nested_escaped_quotes_and_trailing_backslash_runs(layers, slashes):
    # json.dumps supplies a real encoding, including even closing runs and odd
    # embedded-quote runs. Compare the entire public string, not only absence.
    secret = ("\\" * slashes + '"').join(FRAGMENTS) + "\\" * slashes
    source = {"password": secret, "citation": "c-safe", "uuid": UUID, "hash": HASH}
    expected = dict(source, password="***")
    stored = wrapped(json.dumps(source), layers)
    masked = display_text(stored)
    assert_no_fragment(masked)
    assert masked == wrapped(json.dumps(expected), layers)


@pytest.mark.parametrize("quote", ['"', "'"])
@pytest.mark.parametrize("slashes", range(6))
def test_odd_backslash_run_escapes_quote_even_run_closes(quote, slashes):
    head, middle, tail = FRAGMENTS
    if slashes % 2:
        source = (f"password={quote}{head}" + "\\" * slashes + quote
                  + f"{middle} {tail}{quote} citation=c-safe")
    else:
        source = (f"password={quote}{head} {middle} {tail}" + "\\" * slashes
                  + quote + " citation=c-safe")
    masked = display_text(source)
    assert_no_fragment(masked)
    assert masked == f"password={quote}***{quote} citation=c-safe"


@pytest.mark.parametrize("layers", range(4))
@pytest.mark.parametrize("slashes", [0, 1, 2, 3, 6])
def test_nested_unclosed_credential_masks_through_end(layers, slashes):
    # Remove only the actual closing delimiter, retaining any secret slash run.
    quoted = json.dumps(('"'.join(FRAGMENTS)) + "\\" * slashes)
    source = wrapped('citation=c-safe password=' + quoted[:-1], layers)
    masked = display_text(source)
    assert_no_fragment(masked)
    assert "c-safe" in masked
    assert "***" in masked


@pytest.mark.parametrize("suffix", [
    "", "/public", "/public?citation=c-safe@dataset", "?ref=c-safe@dataset", "#c-safe@dataset",
])
@pytest.mark.parametrize("layers", [0, 1, 2])
def test_url_authority_ends_before_public_fields_path_query_or_fragment(suffix, layers):
    password = "@".join(FRAGMENTS)
    source = json.dumps({"url": f"https://qa:{password}@example.invalid{suffix}",
                         "citation": "c-safe@dataset", "uuid": UUID}, separators=(",", ":"))
    expected = source.replace(password, "***")
    assert display_text(wrapped(source, layers)) == wrapped(expected, layers)


@pytest.mark.parametrize("separator", [" ", ",", ";", '\",\"next\":\"'])
@pytest.mark.parametrize("path", ["", "/p?ref=c-safe@dataset"])
def test_multiple_urls_have_independent_password_boundaries(separator, path):
    head, middle, tail = FRAGMENTS
    source = (f"https://u:{head}@{middle}@one.invalid{path}{separator}"
              f"postgresql://v:{tail}@[::1]:5432/db")
    expected = source.replace(f"{head}@{middle}", "***").replace(tail, "***")
    assert display_text(source) == expected


@pytest.mark.parametrize("url", ["https://qa:QA_END_HEAD_17@example.invalid",
                                  "https://qa:QA_END_HEAD_17@QA_END_MID_31@example.invalid"])
def test_url_at_end_of_text(url):
    assert display_text(url) == "https://qa:***@example.invalid"


def test_url_password_retains_semicolon_support():
    secret = ";".join(FRAGMENTS)
    assert display_text(f"https://qa:{secret}@example.invalid") == "https://qa:***@example.invalid"


def test_global_marker_terminates_every_remaining_output_path():
    filters = {f"a{i:06d}": i for i in range(99978)}
    filters["z_list"] = list(range(19)) + [{"a": "last", "b": "hidden"}, "hidden-by-list"]
    payload = {"filters": filters, "citations": ["hidden-citation"],
               "unknown": "hidden-other", "disclaimer": "hidden-footer"}
    result = format_report(row_for(payload))
    assert result.truncated and result.text.count(OUTPUT_TRUNCATED) == 1
    assert result.text.endswith(OUTPUT_TRUNCATED + "\n")
    assert TRUNCATED not in result.text
    assert "hidden" not in result.text and "== Disclaimer ==" not in result.text
    assert result == format_report(row_for(payload))


@pytest.mark.parametrize("extra", [False, True])
def test_list_marker_before_global_exhaustion_remains_visible(extra):
    filters = {f"a{i:06d}": i for i in range(99979)}
    filters["z_list"] = list(range(21))
    if extra:
        filters["zz_extra"] = "hidden"
    result = format_report(row_for({"filters": filters, "disclaimer": "safe-footer"}))
    assert result.truncated and result.text.count(TRUNCATED) == 1
    if extra:
        assert result.text.index(TRUNCATED) < result.text.index(OUTPUT_TRUNCATED)
        assert result.text.endswith(OUTPUT_TRUNCATED + "\n")
    else:
        assert OUTPUT_TRUNCATED not in result.text
        assert result.text.endswith("safe-footer\n")
