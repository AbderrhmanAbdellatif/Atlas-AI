"""Row builders for the Phase 7 step 3B market-data read API tests.

Rows are written straight through the ORM, shaped like the Phase 2 collector's
rows (and, for the candles-only case, like ``scripts/backtest_smoke.py``'s).
Sentinels are planted wherever a leak could start: the market's raw venue
payload, an issue's free-text detail and JSON context, a system event's
message and details, and distinctive candle prices and volumes. The tests
then search every serialised response for them.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.database.models import (
    CollectionRun,
    DataQualityIssue,
    Market,
    OhlcvCandle,
    SystemEvent,
)

T0 = datetime(2026, 9, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)

METADATA_SENTINEL = "SENTINEL-VENUE-METADATA-SNAPSHOT"
DETAIL_SENTINEL = "SENTINEL-ISSUE-DETAIL-TEXT"
CONTEXT_SENTINEL = "SENTINEL-ISSUE-CONTEXT-JSON"
EVENT_SENTINEL = "SENTINEL-SYSTEM-EVENT-TEXT"
PRICE_SENTINEL = Decimal("98765.4321")
VOLUME_SENTINEL = Decimal("13579.2468")

SENTINELS = (
    METADATA_SENTINEL,
    DETAIL_SENTINEL,
    CONTEXT_SENTINEL,
    EVENT_SENTINEL,
    "98765.4321",
    "13579.2468",
)


class MarketOps:
    """Builds market-data rows in its own session, committing each."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def market(self, exchange: str, symbol: str, *, active: bool = True) -> Market:
        base, quote = symbol.split("/") if "/" in symbol else (symbol, "X")
        row = Market(
            exchange=exchange,
            symbol=symbol,
            base=base,
            quote=quote,
            market_type="spot",
            active=active,
            metadata_snapshot={"raw": METADATA_SENTINEL, "precision": {"price": 2}},
            source="ccxt",
            retrieved_at=T0,
        )
        self.session.add(row)
        self.session.commit()
        return row

    def candles(
        self,
        exchange: str,
        symbol: str,
        timeframe: str,
        opens: list[datetime],
        *,
        run: CollectionRun | None = None,
    ) -> None:
        for open_time in opens:
            self.session.add(
                OhlcvCandle(
                    exchange=exchange,
                    symbol=symbol,
                    timeframe=timeframe,
                    open_time=open_time,
                    close_time=open_time + HOUR,
                    open=PRICE_SENTINEL,
                    high=PRICE_SENTINEL + 1,
                    low=PRICE_SENTINEL - 1,
                    close=PRICE_SENTINEL,
                    volume=VOLUME_SENTINEL,
                    source="ccxt",
                    exchange_time=open_time,
                    retrieved_at=T0,
                    collection_run_id=run.id if run is not None else None,
                )
            )
        self.session.commit()

    def run(
        self,
        exchange: str,
        symbol: str,
        timeframe: str,
        *,
        status: str = "succeeded",
        finished: bool = True,
        started_at: datetime | None = None,
        error_code: str | None = None,
        fetched: int = 10,
        stored: int = 9,
        duplicates: int = 1,
        pages: int = 2,
    ) -> CollectionRun:
        started = started_at or T0
        row = CollectionRun(
            exchange=exchange,
            symbol=symbol,
            timeframe=timeframe,
            started_at=started,
            finished_at=started + timedelta(seconds=30) if finished else None,
            status=status,
            requested_since=started - timedelta(days=1),
            candles_fetched=fetched,
            candles_stored=stored,
            duplicates_skipped=duplicates,
            pages_fetched=pages,
            error_code=error_code,
        )
        self.session.add(row)
        self.session.commit()
        return row

    def issue(
        self,
        exchange: str,
        symbol: str,
        timeframe: str,
        *,
        kind: str = "missing_interval",
        severity: str = "warning",
        detected_at: datetime | None = None,
        open_time: datetime | None = None,
        run: CollectionRun | None = None,
    ) -> DataQualityIssue:
        row = DataQualityIssue(
            exchange=exchange,
            symbol=symbol,
            timeframe=timeframe,
            kind=kind,
            severity=severity,
            detected_at=detected_at or T0,
            open_time=open_time,
            detail=f"{DETAIL_SENTINEL} raw venue row {{'price': '98765.4321'}}",
            context={"note": CONTEXT_SENTINEL},
            collection_run_id=run.id if run is not None else None,
        )
        self.session.add(row)
        self.session.commit()
        return row

    def system_event(self) -> None:
        self.session.add(
            SystemEvent(
                component="collector",
                event_type="collection_failed",
                severity="error",
                message=f"{EVENT_SENTINEL} Traceback (most recent call last)",
                details={"exception": EVENT_SENTINEL, "url": "https://user:pass@example.com"},
            )
        )
        self.session.commit()


def populate_everything(ops: MarketOps) -> None:
    """Every kind of row, with every sentinel planted."""
    ops.market("binance", "BTC/USDT")
    run = ops.run("binance", "BTC/USDT", "1h", status="partial", error_code=None)
    ops.candles("binance", "BTC/USDT", "1h", [T0 + HOUR * i for i in range(3)], run=run)
    ops.issue("binance", "BTC/USDT", "1h", run=run, open_time=T0)
    ops.run("binance", "ETH/USDT", "1h", status="failed", error_code="market_data_unavailable")
    ops.issue("binance", "ETH/USDT", "1h", kind="stale_series", severity="warning")
    ops.system_event()
