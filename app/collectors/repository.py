"""Persistence for market data.

Every write goes through here so that two rules hold everywhere:

* **Duplicate detection is the database's job.** The unique constraint on
  ``(exchange, symbol, timeframe, open_time)`` is what actually guarantees
  one row per interval - a Python-side check cannot, because two collector
  processes, a retry and an overlapping backfill page all race. The insert
  therefore asks the database to ignore conflicts and reports how many it
  ignored, rather than pre-checking and hoping.
* **Nothing is invented.** There is no code path here that writes a candle
  the exchange did not send.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.collectors.exchange import MarketInfo
from app.collectors.ohlcv import Candle
from app.collectors.validation import QualityIssue
from app.database.base import utcnow
from app.database.models import (
    CollectionRun,
    CollectionStatus,
    DataQualityIssue,
    Market,
    OhlcvCandle,
)
from app.observability import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class StoreResult:
    """How an insert went, from the database's point of view."""

    attempted: int
    stored: int

    @property
    def duplicates_skipped(self) -> int:
        return self.attempted - self.stored


def _insert_ignoring_conflicts(session: Session, rows: list[dict[str, object]]) -> int:
    """Insert candles, skipping ones that already exist.

    ``ON CONFLICT DO NOTHING`` on the identity constraint. Both dialects this
    project runs on support it, and the returned row count is the number
    actually written - which is how duplicates are counted rather than
    guessed.
    """
    if not rows:
        return 0

    dialect = session.bind.dialect.name if session.bind is not None else "postgresql"
    if dialect == "sqlite":
        statement = sqlite_insert(OhlcvCandle).values(rows)
    else:
        statement = postgresql_insert(OhlcvCandle).values(rows)

    statement = statement.on_conflict_do_nothing(
        index_elements=["exchange", "symbol", "timeframe", "open_time"]
    )
    result = session.execute(statement)
    # rowcount is the number of rows actually inserted; conflicts are not
    # counted because DO NOTHING skips them.
    return int(result.rowcount or 0)


def store_candles(
    session: Session,
    exchange: str,
    candles: Sequence[Candle],
    *,
    run_id: int | None = None,
    source: str = "ccxt",
    retrieved_at: datetime | None = None,
) -> StoreResult:
    """Persist closed candles, ignoring intervals already stored."""
    if not candles:
        return StoreResult(attempted=0, stored=0)

    moment = retrieved_at or utcnow()
    rows: list[dict[str, object]] = [
        {
            "exchange": exchange,
            "symbol": candle.symbol,
            "timeframe": candle.timeframe,
            "open_time": candle.open_time,
            "close_time": candle.close_time,
            "open": candle.open,
            "high": candle.high,
            "low": candle.low,
            "close": candle.close,
            "volume": candle.volume,
            "source": source,
            # The exchange's own timestamp for the interval. Kept distinct
            # from retrieved_at so a late backfill is distinguishable from a
            # live read.
            "exchange_time": candle.open_time,
            "retrieved_at": moment,
            "collection_run_id": run_id,
        }
        for candle in candles
    ]

    stored = _insert_ignoring_conflicts(session, rows)
    return StoreResult(attempted=len(rows), stored=stored)


def newest_open_time(
    session: Session, exchange: str, symbol: str, timeframe: str
) -> datetime | None:
    """Open time of the newest stored candle, for incremental collection."""
    return session.execute(
        select(func.max(OhlcvCandle.open_time)).where(
            OhlcvCandle.exchange == exchange,
            OhlcvCandle.symbol == symbol,
            OhlcvCandle.timeframe == timeframe,
        )
    ).scalar_one_or_none()


def count_candles(
    session: Session, exchange: str, symbol: str, timeframe: str
) -> int:
    return int(
        session.execute(
            select(func.count())
            .select_from(OhlcvCandle)
            .where(
                OhlcvCandle.exchange == exchange,
                OhlcvCandle.symbol == symbol,
                OhlcvCandle.timeframe == timeframe,
            )
        ).scalar_one()
    )


def load_candles(
    session: Session,
    exchange: str,
    symbol: str,
    timeframe: str,
    *,
    limit: int | None = None,
) -> list[OhlcvCandle]:
    """Stored candles, oldest first."""
    statement = (
        select(OhlcvCandle)
        .where(
            OhlcvCandle.exchange == exchange,
            OhlcvCandle.symbol == symbol,
            OhlcvCandle.timeframe == timeframe,
        )
        .order_by(OhlcvCandle.open_time)
    )
    if limit is not None:
        statement = statement.limit(limit)
    return list(session.execute(statement).scalars())


def upsert_market(session: Session, info: MarketInfo) -> Market:
    """Record or refresh a venue's metadata for one symbol."""
    existing = session.execute(
        select(Market).where(Market.exchange == info.exchange, Market.symbol == info.symbol)
    ).scalar_one_or_none()

    if existing is None:
        market = Market(
            exchange=info.exchange,
            symbol=info.symbol,
            base=info.base,
            quote=info.quote,
            market_type=info.market_type,
            active=info.active,
            metadata_snapshot=info.raw,
            retrieved_at=utcnow(),
        )
        session.add(market)
        return market

    existing.base = info.base
    existing.quote = info.quote
    existing.market_type = info.market_type
    existing.active = info.active
    existing.metadata_snapshot = info.raw
    existing.retrieved_at = utcnow()
    return existing


def start_run(
    session: Session,
    exchange: str,
    symbol: str,
    timeframe: str,
    *,
    requested_since: datetime | None,
) -> CollectionRun:
    run = CollectionRun(
        exchange=exchange,
        symbol=symbol,
        timeframe=timeframe,
        requested_since=requested_since,
        status=CollectionStatus.SUCCEEDED,
    )
    session.add(run)
    session.flush()  # assign the id so candles can reference it
    return run


def finish_run(
    session: Session,
    run: CollectionRun,
    *,
    status: CollectionStatus,
    candles_fetched: int = 0,
    candles_stored: int = 0,
    duplicates_skipped: int = 0,
    pages_fetched: int = 0,
    error_code: str | None = None,
) -> CollectionRun:
    run.status = status
    run.candles_fetched = candles_fetched
    run.candles_stored = candles_stored
    run.duplicates_skipped = duplicates_skipped
    run.pages_fetched = pages_fetched
    run.error_code = error_code
    run.finished_at = utcnow()
    return run


def record_issues(
    session: Session,
    exchange: str,
    symbol: str,
    timeframe: str,
    issues: Sequence[QualityIssue],
    *,
    run_id: int | None = None,
) -> int:
    """Persist detected defects. Recording them is the whole point."""
    for issue in issues:
        session.add(
            DataQualityIssue(
                exchange=exchange,
                symbol=symbol,
                timeframe=timeframe,
                kind=issue.kind,
                severity=issue.severity,
                open_time=issue.open_time,
                detail=issue.detail,
                context=issue.context or None,
                collection_run_id=run_id,
            )
        )
    return len(issues)


def recent_issues(
    session: Session,
    *,
    exchange: str | None = None,
    limit: int = 100,
) -> list[DataQualityIssue]:
    statement = select(DataQualityIssue).order_by(DataQualityIssue.detected_at.desc()).limit(limit)
    if exchange is not None:
        statement = statement.where(DataQualityIssue.exchange == exchange)
    return list(session.execute(statement).scalars())


def latest_run(
    session: Session, exchange: str, symbol: str, timeframe: str
) -> CollectionRun | None:
    return session.execute(
        select(CollectionRun)
        .where(
            CollectionRun.exchange == exchange,
            CollectionRun.symbol == symbol,
            CollectionRun.timeframe == timeframe,
        )
        .order_by(CollectionRun.started_at.desc())
        .limit(1)
    ).scalar_one_or_none()
