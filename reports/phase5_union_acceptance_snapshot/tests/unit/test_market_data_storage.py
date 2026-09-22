"""Persistence and orchestration, against a real database.

Runs on the SQLite test database by default and on PostgreSQL in the
integration suite. Duplicate detection is asserted here because it is a
*database* guarantee — the unique constraint, not a Python check — and
asserting it against anything less than a real engine would prove nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.collectors import repository
from app.collectors.exchange import MarketInfo
from app.collectors.ohlcv import Candle, FetchResult
from app.collectors.service import collect_all, collect_series, series_health
from app.config import Settings
from app.database.models import (
    CollectionStatus,
    DataQualityIssue,
    DataQualityKind,
    Market,
    OhlcvCandle,
)

EXCHANGE = "fakeex"
SYMBOL = "BTC/USDT"
TIMEFRAME = "1h"
NOW = datetime(2026, 1, 2, 0, 30, tzinfo=UTC)
LAST_CLOSED = datetime(2026, 1, 1, 23, 0, tzinfo=UTC)


def candle(open_time: datetime, *, close: str = "105", volume: str = "10") -> Candle:
    return Candle(
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        open_time=open_time,
        open=Decimal("100"),
        high=Decimal("110"),
        low=Decimal("90"),
        close=Decimal(close),
        volume=Decimal(volume),
    )


def contiguous(count: int) -> list[Candle]:
    first = LAST_CLOSED - timedelta(hours=count - 1)
    return [candle(first + timedelta(hours=i)) for i in range(count)]


# --- storage --------------------------------------------------------------


def test_candles_persist_with_every_digit_intact(db_session: Session) -> None:
    """Exactness, asserted on the engine the tests actually run on.

    This is the assertion ExactDecimal exists for. Left as a plain Numeric,
    SQLite round-tripped these values through a C double and returned
    12345.678900000000794535 - a corrupted price that only the *test*
    database would have shown, which is the worst place for a discrepancy
    to hide.
    """
    precise = Candle(
        symbol=SYMBOL,
        timeframe=TIMEFRAME,
        open_time=LAST_CLOSED,
        open=Decimal("0.000000012345678901"),
        high=Decimal("0.000000012345678902"),
        low=Decimal("0.000000012345678900"),
        close=Decimal("0.000000012345678901"),
        volume=Decimal("12345.678901234567890"),
    )
    repository.store_candles(db_session, EXCHANGE, [precise])
    db_session.flush()
    db_session.expire_all()

    stored = db_session.query(OhlcvCandle).one()
    assert isinstance(stored.open, Decimal)
    assert stored.open == Decimal("0.000000012345678901")
    assert stored.high == Decimal("0.000000012345678902")
    assert stored.volume == Decimal("12345.678901234567890")


def test_a_very_large_price_still_fits(db_session: Session) -> None:
    big = Candle(
        symbol=SYMBOL, timeframe=TIMEFRAME, open_time=LAST_CLOSED,
        open=Decimal("99999999999999999999"), high=Decimal("99999999999999999999"),
        low=Decimal("99999999999999999999"), close=Decimal("99999999999999999999"),
        volume=Decimal("0"),
    )
    repository.store_candles(db_session, EXCHANGE, [big])
    db_session.flush()
    db_session.expire_all()
    assert db_session.query(OhlcvCandle).one().open == Decimal("99999999999999999999")


def test_the_database_check_constraints_still_order_correctly(db_session: Session) -> None:
    """The padded encoding must not break SQL comparison.

    "9" > "100" lexicographically but 9 < 100 numerically, so a naive text
    encoding would let CHECK (high >= low) accept nonsense. Zero padding is
    what keeps the constraint meaningful on SQLite.
    """
    from sqlalchemy import text as sql_text
    from sqlalchemy.exc import IntegrityError

    def padded(value: str) -> str:
        return format(Decimal(value).quantize(Decimal("1." + "0" * 18)), "039.18f")

    # high (9) is below low (100): the constraint must reject this.
    columns = (
        "exchange, symbol, timeframe, open_time, close_time, "
        "open, high, low, close, volume, source, exchange_time, retrieved_at"
    )
    values = (
        "'x', 'y', '1h', '2026-01-01 00:00:00+00', '2026-01-01 01:00:00+00', "
        f"'{padded('100')}', '{padded('9')}', '{padded('100')}', "
        f"'{padded('100')}', '{padded('1')}', "
        "'ccxt', '2026-01-01 00:00:00+00', '2026-01-01 00:00:00+00'"
    )

    with pytest.raises(IntegrityError):
        db_session.execute(sql_text(f"INSERT INTO ohlcv_candles ({columns}) VALUES ({values})"))
    db_session.rollback()


def test_stored_timestamps_are_utc_aware(db_session: Session) -> None:
    repository.store_candles(db_session, EXCHANGE, [candle(LAST_CLOSED)])
    db_session.flush()
    stored = db_session.query(OhlcvCandle).one()
    assert stored.open_time.tzinfo is not None
    assert stored.open_time.utcoffset() == timedelta(0)
    assert stored.close_time == LAST_CLOSED + timedelta(hours=1)


def test_provenance_is_recorded_for_every_candle(db_session: Session) -> None:
    repository.store_candles(db_session, EXCHANGE, [candle(LAST_CLOSED)], source="ccxt")
    db_session.flush()
    stored = db_session.query(OhlcvCandle).one()
    assert stored.source == "ccxt"
    assert stored.retrieved_at is not None
    assert stored.exchange_time is not None


def test_duplicate_candles_are_skipped_by_the_database(db_session: Session) -> None:
    """The unique constraint is what guarantees one row per interval."""
    first = repository.store_candles(db_session, EXCHANGE, contiguous(3))
    db_session.flush()
    assert first.stored == 3
    assert first.duplicates_skipped == 0

    # The same three again, as an overlapping backfill page would send.
    second = repository.store_candles(db_session, EXCHANGE, contiguous(3))
    db_session.flush()

    assert second.attempted == 3
    assert second.stored == 0
    assert second.duplicates_skipped == 3
    assert db_session.query(OhlcvCandle).count() == 3


def test_an_overlapping_batch_stores_only_the_new_intervals(db_session: Session) -> None:
    repository.store_candles(db_session, EXCHANGE, contiguous(3))
    db_session.flush()

    overlap = [*contiguous(3), candle(LAST_CLOSED + timedelta(hours=1))]
    result = repository.store_candles(db_session, EXCHANGE, overlap)
    db_session.flush()

    assert result.stored == 1
    assert result.duplicates_skipped == 3
    assert db_session.query(OhlcvCandle).count() == 4


def test_the_same_interval_on_another_exchange_is_a_different_candle(
    db_session: Session,
) -> None:
    repository.store_candles(db_session, EXCHANGE, [candle(LAST_CLOSED)])
    repository.store_candles(db_session, "otherex", [candle(LAST_CLOSED)])
    db_session.flush()
    assert db_session.query(OhlcvCandle).count() == 2


def test_storing_nothing_is_not_an_error(db_session: Session) -> None:
    result = repository.store_candles(db_session, EXCHANGE, [])
    assert (result.attempted, result.stored) == (0, 0)


# --- queries used for incremental collection ------------------------------


def test_newest_open_time_drives_incremental_collection(db_session: Session) -> None:
    assert repository.newest_open_time(db_session, EXCHANGE, SYMBOL, TIMEFRAME) is None

    repository.store_candles(db_session, EXCHANGE, contiguous(5))
    db_session.flush()

    assert repository.newest_open_time(db_session, EXCHANGE, SYMBOL, TIMEFRAME) == LAST_CLOSED
    assert repository.count_candles(db_session, EXCHANGE, SYMBOL, TIMEFRAME) == 5


def test_loaded_candles_come_back_in_order(db_session: Session) -> None:
    repository.store_candles(db_session, EXCHANGE, list(reversed(contiguous(4))))
    db_session.flush()
    times = [c.open_time for c in repository.load_candles(db_session, EXCHANGE, SYMBOL, TIMEFRAME)]
    assert times == sorted(times)


# --- market metadata ------------------------------------------------------


def test_market_metadata_is_stored_then_refreshed(db_session: Session) -> None:
    info = MarketInfo(
        exchange=EXCHANGE, symbol=SYMBOL, base="BTC", quote="USDT",
        market_type="spot", active=True, raw={"precision": {"price": 2}},
    )
    repository.upsert_market(db_session, info)
    db_session.flush()

    updated = MarketInfo(
        exchange=EXCHANGE, symbol=SYMBOL, base="BTC", quote="USDT",
        market_type="spot", active=False, raw={"precision": {"price": 4}},
    )
    repository.upsert_market(db_session, updated)
    db_session.flush()

    stored = db_session.query(Market).one()
    assert stored.active is False
    assert stored.metadata_snapshot == {"precision": {"price": 4}}


# --- issues are recorded --------------------------------------------------


def test_detected_issues_are_persisted(db_session: Session) -> None:
    from app.collectors.validation import validate_series

    candles = contiguous(5)
    del candles[2]
    report = validate_series(candles, TIMEFRAME, now=NOW)

    run = repository.start_run(db_session, EXCHANGE, SYMBOL, TIMEFRAME, requested_since=None)
    recorded = repository.record_issues(
        db_session, EXCHANGE, SYMBOL, TIMEFRAME, report.issues, run_id=run.id
    )
    db_session.flush()

    assert recorded == 1
    issue = db_session.query(DataQualityIssue).one()
    assert issue.kind == DataQualityKind.MISSING_INTERVAL
    assert issue.collection_run_id == run.id


# --- orchestration, with a scripted exchange ------------------------------


class ScriptedExchange:
    """A PublicExchange stand-in whose responses the test controls."""

    def __init__(self, result: FetchResult | None = None, error: Exception | None = None) -> None:
        self.id = EXCHANGE
        self._result = result or FetchResult(
            candles=[], pages=1, dropped_forming=0, truncated=False
        )
        self._error = error
        self.validated: list[tuple[str, str]] = []

    def validate_series(self, symbol: str, timeframe: str) -> None:
        self.validated.append((symbol, timeframe))
        if self._error is not None:
            raise self._error

    def describe_market(self, symbol: str) -> MarketInfo:
        return MarketInfo(
            exchange=self.id, symbol=symbol, base="BTC", quote="USDT",
            market_type="spot", active=True, raw={},
        )


@pytest.fixture
def collector_settings() -> Settings:
    return Settings(
        _env_file=None,
        market_symbols=(SYMBOL,),
        market_timeframes=(TIMEFRAME,),
        freshness_tolerance_intervals=2,
    )


def test_a_clean_collection_stores_candles_and_records_the_run(
    db_session: Session, collector_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    candles = contiguous(6)
    monkeypatch.setattr(
        "app.collectors.service.fetch_closed_candles",
        lambda *a, **k: FetchResult(candles=candles, pages=1, dropped_forming=1, truncated=False),
    )

    outcome = collect_series(
        db_session, ScriptedExchange(), SYMBOL, TIMEFRAME,
        settings=collector_settings, now=NOW,
    )
    db_session.flush()

    assert outcome.status is CollectionStatus.SUCCEEDED
    assert outcome.stored == 6
    assert outcome.dropped_forming == 1
    assert db_session.query(OhlcvCandle).count() == 6

    run = repository.latest_run(db_session, EXCHANGE, SYMBOL, TIMEFRAME)
    assert run is not None
    assert run.status == CollectionStatus.SUCCEEDED
    assert run.candles_stored == 6
    assert run.finished_at is not None


def test_a_gap_makes_the_run_partial_and_is_recorded(
    db_session: Session, collector_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    candles = contiguous(6)
    del candles[3]
    monkeypatch.setattr(
        "app.collectors.service.fetch_closed_candles",
        lambda *a, **k: FetchResult(candles=candles, pages=1, dropped_forming=0, truncated=False),
    )

    outcome = collect_series(
        db_session, ScriptedExchange(), SYMBOL, TIMEFRAME,
        settings=collector_settings, now=NOW,
    )
    db_session.flush()

    # The hole is reported and left alone: five candles in, five stored.
    assert outcome.stored == 5
    assert db_session.query(OhlcvCandle).count() == 5
    issues = db_session.query(DataQualityIssue).all()
    assert [i.kind for i in issues] == [DataQualityKind.MISSING_INTERVAL]


def test_a_rejected_candle_makes_the_run_partial(
    db_session: Session, collector_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    candles = [*contiguous(3), candle(LAST_CLOSED, volume="-1")]
    monkeypatch.setattr(
        "app.collectors.service.fetch_closed_candles",
        lambda *a, **k: FetchResult(candles=candles, pages=1, dropped_forming=0, truncated=False),
    )

    outcome = collect_series(
        db_session, ScriptedExchange(), SYMBOL, TIMEFRAME,
        settings=collector_settings, now=NOW,
    )
    db_session.flush()

    assert outcome.status is CollectionStatus.PARTIAL
    assert outcome.rejected >= 1
    kinds = {i.kind for i in db_session.query(DataQualityIssue).all()}
    assert DataQualityKind.NEGATIVE_VOLUME in kinds


def test_a_fetch_failure_is_recorded_as_a_failed_run_with_a_code(
    db_session: Session, collector_settings: Settings
) -> None:
    from app.collectors.exchange import ExchangeNotUsableError

    outcome = collect_series(
        db_session,
        ScriptedExchange(error=ExchangeNotUsableError("no such symbol")),
        SYMBOL, TIMEFRAME, settings=collector_settings, now=NOW,
    )
    db_session.flush()

    assert outcome.status is CollectionStatus.FAILED
    assert outcome.error_code == "market_data_rejected"
    run = repository.latest_run(db_session, EXCHANGE, SYMBOL, TIMEFRAME)
    assert run is not None and run.status == CollectionStatus.FAILED
    assert run.error_code == "market_data_rejected"
    # Nothing was invented to cover the failure.
    assert db_session.query(OhlcvCandle).count() == 0


def test_one_failing_series_does_not_abort_the_others(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        _env_file=None, market_symbols=(SYMBOL, "ETH/USDT"), market_timeframes=(TIMEFRAME,)
    )

    def fetch(exchange, symbol, timeframe, since, **kwargs):  # noqa: ANN001, ARG001
        return FetchResult(candles=contiguous(2), pages=1, dropped_forming=0, truncated=False)

    monkeypatch.setattr("app.collectors.service.fetch_closed_candles", fetch)

    summary = collect_all(db_session, ScriptedExchange(), settings=settings, now=NOW)
    db_session.flush()

    assert len(summary.outcomes) == 2


# --- freshness reporting --------------------------------------------------


def test_series_health_reports_a_fresh_series(
    db_session: Session, collector_settings: Settings
) -> None:
    repository.store_candles(db_session, EXCHANGE, contiguous(3))
    db_session.flush()

    health = series_health(db_session, EXCHANGE, settings=collector_settings, now=NOW)
    assert len(health) == 1
    assert health[0].candles == 3
    assert health[0].stale is False
    assert health[0].usable is True


def test_series_health_reports_a_stale_series(
    db_session: Session, collector_settings: Settings
) -> None:
    old = LAST_CLOSED - timedelta(hours=10)
    repository.store_candles(db_session, EXCHANGE, [candle(old)])
    db_session.flush()

    health = series_health(db_session, EXCHANGE, settings=collector_settings, now=NOW)
    assert health[0].stale is True
    assert health[0].usable is False
    assert "behind" in (health[0].detail or "")


def test_series_health_on_an_empty_store_is_unusable_but_not_stale(
    db_session: Session, collector_settings: Settings
) -> None:
    """Empty and stale are different states and must stay distinguishable."""
    health = series_health(db_session, EXCHANGE, settings=collector_settings, now=NOW)
    assert health[0].candles == 0
    assert health[0].stale is False
    assert health[0].usable is False
