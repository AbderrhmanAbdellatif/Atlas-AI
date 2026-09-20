"""Regressions for the nine Phase 2 findings, P2-01 through P2-09.

One test (or group) per defect, named after it, so a future failure points
straight at the original report entry. End-to-end cases assert the whole
chain — fetch, validate, persist, CollectionRun completion — because several
of these defects were invisible to any single layer's tests.

`P2-01` and `P2-08` are PostgreSQL-specific (an unreliable driver rowcount
and a write race) and are asserted in
`tests/integration/test_market_data_postgres.py`; SQLite cannot establish
either.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.collectors import repository
from app.collectors.exchange import MarketInfo, PublicExchange
from app.collectors.ohlcv import (
    Candle,
    FetchResult,
    MalformedRow,
    RowParseError,
    fetch_closed_candles,
)
from app.collectors.service import collect_all, collect_series
from app.collectors.timeframes import floor_to_timeframe, is_aligned, to_milliseconds
from app.config import Settings
from app.database.base import ExactDecimal
from app.database.models import (
    CollectionRun,
    CollectionStatus,
    DataQualityIssue,
    DataQualityKind,
    OhlcvCandle,
)

EXCHANGE = "fakeex"
SYMBOL = "BTC/USDT"
TIMEFRAME = "1h"
NOW = datetime(2026, 1, 2, 0, 30, tzinfo=UTC)
LAST_CLOSED = datetime(2026, 1, 1, 23, 0, tzinfo=UTC)


def candle(open_time: datetime, close: str = "105") -> Candle:
    return Candle(
        symbol=SYMBOL, timeframe=TIMEFRAME, open_time=open_time,
        open=Decimal("100"), high=Decimal("110"), low=Decimal("90"),
        close=Decimal(close), volume=Decimal("10"),
    )


def row(open_time: datetime, close: float = 105.0) -> list[object]:
    return [to_milliseconds(open_time), 100.0, 110.0, 90.0, close, 10.0]


class ScriptedClient:
    def __init__(self, pages: list[list[list[object]]]) -> None:
        self.pages = list(pages)
        self.calls: list[int | None] = []

    def fetch_ohlcv(self, symbol, timeframe, since=None, limit=None):  # noqa: ANN001
        self.calls.append(since)
        return self.pages.pop(0) if self.pages else []


class ScriptedExchange:
    """A PublicExchange stand-in the tests drive."""

    def __init__(self, pages: list[list[list[object]]] | None = None) -> None:
        self.id = EXCHANGE
        self._client = ScriptedClient(pages or [])

    def fetch_ohlcv_page(self, symbol, timeframe, since_ms, limit):  # noqa: ANN001
        return self._client.fetch_ohlcv(symbol, timeframe, since_ms, limit)

    def validate_series(self, symbol: str, timeframe: str) -> None:
        return None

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
        ohlcv_page_limit=3,
        ohlcv_max_pages=10,
    )


def run_collect(
    session: Session, pages: list[list[list[object]]], settings: Settings
) -> tuple[object, list[DataQualityIssue], list[CollectionRun]]:
    """Collect end to end and return the outcome plus what was persisted."""
    outcome = collect_series(
        session, ScriptedExchange(pages), SYMBOL, TIMEFRAME, settings=settings, now=NOW
    )
    session.expire_all()
    return (
        outcome,
        session.query(DataQualityIssue).all(),
        session.query(CollectionRun).all(),
    )


# --- P2-03: a short page is not the end of history -----------------------


def test_p2_03_short_page_does_not_truncate_available_history(
    db_session: Session, collector_settings: Settings
) -> None:
    start = LAST_CLOSED - timedelta(hours=2)
    pages = [[row(start), row(start + timedelta(hours=1))], [row(start + timedelta(hours=2))]]

    outcome, _, _ = run_collect(db_session, pages, collector_settings)

    stored = [c.open_time for c in db_session.query(OhlcvCandle).order_by(OhlcvCandle.open_time)]
    assert stored == [start + timedelta(hours=h) for h in range(3)]
    assert outcome.stored == 3


def test_p2_03_truncation_is_reported_when_it_really_happens(
    db_session: Session
) -> None:
    """The page limit is a real truncation and must say so."""
    settings = Settings(
        _env_file=None, market_symbols=(SYMBOL,), market_timeframes=(TIMEFRAME,),
        ohlcv_page_limit=2, ohlcv_max_pages=2,
    )
    start = LAST_CLOSED - timedelta(hours=20)
    pages = [[row(start + timedelta(hours=i * 2 + j)) for j in range(2)] for i in range(5)]

    result = fetch_closed_candles(
        ScriptedExchange(pages), SYMBOL, TIMEFRAME, start, now=NOW, settings=settings
    )
    assert result.truncated is True


# --- P2-04: source duplicates and order reach validation -----------------


def test_p2_04_conflicting_duplicate_is_recorded_and_the_interval_dropped(
    db_session: Session, collector_settings: Settings
) -> None:
    """Two values claim one interval; neither may be chosen arbitrarily."""
    start = LAST_CLOSED - timedelta(hours=2)
    # Both closes sit inside [low, high] so the rows are individually valid:
    # the only thing wrong is that two of them claim the same interval.
    pages = [[row(start, 105.0), row(start, 106.0), row(start + timedelta(hours=1))]]

    _, issues, _ = run_collect(db_session, pages, collector_settings)

    assert any(i.kind == DataQualityKind.DUPLICATE_CANDLE for i in issues)
    at_conflict = (
        db_session.query(OhlcvCandle).filter(OhlcvCandle.open_time == start).count()
    )
    assert at_conflict == 0, "an arbitrary winner must not be stored"


def test_p2_04_identical_duplicate_is_a_warning_and_stored_once(
    db_session: Session, collector_settings: Settings
) -> None:
    start = LAST_CLOSED - timedelta(hours=1)
    pages = [[row(start), row(start), row(start + timedelta(hours=1))]]

    _, issues, _ = run_collect(db_session, pages, collector_settings)

    assert any(i.kind == DataQualityKind.DUPLICATE_CANDLE for i in issues)
    assert db_session.query(OhlcvCandle).filter(OhlcvCandle.open_time == start).count() == 1


def test_p2_04_out_of_order_source_is_recorded(
    db_session: Session, collector_settings: Settings
) -> None:
    """Sorting inside the fetch hid this; order is judged before sorting."""
    start = LAST_CLOSED - timedelta(hours=2)
    pages = [[row(start + timedelta(hours=1)), row(start), row(start + timedelta(hours=2))]]

    _, issues, _ = run_collect(db_session, pages, collector_settings)

    assert any(i.kind == DataQualityKind.OUT_OF_ORDER for i in issues)
    stored = [c.open_time for c in db_session.query(OhlcvCandle).order_by(OhlcvCandle.open_time)]
    assert stored == sorted(stored), "storage is still chronological"


# --- P2-05: the documented status policy ---------------------------------


def test_p2_05_a_gap_makes_the_run_partial(
    db_session: Session, collector_settings: Settings
) -> None:
    start = LAST_CLOSED - timedelta(hours=2)
    pages = [[row(start), row(start + timedelta(hours=2))]]

    outcome, issues, runs = run_collect(db_session, pages, collector_settings)

    assert any(i.kind == DataQualityKind.MISSING_INTERVAL for i in issues)
    assert outcome.status is CollectionStatus.PARTIAL
    assert [r.status for r in runs] == [CollectionStatus.PARTIAL]
    # The hole stays a hole.
    assert db_session.query(OhlcvCandle).count() == 2


def test_p2_05_a_clean_series_is_still_reported_clean(
    db_session: Session, collector_settings: Settings
) -> None:
    """The policy must not collapse into 'everything is PARTIAL'."""
    start = LAST_CLOSED - timedelta(hours=2)
    pages = [[row(start), row(start + timedelta(hours=1)), row(start + timedelta(hours=2))]]

    outcome, issues, runs = run_collect(db_session, pages, collector_settings)

    assert issues == []
    assert outcome.status is CollectionStatus.SUCCEEDED
    assert [r.status for r in runs] == [CollectionStatus.SUCCEEDED]


# --- P2-06: malformed rows and durable terminal status -------------------


@pytest.mark.parametrize(
    "bad",
    [
        [None, 100.0, 110.0, 90.0, 105.0, 10.0],
        [to_milliseconds(LAST_CLOSED - timedelta(hours=1)), "bad", 110.0, 90.0, 105.0, 10.0],
        [to_milliseconds(LAST_CLOSED - timedelta(hours=1))],
    ],
)
def test_p2_06_a_malformed_row_is_recorded_and_the_run_terminates(
    db_session: Session, collector_settings: Settings, bad: list[object]
) -> None:
    """The bad row must not escape, and the rest of the page must survive."""
    pages = [[bad, row(LAST_CLOSED)]]

    outcome, issues, runs = run_collect(db_session, pages, collector_settings)

    assert any(i.kind == DataQualityKind.MALFORMED_ROW for i in issues)
    assert outcome.status is CollectionStatus.PARTIAL
    assert runs and all(r.finished_at is not None for r in runs), "run must terminate"
    assert all(r.status != CollectionStatus.SUCCEEDED for r in runs)
    # The good row still landed.
    assert db_session.query(OhlcvCandle).count() == 1


def test_p2_06_the_recorded_issue_does_not_quote_the_source_row(
    db_session: Session, collector_settings: Settings
) -> None:
    bad = [to_milliseconds(LAST_CLOSED), "sentinel-payload", 1.0, 1.0, 1.0, 1.0]

    _, issues, _ = run_collect(db_session, [[bad]], collector_settings)

    assert issues
    assert all("sentinel-payload" not in i.detail for i in issues)


def test_p2_06_an_unexpected_failure_still_terminates_the_run(
    db_session: Session, collector_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever breaks, the attempt must not be left saying 'started'."""

    def explode(*args: object, **kwargs: object) -> None:
        raise RuntimeError("unexpected")

    monkeypatch.setattr("app.collectors.service.validate_series", explode)

    outcome = collect_series(
        db_session, ScriptedExchange([[row(LAST_CLOSED)]]), SYMBOL, TIMEFRAME,
        settings=collector_settings, now=NOW,
    )

    assert outcome.status is CollectionStatus.FAILED
    assert outcome.error_code == "market_data_invalid"
    runs = db_session.query(CollectionRun).all()
    assert runs, "the failed attempt must be recorded"
    terminal = [r for r in runs if r.status == CollectionStatus.FAILED]
    assert terminal and all(r.finished_at is not None for r in terminal)


def test_p2_06_one_failing_series_does_not_abort_the_others(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        _env_file=None, market_symbols=(SYMBOL, "ETH/USDT"), market_timeframes=(TIMEFRAME,)
    )
    calls: list[str] = []

    def sometimes_explode(session, exchange, symbol, timeframe, **kwargs):  # noqa: ANN001
        calls.append(symbol)
        if symbol == SYMBOL:
            raise RuntimeError("series blew up")
        from app.collectors.service import SeriesOutcome

        return SeriesOutcome(
            exchange=EXCHANGE, symbol=symbol, timeframe=timeframe,
            status=CollectionStatus.SUCCEEDED,
        )

    monkeypatch.setattr("app.collectors.service.collect_series", sometimes_explode)

    summary = collect_all(db_session, ScriptedExchange(), settings=settings, now=NOW)

    assert calls == [SYMBOL, "ETH/USDT"], "the second series must still be attempted"
    assert len(summary.outcomes) == 2
    assert len(summary.failed) == 1


# --- P2-07: one decimal domain, both engines -----------------------------


@pytest.mark.parametrize(
    "value",
    ["NaN", "-NaN", "sNaN", "Infinity", "-Infinity", "1.0000000000000000005", "-1", "1e30"],
)
def test_p2_07_values_outside_the_declared_domain_are_rejected(value: str) -> None:
    with pytest.raises(ValueError):
        ExactDecimal.validate(Decimal(value))


@pytest.mark.parametrize(
    "value",
    ["0", "0.000000000000000001", "1", "12345.6789", "99999999999999999999",
     "1.234567890123456789"],
)
def test_p2_07_values_inside_the_domain_are_accepted_unchanged(value: str) -> None:
    assert ExactDecimal.validate(Decimal(value)) == Decimal(value)


def test_p2_07_excess_scale_is_rejected_not_silently_rounded(db_session: Session) -> None:
    """Rounding would make the stored value disagree with the source."""
    too_precise = Candle(
        symbol=SYMBOL, timeframe=TIMEFRAME, open_time=LAST_CLOSED,
        open=Decimal("1.0000000000000000005"), high=Decimal("2"), low=Decimal("1"),
        close=Decimal("1.5"), volume=Decimal("1"),
    )
    with pytest.raises(Exception, match="fractional digits"):
        repository.store_candles(db_session, EXCHANGE, [too_precise])
        db_session.flush()
    db_session.rollback()


# --- P2-09: the public surface excludes trading --------------------------


def test_p2_09_the_wrapper_does_not_expose_order_placement() -> None:
    exchange = PublicExchange.create(Settings(_env_file=None))
    try:
        client = exchange.client
        for forbidden in (
            "create_order", "create_limit_buy_order", "create_market_buy_order",
            "cancel_order", "cancel_all_orders", "edit_order",
            "fetch_balance", "withdraw", "transfer", "set_leverage",
        ):
            assert getattr(client, forbidden, None) is None, forbidden
            assert not callable(getattr(client, forbidden, None))
    finally:
        exchange.close()


def test_p2_09_the_market_data_surface_is_still_usable() -> None:
    """Restricting the surface must not break what the collector needs."""
    exchange = PublicExchange.create(Settings(_env_file=None))
    try:
        client = exchange.client
        assert callable(client.fetch_ohlcv)
        assert callable(client.load_markets)
        assert client.enableRateLimit is True
        assert client.verbose is False
        assert not getattr(client, "apiKey", None)
    finally:
        exchange.close()


def test_p2_09_the_proxy_is_read_only() -> None:
    exchange = PublicExchange.create(Settings(_env_file=None))
    try:
        with pytest.raises(AttributeError):
            exchange.client.apiKey = "injected"  # type: ignore[misc]
    finally:
        exchange.close()


# --- the weekly alignment bug found alongside ----------------------------


def test_weekly_alignment_is_judged_in_utc_not_the_callers_zone() -> None:
    """Monday 00:00 UTC is on a weekly boundary however it is presented."""
    from datetime import timezone

    monday_utc = datetime(2026, 1, 5, tzinfo=UTC)
    as_istanbul = monday_utc.astimezone(timezone(timedelta(hours=3)))

    assert is_aligned(as_istanbul, "1w") is True
    assert floor_to_timeframe(as_istanbul, "1w") == monday_utc


def test_hourly_alignment_is_also_zone_independent() -> None:
    from datetime import timezone

    kolkata = timezone(timedelta(hours=5, minutes=30))
    moment = datetime(2026, 1, 5, 12, tzinfo=UTC).astimezone(kolkata)
    assert is_aligned(moment, "1h") is True


# --- end to end ----------------------------------------------------------


def test_end_to_end_clean_collection_persists_everything(
    db_session: Session, collector_settings: Settings
) -> None:
    """Fetch, validate, persist and complete the run, in one pass."""
    start = LAST_CLOSED - timedelta(hours=2)
    pages = [[row(start), row(start + timedelta(hours=1)), row(start + timedelta(hours=2))]]

    outcome, issues, runs = run_collect(db_session, pages, collector_settings)

    assert outcome.status is CollectionStatus.SUCCEEDED
    assert outcome.stored == 3
    assert issues == []
    assert len(runs) == 1

    run = runs[0]
    assert run.finished_at is not None
    assert run.candles_stored == 3
    assert run.candles_fetched == 3
    assert run.duplicates_skipped == 0
    assert run.error_code is None
    # Every counter the CHECK constraints guard must be non-negative.
    assert run.candles_stored >= 0 and run.duplicates_skipped >= 0

    candles = db_session.query(OhlcvCandle).all()
    assert len(candles) == 3
    assert all(c.collection_run_id == run.id for c in candles)
    assert db_session.query(repository.Market).count() == 1


def test_end_to_end_repeated_collection_reports_duplicates(
    db_session: Session, collector_settings: Settings
) -> None:
    start = LAST_CLOSED - timedelta(hours=2)
    page = [row(start), row(start + timedelta(hours=1)), row(start + timedelta(hours=2))]

    first, _, _ = run_collect(db_session, [list(page)], collector_settings)
    second, _, _ = run_collect(db_session, [list(page)], collector_settings)

    assert (first.stored, second.stored) == (3, 0)
    assert second.duplicates_skipped == 3
    assert db_session.query(OhlcvCandle).count() == 3
    assert all(r.candles_stored >= 0 for r in db_session.query(CollectionRun))


def test_malformed_row_helper_shapes_are_stable() -> None:
    """FetchResult carries the source's defects forward, not just its data."""
    result = FetchResult(
        candles=[candle(LAST_CLOSED)], pages=1, dropped_forming=0, truncated=False,
        malformed=[MalformedRow(page=1, index=0, reason="unreadable field: ValueError")],
    )
    assert result.reached_cutoff is True
    assert result.malformed[0].page == 1


def test_row_parse_error_is_a_value_error() -> None:
    """Callers that predate the specific type still behave."""
    assert issubclass(RowParseError, ValueError)


# --- P2F-01: a signed zero is a zero, on both engines --------------------
#
# ``Decimal("-0") == 0`` is true, so the negative check in
# ``ExactDecimal.validate`` never saw it, but ``format()`` still wrote the
# minus sign into the zero-padded SQLite text - and a "-" sorts before every
# digit, so the stored value compared *below* zero, tripped
# ``CHECK (volume >= 0)`` and lost an otherwise valid candle, while
# PostgreSQL stored the same candle happily. The canonicalisation lives in
# ``validate`` so both engines see one value; these tests pin all three
# layers: the type, the database comparison, and the collection service.


@pytest.mark.parametrize("value", ["-0", "-0.0", "-0.000000000000000000", "0", "0.0"])
def test_p2f_01_every_accepted_zero_is_canonicalised_to_positive_zero(value: str) -> None:
    canonical = ExactDecimal.validate(Decimal(value))
    assert canonical == 0
    assert canonical.as_tuple().sign == 0
    assert canonical.is_signed() is False


@pytest.mark.parametrize("value", ["-0", "-0.0"])
def test_p2f_01_a_signed_zero_keeps_its_scale_when_canonicalised(value: str) -> None:
    """Only the sign is dropped; the value and its scale are untouched."""
    original = Decimal(value)
    canonical = ExactDecimal.validate(original)
    assert canonical.as_tuple().exponent == original.as_tuple().exponent


@pytest.mark.parametrize(
    "value", ["-0.000000000000000001", "-1", "-0.5", "-99999999999999999999"]
)
def test_p2f_01_negative_non_zero_values_are_still_rejected(value: str) -> None:
    with pytest.raises(ValueError, match="negative value"):
        ExactDecimal.validate(Decimal(value))


@pytest.mark.parametrize("value", ["-0E-30", "0E-30"])
def test_p2f_01_an_over_scaled_zero_is_still_rejected_not_smoothed(value: str) -> None:
    """Canonicalising the sign must not widen the declared scale."""
    with pytest.raises(ValueError, match="fractional digits"):
        ExactDecimal.validate(Decimal(value))


@pytest.mark.parametrize("value", ["NaN", "-NaN", "Infinity", "-Infinity"])
def test_p2f_01_non_finite_values_are_still_rejected(value: str) -> None:
    with pytest.raises(ValueError, match="non-finite"):
        ExactDecimal.validate(Decimal(value))


@pytest.mark.parametrize("value", ["1", "0.000000000000000001", "12345.6789"])
def test_p2f_01_valid_non_zero_values_are_returned_unchanged(value: str) -> None:
    original = Decimal(value)
    canonical = ExactDecimal.validate(original)
    assert canonical == original
    assert canonical.as_tuple() == original.as_tuple()


def zero_volume_candle(open_time: datetime, volume: str = "-0") -> Candle:
    return Candle(
        symbol=SYMBOL, timeframe=TIMEFRAME, open_time=open_time,
        open=Decimal("100"), high=Decimal("110"), low=Decimal("90"),
        close=Decimal("105"), volume=Decimal(volume),
    )


def test_p2f_01_a_signed_zero_volume_candle_persists_and_reads_back_as_zero(
    db_session: Session,
) -> None:
    stored = repository.store_candles(db_session, EXCHANGE, [zero_volume_candle(LAST_CLOSED)])
    db_session.commit()
    assert stored.stored == 1

    db_session.expire_all()
    persisted = db_session.query(OhlcvCandle).one()
    assert persisted.volume == Decimal("0")
    assert persisted.volume >= 0
    assert persisted.volume.as_tuple().sign == 0


def test_p2f_01_signed_and_unsigned_zero_compare_identically_in_the_database(
    db_session: Session,
) -> None:
    """The comparison must happen in SQL, not in Python, to mean anything."""
    repository.store_candles(
        db_session,
        EXCHANGE,
        [
            zero_volume_candle(LAST_CLOSED, "-0"),
            zero_volume_candle(LAST_CLOSED - timedelta(hours=1), "0"),
            zero_volume_candle(LAST_CLOSED - timedelta(hours=2), "0.000000000000000000"),
        ],
    )
    db_session.commit()

    equal_to_zero = db_session.query(OhlcvCandle).filter(OhlcvCandle.volume == Decimal("0"))
    non_negative = db_session.query(OhlcvCandle).filter(OhlcvCandle.volume >= Decimal("0"))
    below_zero = db_session.query(OhlcvCandle).filter(OhlcvCandle.volume < Decimal("0"))

    assert equal_to_zero.count() == 3
    assert non_negative.count() == 3
    assert below_zero.count() == 0


def test_p2f_01_a_signed_zero_volume_orders_below_a_positive_volume(
    db_session: Session,
) -> None:
    """Ordering, not just equality: the text encoding must still sort."""
    repository.store_candles(
        db_session,
        EXCHANGE,
        [
            zero_volume_candle(LAST_CLOSED, "-0"),
            zero_volume_candle(LAST_CLOSED - timedelta(hours=1), "0.000000000000000001"),
        ],
    )
    db_session.commit()

    volumes = [
        c.volume
        for c in db_session.query(OhlcvCandle).order_by(OhlcvCandle.volume).all()
    ]
    assert volumes == [Decimal("0"), Decimal("0.000000000000000001")]


def test_p2f_01_the_collection_service_stores_a_zero_volume_candle(
    db_session: Session, collector_settings: Settings
) -> None:
    """The whole path: fetch, validate, persist, complete the run."""
    start = LAST_CLOSED - timedelta(hours=2)
    page = [
        [to_milliseconds(start + timedelta(hours=i)), 100.0, 110.0, 90.0, 105.0, "-0"]
        for i in range(3)
    ]

    outcome, issues, runs = run_collect(db_session, [page], collector_settings)

    assert outcome.status is CollectionStatus.SUCCEEDED
    assert (outcome.fetched, outcome.stored, outcome.rejected) == (3, 3, 0)
    assert issues == []
    assert [r.status for r in runs] == [CollectionStatus.SUCCEEDED]
    assert db_session.query(OhlcvCandle).filter(OhlcvCandle.volume == Decimal("0")).count() == 3
