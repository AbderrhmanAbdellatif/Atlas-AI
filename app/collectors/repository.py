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
    """Insert candles, skipping ones that exist, and count what was written.

    The count comes from ``RETURNING``, not from ``cursor.rowcount``. With
    ``ON CONFLICT DO NOTHING`` psycopg reports ``rowcount == -1`` - "not
    available" - rather than the number inserted, and that -1 flowed
    straight into ``candles_stored``, where it violated the non-negative
    CHECK constraint and failed the entire collection even when every candle
    was valid (P2-01). Counting the rows the database actually returns is
    the only number that cannot be a driver artefact.
    """
    if not rows:
        return 0

    dialect = session.bind.dialect.name if session.bind is not None else "postgresql"
    insert = sqlite_insert if dialect == "sqlite" else postgresql_insert

    statement = (
        insert(OhlcvCandle)
        .values(rows)
        .on_conflict_do_nothing(
            index_elements=["exchange", "symbol", "timeframe", "open_time"]
        )
        .returning(OhlcvCandle.id)
    )
    inserted = session.execute(statement).scalars().all()
    return len(inserted)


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
    """Record or refresh a venue's metadata for one symbol, atomically.

    A read-then-write pair is not atomic: two collectors starting together
    both saw the market missing and both inserted, and one lost with a unique
    violation that aborted its whole transaction (P2-08). A single
    ``INSERT ... ON CONFLICT DO UPDATE`` leaves the decision to the database,
    which is the only participant that can make it safely.
    """
    # Read first, and let the result choose the write. Two reasons:
    #
    # * The common case by far is refreshing a market already known, where a
    #   plain UPDATE on an existing row is cheaper than an insert attempt and
    #   cannot conflict with anything.
    # * It means the upsert's first database action is a read, not a row
    #   lock. Taking the lock first lets two collectors block each other
    #   before either has finished reading, which turns a brief wait into a
    #   lock-ordering hazard.
    #
    # Atomicity does not depend on this read: the insert path below still
    # resolves the race with ON CONFLICT, so a market created by another
    # collector between the read and the write is updated rather than
    # colliding.
    existing = session.execute(
        select(Market).where(Market.exchange == info.exchange, Market.symbol == info.symbol)
    ).scalar_one_or_none()

    dialect = session.bind.dialect.name if session.bind is not None else "postgresql"
    insert = sqlite_insert if dialect == "sqlite" else postgresql_insert

    moment = utcnow()
    values = {
        "exchange": info.exchange,
        "symbol": info.symbol,
        "base": info.base,
        "quote": info.quote,
        "market_type": info.market_type,
        "active": info.active,
        "metadata_snapshot": info.raw,
        "source": "ccxt",
        "retrieved_at": moment,
        "created_at": moment,
        "updated_at": moment,
    }

    if existing is not None:
        # The row is there; a targeted update cannot conflict.
        existing.base = info.base
        existing.quote = info.quote
        existing.market_type = info.market_type
        existing.active = info.active
        existing.metadata_snapshot = info.raw
        existing.retrieved_at = moment
        existing.updated_at = moment
        return existing

    statement = insert(Market).values(**values)
    statement = statement.on_conflict_do_update(
        index_elements=["exchange", "symbol"],
        set_={
            "base": statement.excluded.base,
            "quote": statement.excluded.quote,
            "market_type": statement.excluded.market_type,
            "active": statement.excluded.active,
            "metadata_snapshot": statement.excluded.metadata_snapshot,
            "retrieved_at": statement.excluded.retrieved_at,
            "updated_at": statement.excluded.updated_at,
        },
    ).returning(Market)

    # RETURNING the whole entity, so no second SELECT follows the insert: a
    # read issued while holding the row's write lock is another place two
    # collectors can wait on each other. The returned row is the
    # authoritative post-upsert state either way - whether this call
    # inserted it or another collector won the race and this call updated.
    return (
        session.execute(statement, execution_options={"populate_existing": True})
        .scalars()
        .one()
    )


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
