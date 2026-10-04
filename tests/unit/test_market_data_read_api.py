"""Phase 7 step 3B: the Assets / Market Data read API (design 3A revision 3).

Four GET endpoints over the Phase 2 market-data tables. What is asserted:

* the configured set is one exact-string set (no strip, no case folding,
  duplicates collapse) feeding the summary count, the ``configured`` flag and
  the series universe alike - and the exchange-id invariant it relies on;
* the universe holds configured-only, candles-only, runs-only and issues-only
  series, and each section is null exactly when nothing is stored;
* a run with no ``finished_at`` is ``unfinished`` everywhere, whatever its
  provisional status; "latest" is the highest id;
* ``latest_recorded_issue`` is the highest-id issue even when another has a
  later ``detected_at``;
* keyset pages (including the new text-key cursor) neither repeat nor hide
  rows while rows are inserted; every malformed input is a top-level 422;
* no planted sentinel and no internal id reaches any response;
* each endpoint runs a fixed number of SELECTs whatever the page size;
* the routes are GET-only and the read model reaches no collector,
  scheduler, reporting, evaluation or CCXT module.
"""

from __future__ import annotations

import ast
import base64
import json
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

import app.database.session as session_module
from app.api.app import create_app
from app.config import Settings
from app.database import market_data_read as market_reads
from app.database import operations_read as reads
from app.database.models import CollectionRun
from tests.import_graph import build_import_graph, descendants_of, find_path
from tests.market_data_support import (
    HOUR,
    SENTINELS,
    T0,
    MarketOps,
    populate_everything,
)

ROOT = Path(__file__).resolve().parents[2]
SUMMARY = "/operations/market-summary"
SERIES = "/operations/market-series"
RUNS = "/operations/collection-runs"
ISSUES = "/operations/quality-issues"
LISTS = {"market-series": SERIES, "collection-runs": RUNS, "quality-issues": ISSUES}


# --------------------------------------------------------------------------
# fixtures and helpers
# --------------------------------------------------------------------------


@pytest.fixture
def ops(test_settings: Settings, db_engine: None) -> Iterator[MarketOps]:
    session = session_module.get_session_factory(test_settings)()
    try:
        yield MarketOps(session)
    finally:
        session.close()


@pytest.fixture
def statements(test_settings: Settings, db_engine: None) -> Iterator[list[str]]:
    engine = session_module.get_engine(test_settings)
    seen: list[str] = []

    def record(_conn, _cursor, statement, _params, _context, _many) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    yield seen
    event.remove(engine, "before_cursor_execute", record)


def client_for(test_settings: Settings, **overrides: Any) -> TestClient:
    """An app over the same test database, with different market settings."""
    settings = Settings(
        _env_file=None,
        environment="test",
        log_format="console",
        database_url=test_settings.database_url,
        **overrides,
    )
    return TestClient(create_app(settings))


def get(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def refused(client: TestClient, path: str, reason: str, **params: Any) -> dict[str, str]:
    response = client.get(path, params=params)
    assert response.status_code == 422, response.text
    body = response.json()
    assert set(body) == {"reason", "detail"}, body
    assert body["reason"] == reason, body
    return body


def walk(client: TestClient, path: str, **params: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor = None
    for _ in range(100):
        query = dict(params)
        if cursor:
            query["cursor"] = cursor
        page = get(client, path, **query)
        items.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            return items
    raise AssertionError("pagination did not terminate")


def raw_cursor(body: Any) -> str:
    text = json.dumps(body, separators=(",", ":"))
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def series_of(item: dict[str, Any]) -> tuple[str, str, str]:
    series = item["series"]
    return series["exchange"], series["symbol"], series["timeframe"]


def by_series(items: list[dict[str, Any]]) -> dict[tuple[str, str, str], dict[str, Any]]:
    return {series_of(item): item for item in items}


def keys_in(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {key for item in value.values() for key in keys_in(item)}
    if isinstance(value, list):
        return {key for item in value for key in keys_in(item)}
    return set()


def iso(value) -> str:
    return value.isoformat().replace("+00:00", "Z")


# --------------------------------------------------------------------------
# 1. The configured set
# --------------------------------------------------------------------------


def test_configured_series_is_an_exact_string_set() -> None:
    configured = market_reads.configured_series(
        " binance", ["BTC/USDT", "BTC/USDT", "btc/usdt", " ETH/USDT"], ["1m", "1M", "1m"]
    )
    assert configured == frozenset({
        (" binance", "BTC/USDT", "1m"), (" binance", "BTC/USDT", "1M"),
        (" binance", "btc/usdt", "1m"), (" binance", "btc/usdt", "1M"),
        (" binance", " ETH/USDT", "1m"), (" binance", " ETH/USDT", "1M"),
    })
    assert len(configured) == 6  # duplicates collapsed; nothing stripped or folded
    assert isinstance(configured, frozenset)


def test_the_route_builds_the_set_from_the_exact_settings_strings() -> None:
    from app.api.routes.operations import configured_from

    settings = Settings(
        _env_file=None,
        exchange_id=" binance",
        market_symbols=("BTC/USDT", "BTC/USDT", " ETH/USDT"),
        market_timeframes=("1h", "1h", "1d"),
    )
    assert configured_from(settings) == frozenset({
        (" binance", "BTC/USDT", "1h"), (" binance", "BTC/USDT", "1d"),
        (" binance", " ETH/USDT", "1h"), (" binance", " ETH/USDT", "1d"),
    })


def test_one_set_feeds_the_count_the_flag_and_the_universe(
    test_settings: Settings, ops: MarketOps
) -> None:
    ops.run("binance", "SOL/USDT", "1h")  # stored, not configured
    with client_for(
        test_settings,
        market_symbols=("BTC/USDT", "BTC/USDT", "ETH/USDT"),
        market_timeframes=("1h", "1h"),
    ) as client:
        summary = get(client, SUMMARY)
        items = walk(client, SERIES)
    configured = {("binance", "BTC/USDT", "1h"), ("binance", "ETH/USDT", "1h")}
    assert summary["configured_series"] == 2
    assert summary["configuration_source"] == "api_settings"
    assert len(items) == len({series_of(item) for item in items}) == 3  # no duplicate rows
    assert {series_of(item) for item in items if item["configured"]} == configured
    assert by_series(items)[("binance", "SOL/USDT", "1h")]["configured"] is False


def test_whitespace_and_case_are_not_normalised_against_stored_rows(
    test_settings: Settings, ops: MarketOps
) -> None:
    ops.run("binance", "BTC/USDT", "1h")
    ops.run("binance", "BTC/USDT", "1M")
    with client_for(
        test_settings, exchange_id=" binance", market_symbols=("BTC/USDT",),
        market_timeframes=("1m",),
    ) as client:
        items = by_series(walk(client, SERIES))
    # The padded configured exchange is its own series; the stored binance
    # rows do not match it, and 1M is not 1m.
    assert items[(" binance", "BTC/USDT", "1m")]["configured"] is True
    assert items[(" binance", "BTC/USDT", "1m")]["latest_collection"] is None
    assert items[("binance", "BTC/USDT", "1h")]["configured"] is False
    assert items[("binance", "BTC/USDT", "1M")]["configured"] is False


def test_the_exchange_id_invariant_the_configured_set_relies_on() -> None:
    """The collector persists the CCXT client id; it must equal the configured id.

    ``PublicExchange.create`` resolves ``getattr(ccxt, settings.exchange_id)``
    and stores ``client.id``. If a CCXT upgrade introduces an exchange whose
    id differs from its attribute name, configured and stored strings would
    diverge and this test fails. Test-only import: the read model never
    imports CCXT.
    """
    import ccxt

    assert ccxt.exchanges, "no exchanges in this CCXT build"
    mismatched = [
        (name, getattr(ccxt, name)({}).id)
        for name in ccxt.exchanges
        if getattr(ccxt, name)({}).id != name
    ]
    assert mismatched == []
    default = Settings(_env_file=None).exchange_id
    assert getattr(ccxt, default)({}).id == default
    for variant in (f" {default}", default.upper(), default.capitalize()):
        assert not hasattr(ccxt, variant)  # the collector refuses to construct it


# --------------------------------------------------------------------------
# 2. The series universe
# --------------------------------------------------------------------------


def test_the_universe_holds_every_kind_of_series(
    test_settings: Settings, ops: MarketOps
) -> None:
    ops.market("binance", "BTC/USDT")
    ops.market("binance", "XRP/USDT")  # market metadata with no series anywhere
    ops.candles("binance", "ADA/USDT", "1h", [T0, T0 + HOUR])  # candles only, no run
    ops.run("binance", "SOL/USDT", "4h")  # run only
    ops.issue("binance", "DOT/USDT", "1d")  # issue only
    with client_for(
        test_settings, market_symbols=("BTC/USDT",), market_timeframes=("1h",)
    ) as client:
        items = by_series(walk(client, SERIES))
        summary = get(client, SUMMARY)

    assert set(items) == {
        ("binance", "BTC/USDT", "1h"),  # configured only (plus market metadata)
        ("binance", "ADA/USDT", "1h"),
        ("binance", "SOL/USDT", "4h"),
        ("binance", "DOT/USDT", "1d"),
    }
    configured_only = items[("binance", "BTC/USDT", "1h")]
    assert configured_only["configured"] is True
    assert configured_only["market"]["base"] == "BTC"
    assert configured_only["candles"] == {
        "count": 0, "oldest_open_time": None, "newest_open_time": None,
    }
    assert configured_only["latest_collection"] is None
    assert configured_only["latest_recorded_issue"] is None

    candles_only = items[("binance", "ADA/USDT", "1h")]
    assert candles_only["candles"]["count"] == 2 and candles_only["latest_collection"] is None
    assert candles_only["market"] is None
    assert items[("binance", "SOL/USDT", "4h")]["latest_collection"]["outcome"] == "succeeded"
    issues_only = items[("binance", "DOT/USDT", "1d")]
    assert issues_only["latest_recorded_issue"]["kind"] == "missing_interval"

    # The XRP market row is counted as persisted, but it is not a series.
    assert summary == {
        "configured_series": 1,
        "series_with_candles": 1,
        "series_with_collection_runs": 1,
        "persisted_markets": 2,
        "latest_collection_outcomes": {"succeeded": 1, "partial": 0, "failed": 0, "unfinished": 0},
        "configuration_source": "api_settings",
    }


def test_market_metadata_is_the_allowlisted_projection(client: TestClient, ops: MarketOps) -> None:
    ops.market("binance", "BTC/USDT", active=False)
    market = by_series(walk(client, SERIES))[("binance", "BTC/USDT", "1h")]["market"]
    assert market == {
        "base": "BTC", "quote": "USDT", "market_type": "spot",
        "active_on_exchange": False, "retrieved_at": iso(T0),
    }


def test_candle_coverage_counts_and_bounds(client: TestClient, ops: MarketOps) -> None:
    opens = [T0 + HOUR * hours for hours in (5, 0, 9, 3)]
    ops.candles("binance", "BTC/USDT", "1h", opens)
    coverage = by_series(walk(client, SERIES))[("binance", "BTC/USDT", "1h")]["candles"]
    assert coverage == {
        "count": 4, "oldest_open_time": iso(T0), "newest_open_time": iso(T0 + HOUR * 9),
    }


# --------------------------------------------------------------------------
# 3. Outcomes and "latest"
# --------------------------------------------------------------------------


def test_an_unfinished_run_is_unfinished_everywhere(client: TestClient, ops: MarketOps) -> None:
    ops.run("binance", "BTC/USDT", "1h", status="succeeded", finished=False)
    latest = by_series(walk(client, SERIES))[("binance", "BTC/USDT", "1h")]["latest_collection"]
    assert latest["outcome"] == "unfinished" and latest["finished_at"] is None
    (run,) = get(client, RUNS)["items"]
    assert run["outcome"] == "unfinished"
    assert get(client, SUMMARY)["latest_collection_outcomes"]["unfinished"] == 1
    assert get(client, RUNS, outcome="succeeded")["items"] == []
    assert len(get(client, RUNS, outcome="unfinished")["items"]) == 1


def test_finished_outcomes_are_the_stored_status(client: TestClient, ops: MarketOps) -> None:
    for symbol, status in (("A/X", "succeeded"), ("B/X", "partial"), ("C/X", "failed")):
        ops.run("binance", symbol, "1h", status=status,
                error_code="market_data_unavailable" if status == "failed" else None)
    items = by_series(walk(client, SERIES))
    assert {key[1]: item["latest_collection"]["outcome"]
            for key, item in items.items() if item["latest_collection"]} == {
        "A/X": "succeeded", "B/X": "partial", "C/X": "failed",
    }
    failed = items[("binance", "C/X", "1h")]["latest_collection"]
    assert failed["error_code"] == "market_data_unavailable"
    assert get(client, SUMMARY)["latest_collection_outcomes"] == {
        "succeeded": 1, "partial": 1, "failed": 1, "unfinished": 0,
    }
    outcomes = [run["outcome"] for run in get(client, RUNS, outcome=["partial", "failed"])["items"]]
    assert outcomes == ["failed", "partial"]


def test_the_latest_run_is_the_highest_id_with_every_stored_field(
    client: TestClient, ops: MarketOps
) -> None:
    ops.run("binance", "BTC/USDT", "1h", status="failed", started_at=T0 + HOUR * 5)
    latest = ops.run(
        "binance", "BTC/USDT", "1h", status="partial", started_at=T0,  # earlier clock, later row
        fetched=7, stored=5, duplicates=2, pages=3, error_code=None,
    )
    view = by_series(walk(client, SERIES))[("binance", "BTC/USDT", "1h")]["latest_collection"]
    assert view == {
        "outcome": "partial",
        "started_at": iso(latest.started_at),
        "finished_at": iso(latest.finished_at),
        "candles_fetched": 7,
        "candles_stored": 5,
        "duplicates_skipped": 2,
        "pages_fetched": 3,
        "error_code": None,
    }


def test_the_latest_recorded_issue_is_the_highest_id_not_the_latest_detected(
    client: TestClient, ops: MarketOps
) -> None:
    ops.issue("binance", "BTC/USDT", "1h", kind="stale_series", detected_at=T0 + HOUR * 10)
    ops.issue("binance", "BTC/USDT", "1h", kind="missing_interval", severity="rejected",
              detected_at=T0, open_time=T0 - HOUR)
    issue = by_series(walk(client, SERIES))[("binance", "BTC/USDT", "1h")]["latest_recorded_issue"]
    assert issue == {
        "kind": "missing_interval", "severity": "rejected",
        "detected_at": iso(T0), "open_time": iso(T0 - HOUR),
    }


def test_quality_issues_show_the_recording_runs_start(client: TestClient, ops: MarketOps) -> None:
    run = ops.run("binance", "BTC/USDT", "1h", started_at=T0 + HOUR)
    ops.issue("binance", "BTC/USDT", "1h", run=run)
    ops.issue("binance", "BTC/USDT", "1h", kind="stale_series")
    unlinked, linked = get(client, ISSUES)["items"]
    assert linked["collection_started_at"] == iso(T0 + HOUR)
    assert unlinked["collection_started_at"] is None
    assert set(linked) == {
        "series", "kind", "severity", "detected_at", "open_time", "collection_started_at",
    }


def test_collection_runs_carry_exactly_the_approved_fields(
    client: TestClient, ops: MarketOps
) -> None:
    ops.run("binance", "BTC/USDT", "1h")
    (run,) = get(client, RUNS)["items"]
    assert set(run) == {
        "series", "outcome", "started_at", "finished_at", "requested_since", "candles_fetched",
        "candles_stored", "duplicates_skipped", "pages_fetched", "error_code", "source",
    }
    assert run["source"] == "ccxt"


def test_the_source_column_has_one_writer_and_it_leaves_the_literal_default() -> None:
    """Evidence for exposing `source`: it is never set from input or configuration."""
    assert CollectionRun.__table__.c.source.default.arg == "ccxt"
    constructions = []
    for path in (ROOT / "app").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "CollectionRun":
                constructions.append((path.relative_to(ROOT).as_posix(), node))
            if isinstance(node, ast.Attribute) and node.attr == "source" and isinstance(
                node.ctx, ast.Store
            ):
                raise AssertionError(f"{path}: assigns .source")
    assert [path for path, _ in constructions] == ["app/collectors/repository.py"]
    assert all("source" not in {kw.arg for kw in node.keywords} for _, node in constructions)


# --------------------------------------------------------------------------
# 4. Filters
# --------------------------------------------------------------------------


def test_series_filters_are_exact(client: TestClient, ops: MarketOps) -> None:
    ops.run("binance", "BTC/USDT", "1h")
    ops.run("binance", "BTC/USDT", "4h")
    ops.issue("binance", "BTC/USDT", "4h", kind="stale_series", severity="warning")
    ops.issue("binance", "BTC/USDT", "1h", kind="malformed_row", severity="rejected")
    page = get(client, SERIES, exchange="binance", symbol="BTC/USDT", timeframe="4h")
    assert [series_of(item) for item in page["items"]] == [("binance", "BTC/USDT", "4h")]
    assert get(client, SERIES, symbol="BTC/USD")["items"] == []  # exact, not prefix
    assert [series_of(r) for r in get(client, RUNS, timeframe="1h")["items"]] == [
        ("binance", "BTC/USDT", "1h")
    ]
    kinds = [i["kind"] for i in get(client, ISSUES, kind="malformed_row")["items"]]
    assert kinds == ["malformed_row"]
    severities = [i["severity"] for i in get(client, ISSUES, severity=["warning"])["items"]]
    assert severities == ["warning"]
    assert get(client, ISSUES, kind="stale_series", severity="rejected")["items"] == []


def test_the_configured_filter(client: TestClient, ops: MarketOps) -> None:
    ops.run("binance", "SOL/USDT", "1h")
    configured = {series_of(i) for i in walk(client, SERIES, configured="true")}
    others = {series_of(i) for i in walk(client, SERIES, configured="false")}
    assert configured == {("binance", "BTC/USDT", "1h"), ("binance", "ETH/USDT", "1h")}
    assert others == {("binance", "SOL/USDT", "1h")}


NUL = chr(0)


@pytest.mark.parametrize(
    ("path", "params"),
    [
        (SERIES, {"configured": "yes"}),
        (SERIES, {"configured": "True"}),
        (SERIES, {"exchange": "x" * 65}),
        (SERIES, {"symbol": ""}),
        (SERIES, {"timeframe": "1" * 17}),
        (SERIES, {"symbol": "BTC" + NUL + "USDT"}),
        (SERIES, {"exchange": "bin" + chr(0x1F) + "ance"}),
        (RUNS, {"outcome": "running"}),
        (RUNS, {"symbol": "a" + chr(0x7F)}),
        (ISSUES, {"kind": "gap"}),
        (ISSUES, {"severity": "error"}),
        (ISSUES, {"timeframe": NUL}),
    ],
)
def test_invalid_filters_are_a_top_level_422(client: TestClient, path, params) -> None:
    refused(client, path, "invalid_filter", **params)


def test_a_valid_filter_matching_nothing_is_an_empty_page(client: TestClient) -> None:
    for path in (SERIES, RUNS, ISSUES):
        assert get(client, path, exchange="kraken")["items"] == []


# --------------------------------------------------------------------------
# 5. Cursors and paging
# --------------------------------------------------------------------------


def test_market_series_pages_by_text_key_in_order(test_settings: Settings, ops: MarketOps) -> None:
    for symbol in ("E/X", "B/X", "D/X", "A/X", "C/X"):
        ops.run("binance", symbol, "1h")
    with client_for(test_settings, market_symbols=("Z/X",), market_timeframes=("1h",)) as client:
        first = get(client, SERIES, limit=2)
        ops.run("binance", "AA/X", "1h")  # sorts before the cursor: not in this walk
        ops.run("binance", "ZZ/X", "1h")  # sorts after it: appears at its place
        rest = walk(client, SERIES, limit=2, cursor=first["next_cursor"])
    symbols = [item["series"]["symbol"] for item in first["items"] + rest]
    assert symbols == ["A/X", "B/X", "C/X", "D/X", "E/X", "Z/X", "ZZ/X"]
    assert len(symbols) == len(set(symbols))


@pytest.mark.parametrize("path", [RUNS, ISSUES])
def test_runs_and_issues_page_newest_first_without_gaps(
    client: TestClient, ops: MarketOps, path: str
) -> None:
    for minute in range(5):
        when = T0 + HOUR * minute
        if path == RUNS:
            ops.run("binance", "BTC/USDT", "1h", started_at=when)
        else:
            ops.issue("binance", "BTC/USDT", "1h", detected_at=when)
    first = get(client, path, limit=2)
    if path == RUNS:
        ops.run("binance", "BTC/USDT", "1h", started_at=T0 + HOUR * 99)
    else:
        ops.issue("binance", "BTC/USDT", "1h", detected_at=T0 + HOUR * 99)
    rest = walk(client, path, limit=2, cursor=first["next_cursor"])
    field = "started_at" if path == RUNS else "detected_at"
    seen = [item[field] for item in first["items"] + rest]
    assert seen == [iso(T0 + HOUR * minute) for minute in reversed(range(5))]


def _bad_text_cursors() -> dict[str, str]:
    good = ["binance", "BTC/USDT", "1h"]

    def series_cursor(keys: list[Any], *, endpoint: str = "market-series", version: int = 1) -> str:
        return raw_cursor({"v": version, "e": endpoint, "k": keys})

    return {
        "not base64": "!!!!" + series_cursor(good),
        "padded": series_cursor(good) + "=",
        "wrong endpoint": series_cursor(good, endpoint="attempts"),
        "wrong version": series_cursor(good, version=2),
        "too few keys": series_cursor(good[:2]),
        "too many keys": series_cursor([*good, "x"]),
        "int key": series_cursor(["binance", 7, "1h"]),
        "null key": series_cursor(["binance", None, "1h"]),
        "empty key": series_cursor(["", "BTC/USDT", "1h"]),
        "nul": series_cursor(["bin" + NUL, "BTC/USDT", "1h"]),
        "control": series_cursor(["binance", "B" + chr(0x1B), "1h"]),
        "surrogate": series_cursor(["binance", chr(0xD800), "1h"]),
        "exchange too long": series_cursor(["x" * 65, "B/X", "1h"]),
        "timeframe too long": series_cursor(["binance", "B/X", "1" * 17]),
        "oversized": "A" * 2049,
    }


def test_text_key_cursors_are_strictly_refused(client: TestClient) -> None:
    for name, cursor in _bad_text_cursors().items():
        response = client.get(SERIES, params={"cursor": cursor})
        assert response.status_code == 422, (name, response.text)
        assert response.json()["reason"] == "invalid_cursor", name


def test_a_valid_text_cursor_is_accepted(client: TestClient) -> None:
    cursor = raw_cursor({"v": 1, "e": "market-series", "k": ["binance", "BTC/USDT", "1h"]})
    items = get(client, SERIES, cursor=cursor)["items"]
    assert [series_of(item) for item in items] == [("binance", "ETH/USDT", "1h")]


@pytest.mark.parametrize("endpoint", ["collection-runs", "quality-issues"])
def test_integer_cursors_keep_the_step_2b_bounds(client: TestClient, endpoint: str) -> None:
    for value in (0, -1, 2**31, 2**63):
        response = client.get(
            LISTS[endpoint], params={"cursor": raw_cursor({"v": 1, "e": endpoint, "k": [value]})}
        )
        assert response.json() == {"reason": "invalid_cursor",
                                   "detail": "the cursor's key is out of range"}, value
    ok = raw_cursor({"v": 1, "e": endpoint, "k": [2**31 - 1]})
    assert get(client, LISTS[endpoint], cursor=ok)["items"] == []


def test_a_real_cursor_is_refused_by_another_endpoint(client: TestClient, ops: MarketOps) -> None:
    for minute in range(3):
        ops.run("binance", "BTC/USDT", "1h", started_at=T0 + HOUR * minute)
    cursor = get(client, RUNS, limit=1)["next_cursor"]
    for path in (ISSUES, SERIES, "/operations/attempts", "/operations/deliveries"):
        assert client.get(path, params={"cursor": cursor}).json()["reason"] == "invalid_cursor"


# --------------------------------------------------------------------------
# 5b. Remediation: P7S3B-01 (issued cursors round-trip) and P7S3B-02 (Cc)
# --------------------------------------------------------------------------

GRIN = chr(0x1F600)  # outside the BMP: JSON spells it as a 12-character pair
WIDEST = chr(0x10FFFF)
#: Astra's exact P7S3B-01 reproduction values.
ASTRA_EXCHANGE = GRIN * 64
ASTRA_SYMBOLS = (GRIN * 62 + "A/", GRIN * 62 + "B/")
C1_CONTROLS = (0x80, 0x85, 0x9F)


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("ascii at width", ["e" * 64, "s" * 64, "t" * 16]),
        ("bmp at width", [chr(0x4E2D) * 64, chr(0x00E9) * 64, chr(0x0416) * 16]),
        ("non-bmp at width", [GRIN * 64, GRIN * 64, GRIN * 16]),
        ("widest at width", [WIDEST * 64, WIDEST * 64, WIDEST * 16]),
        ("mixed", ["binance", chr(0x20AC) + "/" + GRIN, "1h"]),
        ("astra", [ASTRA_EXCHANGE, ASTRA_SYMBOLS[0], "1h"]),
    ],
)
def test_every_accepted_text_key_round_trips(name: str, key: list[str]) -> None:
    token = reads.encode_cursor(reads.ENDPOINT_MARKET_SERIES, key)
    assert len(token) <= reads._CURSOR_LENGTH_FOR[reads.ENDPOINT_MARKET_SERIES], name
    assert list(reads.decode_cursor(reads.ENDPOINT_MARKET_SERIES, token)) == key, name


def test_the_text_cursor_bound_is_the_encoders_worst_case() -> None:
    worst = reads.encode_cursor(
        reads.ENDPOINT_MARKET_SERIES, [WIDEST * 64, WIDEST * 64, WIDEST * 16]
    )
    bound = reads._CURSOR_LENGTH_FOR[reads.ENDPOINT_MARKET_SERIES]
    assert len(worst) <= bound < len(worst) + 64  # derived, not a loose guess
    # One character longer than the contract is still refused by the key rule.
    too_long = raw_cursor({"v": 1, "e": "market-series", "k": [WIDEST * 65, "B/X", "1h"]})
    with pytest.raises(reads.CursorError):
        reads.decode_cursor(reads.ENDPOINT_MARKET_SERIES, too_long)
    # The Step 2B endpoints keep their bound.
    assert set(reads._CURSOR_LENGTH_FOR) == {reads.ENDPOINT_MARKET_SERIES}


def test_a_server_issued_unicode_cursor_pages_on(test_settings: Settings, db_engine: None) -> None:
    """Astra's reproduction: a valid 2078-character next_cursor must be accepted."""
    with client_for(
        test_settings, exchange_id=ASTRA_EXCHANGE, market_symbols=ASTRA_SYMBOLS,
        market_timeframes=("1h",),
    ) as client:
        first = get(client, SERIES, configured="true", limit=1)
        assert first["next_cursor"] and len(first["next_cursor"]) > 2048
        second = get(client, SERIES, configured="true", limit=1, cursor=first["next_cursor"])
    assert [series_of(item) for item in first["items"] + second["items"]] == [
        (ASTRA_EXCHANGE, symbol, "1h") for symbol in ASTRA_SYMBOLS
    ]
    assert second["next_cursor"] is None


def test_issued_cursors_round_trip_over_stored_unicode_series(
    client: TestClient, ops: MarketOps
) -> None:
    symbols = [GRIN * 62 + "A/", chr(0x00E9) * 64, WIDEST * 63 + "Z", "ASCII/X"]
    for symbol in symbols:
        ops.run(GRIN * 64, symbol, GRIN * 16)
    items = walk(client, SERIES, exchange=GRIN * 64, limit=1)
    assert [item["series"]["symbol"] for item in items] == sorted(symbols)


@pytest.mark.parametrize("code", C1_CONTROLS)
@pytest.mark.parametrize("path", [SERIES, RUNS, ISSUES])
def test_c1_controls_are_refused_in_filters(client: TestClient, path: str, code: int) -> None:
    assert unicodedata.category(chr(code)) == "Cc"
    body = refused(client, path, "invalid_filter", symbol="A" + chr(code) + "B")
    assert body["detail"] == "symbol must be 1-64 characters with no control characters"


@pytest.mark.parametrize("code", C1_CONTROLS)
def test_c1_controls_are_refused_in_cursor_keys(client: TestClient, code: int) -> None:
    key = ["binance", "A" + chr(code) + "B", "1h"]
    cursor = raw_cursor({"v": 1, "e": "market-series", "k": key})
    assert client.get(SERIES, params={"cursor": cursor}).json() == {
        "reason": "invalid_cursor", "detail": "the cursor's key is not a valid series value",
    }


def test_every_control_category_is_refused_and_printable_text_is_not() -> None:
    controls = [code for code in range(0x110000) if unicodedata.category(chr(code)) == "Cc"]
    assert len(controls) == 65  # C0 (32) + DEL + C1 (32)
    for code in controls:
        assert not reads.is_series_text("A" + chr(code) + "B", 64), hex(code)
    for code in (0xD800, 0xDBFF, 0xDC00, 0xDFFF):  # lone surrogates stay refused
        assert not reads.is_series_text(chr(code), 64), hex(code)
    for text in ("BTC/USDT", chr(0x20AC) + "/" + chr(0x00A5), GRIN, chr(0x00A0) + "x",
                 "a b", chr(0x65E5) + chr(0x672C) + "/" + chr(0x5186), WIDEST):
        assert reads.is_series_text(text, 64), repr(text)



def test_step_2b_cursors_are_unchanged() -> None:
    """The extension is additive: the Step 2B shapes and length bound are as before."""
    assert reads.MAX_CURSOR_LENGTH == 512
    assert reads._CURSOR_SHAPES[reads.ENDPOINT_ATTEMPTS] == ("int",)
    assert reads._CURSOR_SHAPES[reads.ENDPOINT_REPORT_SUMMARIES] == ("instant", "int")
    with pytest.raises(reads.CursorError):
        reads.decode_cursor(reads.ENDPOINT_ATTEMPTS, "A" * 513)


@pytest.mark.parametrize("path", [SERIES, RUNS, ISSUES])
@pytest.mark.parametrize("value", ["0", "-1", "201", "abc", "1.5", "", "+5"])
def test_invalid_limits_are_a_top_level_422(client: TestClient, path: str, value: str) -> None:
    refused(client, path, "invalid_limit", limit=value)


def test_exact_refusal_bodies(client: TestClient) -> None:
    assert client.get(SERIES, params={"configured": "maybe"}).json() == {
        "reason": "invalid_filter", "detail": "configured must be true or false",
    }
    assert client.get(RUNS, params={"limit": "abc"}).json() == {
        "reason": "invalid_limit", "detail": "limit must be a single integer between 1 and 200",
    }
    assert client.get(ISSUES, params={"cursor": "!!!!"}).json() == {
        "reason": "invalid_cursor", "detail": "the cursor is not URL-safe Base64",
    }


# --------------------------------------------------------------------------
# 6. Exclusions, from the actual JSON
# --------------------------------------------------------------------------

FORBIDDEN_KEYS = {
    "id", "market_id", "collection_run_id", "metadata_snapshot", "detail", "context",
    "open", "high", "low", "close", "volume", "status", "tracked", "healthy", "health",
    "resolved", "open_state", "message", "details", "url",
}


@pytest.mark.parametrize("path", [SUMMARY, SERIES, RUNS, ISSUES])
def test_no_sentinel_or_internal_field_reaches_a_response(
    client: TestClient, ops: MarketOps, path: str
) -> None:
    populate_everything(ops)
    response = client.get(path)
    assert response.status_code == 200
    text = response.text
    for sentinel in SENTINELS:
        assert sentinel not in text, sentinel
    for word in ("Traceback", "user:pass", "https://", "database_url", "telegram"):
        assert word not in text, word
    assert not keys_in(response.json()) & FORBIDDEN_KEYS


def test_the_sentinels_really_are_stored(ops: MarketOps) -> None:
    """Guards the guard: the leak test must not pass vacuously."""
    populate_everything(ops)
    from app.database.models import DataQualityIssue, Market, SystemEvent

    session = ops.session
    assert "SENTINEL" in json.dumps(session.query(Market).first().metadata_snapshot)
    issue = session.query(DataQualityIssue).first()
    assert "SENTINEL" in issue.detail and "SENTINEL" in json.dumps(issue.context)
    assert "SENTINEL" in session.query(SystemEvent).first().message


# --------------------------------------------------------------------------
# 7. Fixed statement counts
# --------------------------------------------------------------------------

EXPECTED_SELECTS = {SUMMARY: 4, SERIES: 5, RUNS: 1, ISSUES: 1}


def _populate_many(ops: MarketOps, count: int) -> None:
    for index in range(count):
        symbol = f"S{index:02d}/X"
        ops.market("binance", symbol)
        run = ops.run("binance", symbol, "1h", status="partial")
        ops.candles("binance", symbol, "1h", [T0, T0 + HOUR], run=run)
        ops.issue("binance", symbol, "1h", run=run)


@pytest.mark.parametrize("path", [SUMMARY, SERIES, RUNS, ISSUES])
def test_statement_count_does_not_grow_with_page_size(
    client: TestClient, ops: MarketOps, statements: list[str], path: str
) -> None:
    _populate_many(ops, 6)
    counts = {}
    for limit in (1, 6):
        statements.clear()
        params = {} if path == SUMMARY else {"limit": limit}
        get(client, path, **params)
        counts[limit] = sum(1 for sql in statements if sql.lstrip().upper().startswith("SELECT"))
    assert counts[1] == counts[6] == EXPECTED_SELECTS[path], counts


def test_an_empty_series_page_stops_after_the_universe(
    client: TestClient, statements: list[str]
) -> None:
    statements.clear()
    assert get(client, SERIES, exchange="kraken")["items"] == []
    assert sum(1 for sql in statements if sql.lstrip().upper().startswith("SELECT")) == 1


def test_reads_never_write(client: TestClient, ops: MarketOps, statements: list[str]) -> None:
    populate_everything(ops)
    statements.clear()
    for path in (SUMMARY, SERIES, RUNS, ISSUES):
        get(client, path)
    assert statements
    assert not [sql for sql in statements if sql.lstrip().upper().split()[0]
                in {"INSERT", "UPDATE", "DELETE", "CREATE", "ALTER", "DROP"}]


# --------------------------------------------------------------------------
# 8. Surface and layering
# --------------------------------------------------------------------------


def test_the_new_routes_are_get_only(client: TestClient) -> None:
    for path in (SUMMARY, SERIES, RUNS, ISSUES):
        for method in ("post", "put", "patch", "delete"):
            assert getattr(client, method)(path).status_code == 405, (method, path)


def test_openapi_documents_the_honest_semantics(client: TestClient) -> None:
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    issue = schemas["MarketSeriesView"]["properties"]["latest_recorded_issue"]["description"]
    assert "highest insertion id" in issue and "not necessarily" in issue
    assert "open/resolved" in issue
    source = schemas["MarketSummaryView"]["properties"]["configuration_source"]["description"]
    assert "not proof" in source and "scheduler" in source
    for name in ("MarketSummaryView", "MarketSeriesView", "CollectionRunView", "QualityIssueView",
                 "StoredMarketView", "CandleCoverageView", "CollectionOutcomeView",
                 "LatestIssueView"):
        assert schemas[name].get("additionalProperties") is False, name
    text = json.dumps(schemas).lower()
    for word in ("tracked", "healthy"):
        assert f'"{word}"' not in text


def test_the_read_model_imports_only_the_approved_modules() -> None:
    graph = build_import_graph(ROOT, scope="all")
    internal = {edge for edge in graph["app.database.market_data_read"] if edge.startswith("app")}
    assert internal == {"app.database.models", "app.database.operations_read"}, internal


PHASE_6_AND_EVALUATION = ("app.scheduler", "app.reporting", "app.evaluation")
#: Collector business logic. app.collectors.timeframes is not in this list: it
#: is the pure timeframe vocabulary that app.config validates settings with,
#: so every route has always reached it through app.config.
COLLECTOR_LOGIC = (
    "app.collectors.service",
    "app.collectors.exchange",
    "app.collectors.repository",
    "app.collectors.ohlcv",
    "app.collectors.validation",
)


def test_the_read_model_reaches_no_collector_or_phase_6_module() -> None:
    graph = build_import_graph(ROOT, scope="all")
    forbidden = descendants_of(("app.collectors", *PHASE_6_AND_EVALUATION))
    targets = {name for name in graph if forbidden(name)}
    assert any(name.startswith("app.collectors") for name in targets)
    trail = find_path(graph, "app.database.market_data_read", targets)
    assert trail is None, " -> ".join(trail or [])


def test_the_operations_router_reaches_no_collector_logic_or_phase_6_module() -> None:
    graph = build_import_graph(ROOT, scope="all")
    forbidden = descendants_of((*COLLECTOR_LOGIC, *PHASE_6_AND_EVALUATION))
    targets = {name for name in graph if forbidden(name)}
    assert set(COLLECTOR_LOGIC) <= targets
    trail = find_path(graph, "app.api.routes.operations", targets)
    assert trail is None, " -> ".join(trail or [])


def test_the_read_model_does_not_import_ccxt() -> None:
    source = (ROOT / "app" / "database" / "market_data_read.py").read_text(encoding="utf-8")
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        (node.module or "").split(".")[0]
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom)
    }
    assert "ccxt" not in imported
    graph = build_import_graph(ROOT, scope="all")
    assert find_path(graph, "app.database.market_data_read", {"app.collectors.exchange"}) is None
