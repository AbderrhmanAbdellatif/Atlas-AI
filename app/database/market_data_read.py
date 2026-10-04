"""Read models for the Assets and Market Data pages (Phase 7 step 3B).

Four reads over the Phase 2 market-data tables, each a fixed number of
queries whatever the page size:

* market summary  - counts for the dashboard (4 queries);
* market series   - one row per series, with what is stored about it (5);
* collection runs - ``collection_runs``, newest first (1);
* quality issues  - ``data_quality_issues``, newest first (1).

**Words this module does not use, because the schema cannot back them.**
Atlas persists no "tracked" set, no health state, no open/resolved state for
an issue and no computed coverage or gap judgement. What it can say honestly:

* *configured series* - the API process's settings
  (``exchange_id`` x ``market_symbols`` x ``market_timeframes``), passed in by
  the route as one exact-string set. The scheduler is a separate process;
  these settings are not proof of its configuration;
* *series with stored candles*, *series with collection history*,
  *persisted markets* - rows that exist;
* *latest collection outcome* - the series' highest-id run, read as stored,
  except that a run with no ``finished_at`` is ``unfinished`` whatever its
  provisional ``status`` says (the collector inserts it as ``succeeded``);
* *latest recorded issue* - the series' highest-id issue: the most recently
  *recorded*, not necessarily the latest ``detected_at``.

**What is never read out.** ``markets.metadata_snapshot`` (the venue's raw
payload), ``data_quality_issues.detail`` and ``context`` (free text and JSON),
candle prices and volumes, and every serial id - including
``collection_run_id``. The candle and issue queries select named columns
only, so those columns are not even fetched.

Layering: this module imports the models, ``identity`` and the shared cursor
and transaction helpers in ``operations_read`` - nothing from
``app.collectors``, ``app.scheduler``, ``app.reporting``, ``app.evaluation``
or CCXT, and it never reads settings.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, or_, select, tuple_, union
from sqlalchemy.orm import Session

from app.database.models import (
    CollectionRun,
    DataQualityIssue,
    DataQualityKind,
    DataQualitySeverity,
    Market,
    OhlcvCandle,
)
from app.database.operations_read import (
    ENDPOINT_COLLECTION_RUNS,
    ENDPOINT_MARKET_SERIES,
    ENDPOINT_QUALITY_ISSUES,
    LIST_DEFAULT_LIMIT,
    LIST_MAX_LIMIT,
    OperationsReadError,
    Page,
    as_utc,
    begin_read_only,
    check_limit,
    check_values,
    decode_cursor,
    encode_cursor,
    is_series_text,
    page_rows,
)

SeriesKey = tuple[str, str, str]

#: Column widths: exchange and symbol String(64), timeframe String(16).
EXCHANGE_MAX = 64
SYMBOL_MAX = 64
TIMEFRAME_MAX = 16

OUTCOMES = ("succeeded", "partial", "failed", "unfinished")
ISSUE_KINDS = tuple(kind.value for kind in DataQualityKind)
ISSUE_SEVERITIES = tuple(severity.value for severity in DataQualitySeverity)


# --------------------------------------------------------------------------
# Inputs
# --------------------------------------------------------------------------


def configured_series(
    exchange_id: str, symbols: Iterable[str], timeframes: Iterable[str]
) -> frozenset[SeriesKey]:
    """The configured series: one exact-string set.

    No strip, no case folding: the collector persists exactly these strings
    (the exchange is the CCXT client id, which equals the configured id for
    every exchange the collector can construct - pinned by tests), and CCXT
    symbols and timeframes are case-sensitive (``1m`` is a minute, ``1M`` a
    month). A repeated symbol or timeframe collapses into one triple.
    """
    timeframe_list = tuple(timeframes)
    return frozenset(
        (exchange_id, symbol, timeframe) for symbol in symbols for timeframe in timeframe_list
    )


def _filter_error(detail: str) -> OperationsReadError:
    return OperationsReadError("invalid_filter", detail)


def check_series_filter(name: str, value: str | None, max_length: int) -> str | None:
    """An exact-match series filter, or ``invalid_filter``."""
    if value is None:
        return None
    if not is_series_text(value, max_length):
        raise _filter_error(f"{name} must be 1-{max_length} characters with no control characters")
    return value


def check_bool_filter(name: str, value: str | None) -> bool | None:
    if value is None:
        return None
    if value not in ("true", "false"):
        raise _filter_error(f"{name} must be true or false")
    return value == "true"


def outcome_of(status: str, finished_at: datetime | None) -> str:
    """``unfinished`` until the run has finished; then the stored status."""
    return "unfinished" if finished_at is None else str(status)


# --------------------------------------------------------------------------
# Read models
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class SeriesRef:
    exchange: str
    symbol: str
    timeframe: str


@dataclass(frozen=True)
class OutcomeCounts:
    succeeded: int = 0
    partial: int = 0
    failed: int = 0
    unfinished: int = 0


@dataclass(frozen=True)
class MarketSummary:
    configured_series: int
    series_with_candles: int
    series_with_collection_runs: int
    persisted_markets: int
    latest_collection_outcomes: OutcomeCounts
    configuration_source: str = "api_settings"


@dataclass(frozen=True)
class MarketRef:
    base: str
    quote: str
    market_type: str
    active_on_exchange: bool
    retrieved_at: datetime


@dataclass(frozen=True)
class CandleCoverage:
    count: int
    oldest_open_time: datetime | None
    newest_open_time: datetime | None


@dataclass(frozen=True)
class CollectionOutcome:
    outcome: str
    started_at: datetime
    finished_at: datetime | None
    candles_fetched: int
    candles_stored: int
    duplicates_skipped: int
    pages_fetched: int
    error_code: str | None


@dataclass(frozen=True)
class LatestIssue:
    kind: str
    severity: str
    detected_at: datetime
    open_time: datetime | None


@dataclass(frozen=True)
class MarketSeriesRow:
    series: SeriesRef
    configured: bool
    market: MarketRef | None
    candles: CandleCoverage
    latest_collection: CollectionOutcome | None
    latest_recorded_issue: LatestIssue | None


@dataclass(frozen=True)
class CollectionRunRow:
    series: SeriesRef
    outcome: str
    started_at: datetime
    finished_at: datetime | None
    requested_since: datetime | None
    candles_fetched: int
    candles_stored: int
    duplicates_skipped: int
    pages_fetched: int
    error_code: str | None
    source: str


@dataclass(frozen=True)
class QualityIssueRow:
    series: SeriesRef
    kind: str
    severity: str
    detected_at: datetime
    open_time: datetime | None
    collection_started_at: datetime | None


def _maybe_utc(value: datetime | None) -> datetime | None:
    return as_utc(value) if value is not None else None


def _series_columns(model: Any) -> tuple[Any, Any, Any]:
    return model.exchange, model.symbol, model.timeframe


def _latest_id_per_series(model: Any, page: list[SeriesKey]) -> Any:
    """``MAX(id)`` per series of the page: insertion order decides "latest"."""
    exchange, symbol, timeframe = _series_columns(model)
    return (
        select(exchange, symbol, timeframe, func.max(model.id).label("latest_id"))
        .where(tuple_(exchange, symbol, timeframe).in_(page))
        .group_by(exchange, symbol, timeframe)
        .subquery()
    )


# --------------------------------------------------------------------------
# 1. Market summary
# --------------------------------------------------------------------------


def read_market_summary(
    session: Session, *, configured: frozenset[SeriesKey]
) -> MarketSummary:
    """Counts of configured and stored facts. Four queries; no health score."""
    begin_read_only(session)
    candle_series = select(*_series_columns(OhlcvCandle)).distinct().subquery()
    run_series = select(*_series_columns(CollectionRun)).distinct().subquery()
    with_candles = session.execute(select(func.count()).select_from(candle_series)).scalar_one()
    with_runs = session.execute(select(func.count()).select_from(run_series)).scalar_one()
    markets = session.execute(select(func.count()).select_from(Market)).scalar_one()

    exchange, symbol, timeframe = _series_columns(CollectionRun)
    latest = (
        select(func.max(CollectionRun.id).label("latest_id"))
        .group_by(exchange, symbol, timeframe)
        .subquery()
    )
    tally = dict.fromkeys(OUTCOMES, 0)
    statement = select(CollectionRun.status, CollectionRun.finished_at).join(
        latest, CollectionRun.id == latest.c.latest_id
    )
    for row in session.execute(statement):
        tally[outcome_of(row.status, row.finished_at)] += 1

    return MarketSummary(
        configured_series=len(configured),
        series_with_candles=with_candles,
        series_with_collection_runs=with_runs,
        persisted_markets=markets,
        latest_collection_outcomes=OutcomeCounts(**tally),
    )


# --------------------------------------------------------------------------
# 2. Market series
# --------------------------------------------------------------------------


def read_market_series(
    session: Session,
    *,
    configured: frozenset[SeriesKey],
    exchange: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    configured_filter: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> Page:
    """One row per series, ascending by (exchange, symbol, timeframe). Five queries.

    The series universe is every distinct series in candles, collection runs
    and quality issues, plus the configured set - so a series with candles but
    no collection run (written outside the collector) is listed too.
    """
    exchange = check_series_filter("exchange", exchange, EXCHANGE_MAX)
    symbol = check_series_filter("symbol", symbol, SYMBOL_MAX)
    timeframe = check_series_filter("timeframe", timeframe, TIMEFRAME_MAX)
    wanted_configured = check_bool_filter("configured", configured_filter)
    size = check_limit(limit, default=LIST_DEFAULT_LIMIT, maximum=LIST_MAX_LIMIT)
    after = decode_cursor(ENDPOINT_MARKET_SERIES, cursor)
    begin_read_only(session)

    # 1. The universe: three distinct series sets, unioned in SQL, plus the
    #    configured set in Python. Filtering, ordering and the keyset are
    #    applied to the merged set, so the configured part pages like the rest.
    stored = union(
        select(*_series_columns(OhlcvCandle)).distinct(),
        select(*_series_columns(CollectionRun)).distinct(),
        select(*_series_columns(DataQualityIssue)).distinct(),
    )
    universe: set[SeriesKey] = {tuple(row) for row in session.execute(stored)}  # type: ignore[misc]
    universe |= configured
    keys = sorted(
        key
        for key in universe
        if (exchange is None or key[0] == exchange)
        and (symbol is None or key[1] == symbol)
        and (timeframe is None or key[2] == timeframe)
        and (wanted_configured is None or (key in configured) == wanted_configured)
        and (after is None or key > tuple(after))
    )
    page, more = page_rows(keys[: size + 1], size)
    if not page:
        return Page(items=[], next_cursor=None, limit=size)

    # 2. Market metadata for the page's (exchange, symbol) pairs. Named
    #    columns only: metadata_snapshot is not fetched.
    pairs = sorted({(key[0], key[1]) for key in page})
    markets = {
        (row.exchange, row.symbol): MarketRef(
            base=row.base,
            quote=row.quote,
            market_type=row.market_type,
            active_on_exchange=bool(row.active),
            retrieved_at=as_utc(row.retrieved_at),
        )
        for row in session.execute(
            select(
                Market.exchange, Market.symbol, Market.base, Market.quote,
                Market.market_type, Market.active, Market.retrieved_at,
            ).where(tuple_(Market.exchange, Market.symbol).in_(pairs))
        )
    }

    # 3. Stored candle coverage: count and the first and last open_time.
    candle_exchange, candle_symbol, candle_timeframe = _series_columns(OhlcvCandle)
    coverage = {
        (row.exchange, row.symbol, row.timeframe): CandleCoverage(
            count=row.count,
            oldest_open_time=_maybe_utc(row.oldest),
            newest_open_time=_maybe_utc(row.newest),
        )
        for row in session.execute(
            select(
                candle_exchange, candle_symbol, candle_timeframe,
                func.count().label("count"),
                func.min(OhlcvCandle.open_time).label("oldest"),
                func.max(OhlcvCandle.open_time).label("newest"),
            )
            .where(tuple_(candle_exchange, candle_symbol, candle_timeframe).in_(page))
            .group_by(candle_exchange, candle_symbol, candle_timeframe)
        )
    }

    # 4. The latest (highest-id) collection run of each series.
    latest_run = _latest_id_per_series(CollectionRun, page)
    runs = {
        (row.exchange, row.symbol, row.timeframe): CollectionOutcome(
            outcome=outcome_of(row.status, row.finished_at),
            started_at=as_utc(row.started_at),
            finished_at=_maybe_utc(row.finished_at),
            candles_fetched=row.candles_fetched,
            candles_stored=row.candles_stored,
            duplicates_skipped=row.duplicates_skipped,
            pages_fetched=row.pages_fetched,
            error_code=row.error_code,
        )
        for row in session.execute(
            select(
                CollectionRun.exchange, CollectionRun.symbol, CollectionRun.timeframe,
                CollectionRun.status, CollectionRun.started_at, CollectionRun.finished_at,
                CollectionRun.candles_fetched, CollectionRun.candles_stored,
                CollectionRun.duplicates_skipped, CollectionRun.pages_fetched,
                CollectionRun.error_code,
            ).join(latest_run, CollectionRun.id == latest_run.c.latest_id)
        )
    }

    # 5. The latest recorded (highest-id) issue of each series. detail and
    #    context are not fetched.
    latest_issue = _latest_id_per_series(DataQualityIssue, page)
    issues = {
        (row.exchange, row.symbol, row.timeframe): LatestIssue(
            kind=row.kind,
            severity=row.severity,
            detected_at=as_utc(row.detected_at),
            open_time=_maybe_utc(row.open_time),
        )
        for row in session.execute(
            select(
                DataQualityIssue.exchange, DataQualityIssue.symbol, DataQualityIssue.timeframe,
                DataQualityIssue.kind, DataQualityIssue.severity,
                DataQualityIssue.detected_at, DataQualityIssue.open_time,
            ).join(latest_issue, DataQualityIssue.id == latest_issue.c.latest_id)
        )
    }

    items = [
        MarketSeriesRow(
            series=SeriesRef(*key),
            configured=key in configured,
            market=markets.get((key[0], key[1])),
            candles=coverage.get(key, CandleCoverage(0, None, None)),
            latest_collection=runs.get(key),
            latest_recorded_issue=issues.get(key),
        )
        for key in page
    ]
    next_cursor = encode_cursor(ENDPOINT_MARKET_SERIES, list(page[-1])) if more else None
    return Page(items=items, next_cursor=next_cursor, limit=size)


# --------------------------------------------------------------------------
# 3. Collection runs
# --------------------------------------------------------------------------


def _series_where(model: Any, exchange: str | None, symbol: str | None, timeframe: str | None):
    clauses = []
    if exchange is not None:
        clauses.append(model.exchange == exchange)
    if symbol is not None:
        clauses.append(model.symbol == symbol)
    if timeframe is not None:
        clauses.append(model.timeframe == timeframe)
    return clauses


def read_collection_runs(
    session: Session,
    *,
    exchange: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    outcomes: Iterable[str] | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> Page:
    """Collection runs newest first (insertion order). One query."""
    exchange = check_series_filter("exchange", exchange, EXCHANGE_MAX)
    symbol = check_series_filter("symbol", symbol, SYMBOL_MAX)
    timeframe = check_series_filter("timeframe", timeframe, TIMEFRAME_MAX)
    wanted = check_values("outcome", outcomes, OUTCOMES)
    size = check_limit(limit, default=LIST_DEFAULT_LIMIT, maximum=LIST_MAX_LIMIT)
    after = decode_cursor(ENDPOINT_COLLECTION_RUNS, cursor)
    begin_read_only(session)

    statement = (
        select(
            CollectionRun.id, CollectionRun.exchange, CollectionRun.symbol,
            CollectionRun.timeframe, CollectionRun.status, CollectionRun.started_at,
            CollectionRun.finished_at, CollectionRun.requested_since,
            CollectionRun.candles_fetched, CollectionRun.candles_stored,
            CollectionRun.duplicates_skipped, CollectionRun.pages_fetched,
            CollectionRun.error_code, CollectionRun.source,
        )
        .where(*_series_where(CollectionRun, exchange, symbol, timeframe))
        .order_by(CollectionRun.id.desc())
        .limit(size + 1)
    )
    if wanted:
        conditions = []
        for outcome in wanted:
            if outcome == "unfinished":
                conditions.append(CollectionRun.finished_at.is_(None))
            else:
                conditions.append(
                    and_(CollectionRun.finished_at.is_not(None), CollectionRun.status == outcome)
                )
        statement = statement.where(or_(*conditions))
    if after is not None:
        statement = statement.where(CollectionRun.id < after[0])

    rows, more = page_rows(list(session.execute(statement)), size)
    items = [
        CollectionRunRow(
            series=SeriesRef(row.exchange, row.symbol, row.timeframe),
            outcome=outcome_of(row.status, row.finished_at),
            started_at=as_utc(row.started_at),
            finished_at=_maybe_utc(row.finished_at),
            requested_since=_maybe_utc(row.requested_since),
            candles_fetched=row.candles_fetched,
            candles_stored=row.candles_stored,
            duplicates_skipped=row.duplicates_skipped,
            pages_fetched=row.pages_fetched,
            error_code=row.error_code,
            source=row.source,
        )
        for row in rows
    ]
    next_cursor = encode_cursor(ENDPOINT_COLLECTION_RUNS, [rows[-1].id]) if more else None
    return Page(items=items, next_cursor=next_cursor, limit=size)


# --------------------------------------------------------------------------
# 4. Quality issues
# --------------------------------------------------------------------------


def read_quality_issues(
    session: Session,
    *,
    exchange: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    kinds: Iterable[str] | None = None,
    severities: Iterable[str] | None = None,
    limit: int | None = None,
    cursor: str | None = None,
) -> Page:
    """Recorded issues newest first (insertion order). One query.

    There is no open/resolved state in the schema, and none is implied.
    """
    exchange = check_series_filter("exchange", exchange, EXCHANGE_MAX)
    symbol = check_series_filter("symbol", symbol, SYMBOL_MAX)
    timeframe = check_series_filter("timeframe", timeframe, TIMEFRAME_MAX)
    wanted_kinds = check_values("kind", kinds, ISSUE_KINDS)
    wanted_severities = check_values("severity", severities, ISSUE_SEVERITIES)
    size = check_limit(limit, default=LIST_DEFAULT_LIMIT, maximum=LIST_MAX_LIMIT)
    after = decode_cursor(ENDPOINT_QUALITY_ISSUES, cursor)
    begin_read_only(session)

    statement = (
        select(
            DataQualityIssue.id, DataQualityIssue.exchange, DataQualityIssue.symbol,
            DataQualityIssue.timeframe, DataQualityIssue.kind, DataQualityIssue.severity,
            DataQualityIssue.detected_at, DataQualityIssue.open_time,
            CollectionRun.started_at.label("collection_started_at"),
        )
        .outerjoin(CollectionRun, CollectionRun.id == DataQualityIssue.collection_run_id)
        .where(*_series_where(DataQualityIssue, exchange, symbol, timeframe))
        .order_by(DataQualityIssue.id.desc())
        .limit(size + 1)
    )
    if wanted_kinds:
        statement = statement.where(DataQualityIssue.kind.in_(wanted_kinds))
    if wanted_severities:
        statement = statement.where(DataQualityIssue.severity.in_(wanted_severities))
    if after is not None:
        statement = statement.where(DataQualityIssue.id < after[0])

    rows, more = page_rows(list(session.execute(statement)), size)
    items = [
        QualityIssueRow(
            series=SeriesRef(row.exchange, row.symbol, row.timeframe),
            kind=row.kind,
            severity=row.severity,
            detected_at=as_utc(row.detected_at),
            open_time=_maybe_utc(row.open_time),
            collection_started_at=_maybe_utc(row.collection_started_at),
        )
        for row in rows
    ]
    next_cursor = encode_cursor(ENDPOINT_QUALITY_ISSUES, [rows[-1].id]) if more else None
    return Page(items=items, next_cursor=next_cursor, limit=size)
