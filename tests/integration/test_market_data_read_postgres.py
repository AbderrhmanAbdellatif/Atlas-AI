"""Phase 7 step 3B on real PostgreSQL: the Assets / Market Data read API.

What SQLite cannot prove: row-value ``IN`` over the Alembic-built schema,
``timestamptz`` round-trips, NUL refused before the driver sees it, the
read-only transaction, and that a read leaves every row exactly as it was.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

import app.database.session as session_module
from app.api.app import create_app
from app.config import Settings
from tests.integration.conftest import database_url
from tests.market_data_support import HOUR, SENTINELS, T0, MarketOps, populate_everything

pytestmark = pytest.mark.integration

SUMMARY = "/operations/market-summary"
SERIES = "/operations/market-series"
RUNS = "/operations/collection-runs"
ISSUES = "/operations/quality-issues"
EXPECTED_SELECTS = {SUMMARY: 4, SERIES: 5, RUNS: 1, ISSUES: 1}
TABLES = ("markets", "ohlcv_candles", "collection_runs", "data_quality_issues", "system_events")


@pytest.fixture
def settings(pg_schema: Engine) -> Iterator[Settings]:
    session_module.dispose_engine()
    yield Settings(_env_file=None, environment="test", database_url=database_url())
    session_module.dispose_engine()


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def ops(pg_schema: Engine) -> Iterator[MarketOps]:
    engine = create_engine(database_url(), poolclass=NullPool)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield MarketOps(session)
    finally:
        session.close()
        engine.dispose()


@pytest.fixture
def statements(client: TestClient, settings: Settings) -> Iterator[list[str]]:
    engine = session_module.get_engine(settings)
    seen: list[str] = []

    def record(_conn, _cursor, statement, _params, _context, _many) -> None:
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    yield seen
    event.remove(engine, "before_cursor_execute", record)


def get(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def walk(client: TestClient, path: str, **params: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor = None
    while True:
        query = dict(params)
        if cursor:
            query["cursor"] = cursor
        page = get(client, path, **query)
        items.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            return items


def series_of(item: dict[str, Any]) -> tuple[str, str, str]:
    series = item["series"]
    return series["exchange"], series["symbol"], series["timeframe"]


def iso(value) -> str:
    return value.isoformat().replace("+00:00", "Z")


def snapshot() -> dict[str, list[dict[str, Any]]]:
    engine = create_engine(database_url(), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            return {
                table: [dict(row) for row in connection.execute(text(
                    f"SELECT xmin::text AS _xmin, * FROM {table} ORDER BY id")).mappings()]
                for table in TABLES
            }
    finally:
        engine.dispose()


def test_universe_outcomes_and_latest_semantics_on_postgres(
    client: TestClient, ops: MarketOps
) -> None:
    ops.market("binance", "BTC/USDT")
    ops.candles("binance", "ADA/USDT", "1h", [T0, T0 + HOUR * 4])  # candles only
    ops.run("binance", "SOL/USDT", "4h", status="failed", started_at=T0 + HOUR * 3)
    ops.run("binance", "SOL/USDT", "4h", status="succeeded", finished=False, started_at=T0)
    ops.issue("binance", "DOT/USDT", "1d", kind="stale_series", detected_at=T0 + HOUR * 9)
    ops.issue("binance", "DOT/USDT", "1d", kind="missing_interval", detected_at=T0)
    items = {series_of(item): item for item in walk(client, SERIES)}

    assert set(items) == {
        ("binance", "BTC/USDT", "1h"), ("binance", "ETH/USDT", "1h"),  # configured
        ("binance", "ADA/USDT", "1h"), ("binance", "SOL/USDT", "4h"),
        ("binance", "DOT/USDT", "1d"),
    }
    assert items[("binance", "BTC/USDT", "1h")]["market"]["quote"] == "USDT"
    assert items[("binance", "ADA/USDT", "1h")]["candles"] == {
        "count": 2, "oldest_open_time": iso(T0), "newest_open_time": iso(T0 + HOUR * 4),
    }
    assert items[("binance", "SOL/USDT", "4h")]["latest_collection"]["outcome"] == "unfinished"
    latest_issue = items[("binance", "DOT/USDT", "1d")]["latest_recorded_issue"]
    assert latest_issue["kind"] == "missing_interval"
    summary = get(client, SUMMARY)
    assert summary["configured_series"] == 2 and summary["series_with_candles"] == 1
    assert summary["latest_collection_outcomes"]["unfinished"] == 1


def test_text_key_paging_on_postgres(client: TestClient, ops: MarketOps) -> None:
    for symbol in ("E/X", "B/X", "D/X", "A/X", "C/X"):
        ops.run("binance", symbol, "1h")
    items = walk(client, SERIES, limit=2, configured="false")
    symbols = [item["series"]["symbol"] for item in items]
    assert symbols == ["A/X", "B/X", "C/X", "D/X", "E/X"]


@pytest.mark.parametrize("path", [SUMMARY, SERIES, RUNS, ISSUES])
def test_no_sentinel_reaches_a_postgres_response(
    client: TestClient, ops: MarketOps, path: str
) -> None:
    populate_everything(ops)
    response = client.get(path)
    assert response.status_code == 200
    for sentinel in SENTINELS:
        assert sentinel not in response.text, sentinel


@pytest.mark.parametrize("path", [SUMMARY, SERIES, RUNS, ISSUES])
def test_reads_are_read_only_bounded_and_fixed_in_count(
    client: TestClient, ops: MarketOps, statements: list[str], path: str
) -> None:
    for index in range(4):
        symbol = f"S{index}/X"
        ops.market("binance", symbol)
        run = ops.run("binance", symbol, "1h")
        ops.candles("binance", symbol, "1h", [T0], run=run)
        ops.issue("binance", symbol, "1h", run=run)
    counts = {}
    for limit in (1, 4):
        statements.clear()
        get(client, path, **({} if path == SUMMARY else {"limit": limit}))
        assert statements[0] == "SET TRANSACTION READ ONLY", statements[:2]
        assert statements[1].startswith("SET LOCAL statement_timeout"), statements[:2]
        counts[limit] = sum(1 for sql in statements if sql.lstrip().upper().startswith("SELECT"))
    assert counts[1] == counts[4] == EXPECTED_SELECTS[path], counts
    if path == SERIES:
        joined = " ".join(statements).lower()
        assert "metadata_snapshot" not in joined and "detail" not in joined


def test_reading_changes_no_row(client: TestClient, ops: MarketOps) -> None:
    populate_everything(ops)
    before = snapshot()
    for path in (SUMMARY, SERIES, RUNS, ISSUES):
        walk(client, path, limit=1) if path != SUMMARY else get(client, path)
    assert snapshot() == before


def test_nul_and_bad_text_cursors_are_422_on_postgres(client: TestClient, ops: MarketOps) -> None:
    populate_everything(ops)
    for path in (SERIES, RUNS, ISSUES):
        response = client.get(path, params={"symbol": "BTC" + chr(0) + "USDT"})
        assert response.status_code == 422 and response.json()["reason"] == "invalid_filter"
    body = json.dumps({"v": 1, "e": "market-series", "k": ["binance", "B" + chr(0) + "X", "1h"]})
    cursor = base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")
    response = client.get(SERIES, params={"cursor": cursor})
    assert response.status_code == 422 and response.json()["reason"] == "invalid_cursor"



GRIN = chr(0x1F600)


def test_astras_unicode_cursor_round_trips_on_postgres(settings: Settings) -> None:
    exchange = GRIN * 64
    symbols = (GRIN * 62 + "A/", GRIN * 62 + "B/")
    configured = Settings(
        _env_file=None, environment="test", database_url=database_url(),
        exchange_id=exchange, market_symbols=symbols, market_timeframes=("1h",),
    )
    with TestClient(create_app(configured)) as client:
        first = get(client, SERIES, configured="true", limit=1)
        assert len(first["next_cursor"]) > 2048
        second = get(client, SERIES, configured="true", limit=1, cursor=first["next_cursor"])
    assert [series_of(item) for item in first["items"] + second["items"]] == [
        (exchange, symbol, "1h") for symbol in symbols
    ]


def test_stored_unicode_series_page_on_postgres(client: TestClient, ops: MarketOps) -> None:
    symbols = [GRIN * 62 + "A/", chr(0x00E9) * 64, chr(0x10FFFF) * 63 + "Z"]
    for symbol in symbols:
        ops.run(GRIN * 64, symbol, GRIN * 16)
    items = walk(client, SERIES, exchange=GRIN * 64, limit=1)
    assert [item["series"]["symbol"] for item in items] == sorted(symbols)


@pytest.mark.parametrize("code", [0x85, 0x9F])
def test_c1_controls_are_refused_on_postgres(client: TestClient, code: int) -> None:
    value = "A" + chr(code) + "B"
    for path in (SERIES, RUNS, ISSUES):
        response = client.get(path, params={"symbol": value})
        assert response.status_code == 422 and response.json()["reason"] == "invalid_filter"
    body = json.dumps({"v": 1, "e": "market-series", "k": ["binance", value, "1h"]})
    cursor = base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")
    response = client.get(SERIES, params={"cursor": cursor})
    assert response.status_code == 422 and response.json()["reason"] == "invalid_cursor"
