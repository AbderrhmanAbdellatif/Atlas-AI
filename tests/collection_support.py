"""A scripted public venue for Step 8 collection-job tests. No network.

The fake stands in for the *CCXT client*, not for ``PublicExchange``: the real
wrapper still translates venue errors, validates series and describes markets,
so the job runs the exact production collection path.
"""
from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta

import ccxt
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.collectors import PublicExchange
from app.collectors.timeframes import to_milliseconds
from app.config import Settings

NOW = datetime(2026, 9, 27, 12, 30, tzinfo=UTC)
FIRE = datetime(2026, 9, 27, 12, 30, tzinfo=UTC)
SYMBOLS = ("BTC/USDT", "ETH/USDT")
VENUE_SECRET = "SYNTHETIC-STEP8-VENUE-SECRET"
HOUR_MS = 3_600_000


def settings_for(**overrides) -> Settings:
    values = dict(
        exchange_id="fakevenue", market_symbols=SYMBOLS, market_timeframes=("1h",),
        history_days=1, exchange_max_retries=0, exchange_retry_backoff_seconds=0.0,
        collection_interval_seconds=3600,
    )
    values.update(overrides)
    return Settings(_env_file=None, **values)


class FakeVenue:
    """The CCXT-client surface ``PublicExchange`` uses, scripted per symbol."""

    def __init__(self, *, now=NOW, fail=(), gap=(), on_fetch=None):
        self.id = "fakevenue"
        self.has = {"fetchOHLCV": True}
        self.timeframes = {"1h": "1h"}
        self.markets = {
            s: {"id": s.replace("/", ""), "symbol": s, "base": s.split("/")[0],
                "quote": s.split("/")[1], "type": "spot", "spot": True, "active": True}
            for s in SYMBOLS
        }
        self.now_ms = to_milliseconds(now)
        self.fail, self.gap, self.on_fetch = set(fail), set(gap), on_fetch
        self.fetches: list[str] = []
        self.closed = False

    def load_markets(self, reload=False):  # noqa: ARG002 - CCXT signature
        return self.markets

    def fetch_ohlcv(self, symbol, timeframe, since=None, limit=None):  # noqa: ARG002
        self.fetches.append(symbol)
        if self.on_fetch is not None:
            self.on_fetch(symbol)
        if symbol in self.fail:
            # A venue message that must never reach a log, detail or row.
            raise ccxt.NetworkError(f"venue down token={VENUE_SECRET}")
        start = -(-int(since) // HOUR_MS) * HOUR_MS
        rows = []
        t = start
        while t < self.now_ms and len(rows) < (limit or 1000):
            if not (symbol in self.gap and t == start + 5 * HOUR_MS):
                rows.append([t, 100.0, 110.0, 90.0, 105.0, 10.0])
            t += HOUR_MS
        return rows

    def close(self):
        self.closed = True


class VenueFactory:
    """``exchange_factory`` that records every client it built."""

    def __init__(self, **venue_kwargs):
        self.venue_kwargs = venue_kwargs
        self.built: list[FakeVenue] = []

    def __call__(self, settings: Settings) -> PublicExchange:
        venue = FakeVenue(**self.venue_kwargs)
        self.built.append(venue)
        return PublicExchange(venue, settings)


def crash_mid_collection(url: str, conn, fire_iso: str, started_iso: str) -> None:
    """Child process: commit RUNNING, report, then block inside the fetch."""
    from app.scheduler.jobs import run_collection_job

    engine = create_engine(url)
    started = datetime.fromisoformat(started_iso)

    def block(symbol):
        with engine.connect() as c:
            lock_pid = c.scalar(text(
                "SELECT pid FROM pg_locks WHERE locktype='advisory' AND granted "
                "AND database=(SELECT oid FROM pg_database WHERE datname=current_database())"))
        conn.send({"lock_pid": lock_pid, "symbol": symbol})
        time.sleep(300)

    run_collection_job(engine=engine, session_factory=sessionmaker(engine),
                       scheduled_for=datetime.fromisoformat(fire_iso), settings=settings_for(),
                       exchange_factory=VenueFactory(now=started, on_fetch=block),
                       correlation_id="step8-crash", now=lambda: started)


class Gate:
    """Hold the first fetch until released, so overlap is observed, not assumed."""

    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()

    def __call__(self, symbol):  # noqa: ARG002
        if not self.entered.is_set():
            self.entered.set()
            assert self.release.wait(30), "test never released the gate"


__all__ = ["FIRE", "NOW", "SYMBOLS", "VENUE_SECRET", "FakeVenue", "Gate", "VenueFactory",
           "crash_mid_collection", "settings_for", "timedelta"]
