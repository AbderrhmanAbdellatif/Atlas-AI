"""Market-data storage on real PostgreSQL.

What SQLite cannot prove, even with ExactDecimal in place: that the server
itself stores NUMERIC(38,18) exactly, that the JSONB metadata snapshot
round-trips, that the unique constraint and the OHLC CHECK constraints are
enforced by the database rather than by the ORM, and that all of it survives
the migration chain.

    .venv/Scripts/python.exe scripts/local_postgres.py start
    ATLAS_TEST_DATABASE_URL=... pytest -m integration
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.collectors import repository
from app.collectors.exchange import MarketInfo
from app.collectors.ohlcv import Candle
from app.database.models import DataQualityKind, DataQualitySeverity, Market, OhlcvCandle

pytestmark = pytest.mark.integration

EXCHANGE = "pgtest"
SYMBOL = "BTC/USDT"
TIMEFRAME = "1h"
OPEN_TIME = datetime(2026, 1, 1, 23, 0, tzinfo=UTC)


def candle(open_time: datetime = OPEN_TIME, **overrides: Decimal) -> Candle:
    values: dict[str, Decimal] = {
        "open": Decimal("100"),
        "high": Decimal("110"),
        "low": Decimal("90"),
        "close": Decimal("105"),
        "volume": Decimal("10"),
    }
    values.update(overrides)
    return Candle(symbol=SYMBOL, timeframe=TIMEFRAME, open_time=open_time, **values)


# --- schema, as the server actually built it ------------------------------


def test_the_migration_creates_the_market_data_tables(pg_schema: Engine) -> None:
    tables = set(inspect(pg_schema).get_table_names())
    assert {"markets", "ohlcv_candles", "collection_runs", "data_quality_issues"} <= tables


def test_price_columns_are_numeric_not_float(pg_schema: Engine) -> None:
    """Float columns would make every stored price approximate."""
    columns = {c["name"]: c for c in inspect(pg_schema).get_columns("ohlcv_candles")}
    for name in ("open", "high", "low", "close", "volume"):
        column_type = str(columns[name]["type"]).upper()
        assert "NUMERIC" in column_type, f"{name} is {column_type}"
        assert "38" in column_type and "18" in column_type


def test_the_candle_identity_constraint_exists_on_the_server(pg_schema: Engine) -> None:
    constraints = inspect(pg_schema).get_unique_constraints("ohlcv_candles")
    identity = [c for c in constraints if c["name"] == "candle_identity"]
    assert identity, [c["name"] for c in constraints]
    assert identity[0]["column_names"] == ["exchange", "symbol", "timeframe", "open_time"]


# --- exact decimals on the real engine -----------------------------------


def test_eighteen_decimal_places_survive_the_round_trip(pg_session: Session) -> None:
    precise = candle(
        open=Decimal("0.000000000000000001"),
        high=Decimal("99999999999999999999"),
        low=Decimal("0.000000000000000001"),
        close=Decimal("1.234567890123456789"),
        volume=Decimal("12345.678901234567890"),
    )
    repository.store_candles(pg_session, EXCHANGE, [precise])
    pg_session.commit()
    pg_session.expire_all()

    stored = pg_session.execute(select(OhlcvCandle)).scalar_one()
    assert stored.open == Decimal("0.000000000000000001")
    assert stored.high == Decimal("99999999999999999999")
    assert stored.close == Decimal("1.234567890123456789")
    assert stored.volume == Decimal("12345.678901234567890")


def test_a_price_arithmetic_identity_holds_after_storage(pg_session: Session) -> None:
    """The point of exactness: sums stay exact."""
    tenths = [
        candle(
            OPEN_TIME - timedelta(hours=i),
            open=Decimal("0.1"), high=Decimal("0.1"),
            low=Decimal("0.1"), close=Decimal("0.1"),
        )
        for i in range(10)
    ]
    repository.store_candles(pg_session, EXCHANGE, tenths)
    pg_session.commit()

    total = sum(
        (c.close for c in repository.load_candles(pg_session, EXCHANGE, SYMBOL, TIMEFRAME)),
        Decimal(0),
    )
    assert total == Decimal("1.0"), "ten times 0.1 must be exactly 1"


# --- constraints enforced by the server ----------------------------------


def test_the_server_rejects_a_duplicate_interval(pg_session: Session) -> None:
    """Bypassing the ORM's conflict handling: the constraint itself must hold."""
    repository.store_candles(pg_session, EXCHANGE, [candle()])
    pg_session.commit()

    with pytest.raises((IntegrityError, DBAPIError)):
        pg_session.execute(
            text(
                "INSERT INTO ohlcv_candles (exchange, symbol, timeframe, open_time, "
                "close_time, open, high, low, close, volume, source, exchange_time, "
                "retrieved_at) VALUES (:e, :s, :t, :ot, :ct, 1, 1, 1, 1, 1, 'ccxt', "
                ":ot, now())"
            ),
            {
                "e": EXCHANGE,
                "s": SYMBOL,
                "t": TIMEFRAME,
                "ot": OPEN_TIME,
                "ct": OPEN_TIME + timedelta(hours=1),
            },
        )
        pg_session.commit()
    pg_session.rollback()


@pytest.mark.parametrize(
    ("open_", "high", "low", "close", "volume"),
    [
        ("100", "90", "95", "100", "1"),   # high below low
        ("100", "99", "90", "95", "1"),    # high below open
        ("100", "110", "101", "105", "1"), # low above open
        ("100", "110", "90", "105", "-1"), # negative volume
    ],
)
def test_the_server_rejects_inconsistent_candles(
    pg_session: Session, open_: str, high: str, low: str, close: str, volume: str
) -> None:
    """The CHECK constraints must hold for any writer, ORM or not."""
    with pytest.raises((IntegrityError, DBAPIError)):
        pg_session.execute(
            text(
                "INSERT INTO ohlcv_candles (exchange, symbol, timeframe, open_time, "
                "close_time, open, high, low, close, volume, source, exchange_time, "
                "retrieved_at) VALUES (:e, :s, :t, :ot, :ct, :o, :h, :l, :c, :v, "
                "'ccxt', :ot, now())"
            ),
            {
                "e": EXCHANGE, "s": SYMBOL, "t": TIMEFRAME,
                "ot": OPEN_TIME, "ct": OPEN_TIME + timedelta(hours=1),
                "o": Decimal(open_), "h": Decimal(high), "l": Decimal(low),
                "c": Decimal(close), "v": Decimal(volume),
            },
        )
        pg_session.commit()
    pg_session.rollback()


def test_the_server_rejects_a_close_time_before_the_open(pg_session: Session) -> None:
    with pytest.raises((IntegrityError, DBAPIError)):
        pg_session.execute(
            text(
                "INSERT INTO ohlcv_candles (exchange, symbol, timeframe, open_time, "
                "close_time, open, high, low, close, volume, source, exchange_time, "
                "retrieved_at) VALUES (:e, :s, :t, :ot, :ct, 1, 1, 1, 1, 1, 'ccxt', "
                ":ot, now())"
            ),
            {
                "e": EXCHANGE, "s": SYMBOL, "t": TIMEFRAME,
                "ot": OPEN_TIME, "ct": OPEN_TIME - timedelta(hours=1),
            },
        )
        pg_session.commit()
    pg_session.rollback()


# --- JSONB and timestamptz -----------------------------------------------


def test_market_metadata_round_trips_through_jsonb(pg_session: Session) -> None:
    snapshot = {
        "precision": {"price": 2, "amount": 6},
        "limits": {"amount": {"min": 0.0001}},
        "nested": {"list": [1, 2, {"deep": True}]},
    }
    repository.upsert_market(
        pg_session,
        MarketInfo(
            exchange=EXCHANGE, symbol=SYMBOL, base="BTC", quote="USDT",
            market_type="spot", active=True, raw=snapshot,
        ),
    )
    pg_session.commit()
    pg_session.expire_all()

    stored = pg_session.execute(select(Market)).scalar_one()
    assert stored.metadata_snapshot == snapshot


def test_metadata_is_queryable_as_jsonb(pg_session: Session) -> None:
    repository.upsert_market(
        pg_session,
        MarketInfo(
            exchange=EXCHANGE, symbol=SYMBOL, base="BTC", quote="USDT",
            market_type="spot", active=True, raw={"precision": {"price": 2}},
        ),
    )
    pg_session.commit()

    found = pg_session.execute(
        text(
            "SELECT symbol FROM markets "
            "WHERE metadata_snapshot @> '{\"precision\": {\"price\": 2}}'::jsonb"
        )
    ).scalar_one()
    assert found == SYMBOL


def test_candle_timestamps_are_timestamptz(pg_session: Session) -> None:
    istanbul_offset = timedelta(hours=3)
    local_time = (OPEN_TIME - istanbul_offset).replace(tzinfo=UTC) + istanbul_offset
    repository.store_candles(pg_session, EXCHANGE, [candle(local_time)])
    pg_session.commit()
    pg_session.expire_all()

    stored = pg_session.execute(select(OhlcvCandle)).scalar_one()
    assert stored.open_time.tzinfo is not None
    assert stored.open_time.utcoffset() == timedelta(0)
    assert stored.open_time == OPEN_TIME


# --- issues and runs persist ---------------------------------------------


def test_quality_issues_persist_with_their_context(pg_session: Session) -> None:
    from app.collectors.validation import QualityIssue

    run = repository.start_run(
        pg_session, EXCHANGE, SYMBOL, TIMEFRAME, requested_since=OPEN_TIME
    )
    repository.record_issues(
        pg_session, EXCHANGE, SYMBOL, TIMEFRAME,
        [
            QualityIssue(
                DataQualityKind.MISSING_INTERVAL,
                DataQualitySeverity.WARNING,
                "no candle for 2026-01-01T22:00:00+00:00",
                OPEN_TIME - timedelta(hours=1),
                {"symbol": SYMBOL, "missing_total": 1},
            )
        ],
        run_id=run.id,
    )
    pg_session.commit()

    issue = pg_session.execute(
        text("SELECT kind, severity, context FROM data_quality_issues")
    ).one()
    assert issue[0] == "missing_interval"
    assert issue[1] == "warning"
    assert issue[2] == {"symbol": SYMBOL, "missing_total": 1}


def test_a_candle_references_the_run_that_produced_it(pg_session: Session) -> None:
    run = repository.start_run(pg_session, EXCHANGE, SYMBOL, TIMEFRAME, requested_since=None)
    repository.store_candles(pg_session, EXCHANGE, [candle()], run_id=run.id)
    pg_session.commit()
    pg_session.expire_all()

    stored = pg_session.execute(select(OhlcvCandle)).scalar_one()
    assert stored.collection_run_id == run.id


# --- durability -----------------------------------------------------------


def test_candles_survive_engine_disposal(pg_schema: Engine) -> None:
    factory = sessionmaker(bind=pg_schema)
    with factory() as session:
        repository.store_candles(session, EXCHANGE, [candle()])
        session.commit()

    pg_schema.dispose()

    with factory() as session:
        stored = session.execute(select(OhlcvCandle)).scalar_one()
        assert stored.open == Decimal("100")


# --- P2F-01: signed zero, on the server that has a real NUMERIC ----------
#
# SQLite rejected a ``Decimal("-0")`` volume because of its text encoding
# while PostgreSQL accepted it, so the two engines disagreed about the same
# valid candle. These tests hold the PostgreSQL half of that agreement: the
# server stores the canonical zero, its own comparisons agree with SQLite's,
# and the collection service completes the run here too.


def test_p2f_01_a_signed_zero_volume_is_stored_as_numeric_zero(pg_session: Session) -> None:
    repository.store_candles(pg_session, EXCHANGE, [candle(volume=Decimal("-0"))])
    pg_session.commit()
    pg_session.expire_all()

    stored = pg_session.execute(select(OhlcvCandle)).scalar_one()
    assert stored.volume == Decimal("0")
    assert stored.volume.as_tuple().sign == 0
    # The server's own rendering, not SQLAlchemy's: no minus sign survives.
    rendered = pg_session.execute(text("SELECT volume::text FROM ohlcv_candles")).scalar_one()
    assert not rendered.startswith("-")


def test_p2f_01_signed_and_unsigned_zero_compare_identically_on_the_server(
    pg_session: Session,
) -> None:
    repository.store_candles(
        pg_session,
        EXCHANGE,
        [
            candle(OPEN_TIME, volume=Decimal("-0")),
            candle(OPEN_TIME - timedelta(hours=1), volume=Decimal("0")),
            candle(OPEN_TIME - timedelta(hours=2), volume=Decimal("0.000000000000000000")),
        ],
    )
    pg_session.commit()

    equal_to_zero = pg_session.execute(
        select(OhlcvCandle).where(OhlcvCandle.volume == Decimal("0"))
    ).scalars().all()
    non_negative = pg_session.execute(
        select(OhlcvCandle).where(OhlcvCandle.volume >= Decimal("0"))
    ).scalars().all()
    below_zero = pg_session.execute(
        select(OhlcvCandle).where(OhlcvCandle.volume < Decimal("0"))
    ).scalars().all()

    assert (len(equal_to_zero), len(non_negative), len(below_zero)) == (3, 3, 0)


def test_p2f_01_a_negative_non_zero_volume_is_still_refused(pg_session: Session) -> None:
    """Canonicalising the sign of a zero must not open the door to -1."""
    with pytest.raises(Exception, match="negative value"):
        repository.store_candles(pg_session, EXCHANGE, [candle(volume=Decimal("-1"))])
        pg_session.flush()
    pg_session.rollback()


def test_p2f_01_the_collection_service_stores_a_zero_volume_candle(
    pg_session: Session,
) -> None:
    """The same end-to-end path the SQLite suite asserts, on PostgreSQL."""
    from app.collectors.service import collect_series
    from app.collectors.timeframes import to_milliseconds
    from app.config import Settings
    from app.database.models import CollectionStatus

    start = OPEN_TIME - timedelta(hours=2)
    page = [
        [to_milliseconds(start + timedelta(hours=i)), 100.0, 110.0, 90.0, 105.0, "-0"]
        for i in range(3)
    ]

    class ScriptedExchange:
        id = EXCHANGE

        def __init__(self) -> None:
            self._pages = [page]

        def fetch_ohlcv_page(self, symbol, timeframe, since_ms, limit):  # noqa: ANN001
            return self._pages.pop(0) if self._pages else []

        def validate_series(self, symbol: str, timeframe: str) -> None:
            return None

        def describe_market(self, symbol: str) -> MarketInfo:
            return MarketInfo(
                exchange=self.id, symbol=symbol, base="BTC", quote="USDT",
                market_type="spot", active=True, raw={},
            )

    outcome = collect_series(
        pg_session,
        ScriptedExchange(),
        SYMBOL,
        TIMEFRAME,
        settings=Settings(
            _env_file=None,
            market_symbols=(SYMBOL,),
            market_timeframes=(TIMEFRAME,),
            ohlcv_page_limit=3,
            ohlcv_max_pages=10,
        ),
        now=OPEN_TIME + timedelta(hours=1, minutes=30),
    )
    pg_session.commit()

    assert outcome.status is CollectionStatus.SUCCEEDED
    assert (outcome.fetched, outcome.stored, outcome.rejected) == (3, 3, 0)
    zeros = pg_session.execute(
        select(OhlcvCandle).where(OhlcvCandle.volume == Decimal("0"))
    ).scalars().all()
    assert len(zeros) == 3
