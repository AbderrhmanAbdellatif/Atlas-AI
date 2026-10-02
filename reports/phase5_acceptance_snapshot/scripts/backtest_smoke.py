"""Deterministic backtest smoke test, runnable inside the container.

What it proves, against whatever database ``DATABASE_URL`` points at:

1. the Phase 3 tables exist and accept a complete experiment;
2. the same configuration run twice produces **identical** metrics;
3. the stored experiment carries its dataset fingerprint and config hash;
4. the recorded orders all executed after the bar that produced them.

The candles it uses are **synthetic and clearly labelled** - the exchange id
is ``smoketest``, which no collector ever writes - so this cannot be confused
with, or contaminate, real market data. It is a deployment check, not a
research result, and it is meant for a disposable stack.

    python scripts/backtest_smoke.py            # exit 0 on success
    python scripts/backtest_smoke.py --json     # machine-readable summary
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.backtest import repository
from app.backtest.config import BacktestConfig
from app.backtest.service import run_experiment
from app.collectors.ohlcv import Candle
from app.collectors.repository import store_candles
from app.config import get_settings
from app.database.models import ExperimentStatus, OhlcvCandle
from app.database.session import session_scope
from app.strategies.baselines import MovingAverageCrossover

EXCHANGE = "smoketest"
SYMBOL = "BTC/USDT"
TIMEFRAME = "1h"
START = datetime(2026, 1, 1, tzinfo=UTC)
PRICES = (
    "100", "101", "102", "103", "104", "103", "102", "101",
    "100", "105", "110", "108", "106", "112", "115", "113",
    "111", "118", "120", "119",
)
NOW = START + (len(PRICES) + 1) * timedelta(hours=1)

CONFIG = BacktestConfig(
    initial_capital=Decimal(1000),
    fee_bps=Decimal(10),
    slippage_bps=Decimal(5),
    min_order_quote=Decimal(1),
)


def synthetic_candles() -> list[Candle]:
    candles = []
    for index, price in enumerate(PRICES):
        value = Decimal(price)
        candles.append(
            Candle(
                symbol=SYMBOL,
                timeframe=TIMEFRAME,
                open_time=START + index * timedelta(hours=1),
                open=value,
                high=value + Decimal(1),
                low=value - Decimal(1),
                close=value,
                volume=Decimal(1),
            )
        )
    return candles


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print a JSON summary")
    arguments = parser.parse_args()

    settings = get_settings()
    strategy = MovingAverageCrossover(fast=2, slow=4)
    checks: list[dict[str, object]] = []

    with session_scope(settings) as session:
        existing = session.execute(
            select(OhlcvCandle).where(OhlcvCandle.exchange == EXCHANGE)
        ).scalars().all()
        if len(existing) < len(PRICES):
            store_candles(session, EXCHANGE, synthetic_candles())
        session.flush()

        first = run_experiment(
            session,
            strategy,
            exchange=EXCHANGE,
            symbol=SYMBOL,
            timeframe=TIMEFRAME,
            config=CONFIG,
            now=NOW,
        )
        second = run_experiment(
            session,
            strategy,
            exchange=EXCHANGE,
            symbol=SYMBOL,
            timeframe=TIMEFRAME,
            config=CONFIG,
            now=NOW,
        )

        checks.append(
            {
                "name": "experiment-completed",
                "passed": first.status is ExperimentStatus.COMPLETED,
                "status": str(first.status),
            }
        )
        checks.append(
            {
                "name": "deterministic-metrics",
                "passed": first.metrics == second.metrics
                and first.config_hash == second.config_hash
                and first.dataset_fingerprint == second.dataset_fingerprint,
                "total_return": str(first.metrics.total_return) if first.metrics else None,
            }
        )
        checks.append(
            {
                "name": "separate-immutable-rows",
                "passed": first.experiment_id != second.experiment_id,
            }
        )

        stored = repository.load_experiment(session, first.experiment_id)
        orders = repository.orders_of(session, stored) if stored else []
        checks.append(
            {
                "name": "persisted-with-orders",
                "passed": stored is not None
                and len(orders) == stored.orders_count > 0,
                "orders": len(orders),
            }
        )
        checks.append(
            {
                "name": "fills-after-signals",
                "passed": all(
                    order.execution_bar_open_time is None
                    or order.execution_bar_open_time > order.signal_bar_open_time
                    for order in orders
                ),
            }
        )
        checks.append(
            {
                "name": "simulation-only",
                "passed": bool(stored and stored.simulated) and settings.dry_run_only is True,
            }
        )

    summary = {
        "database": settings.safe_dump()["database_url"],
        "experiment_id": first.experiment_id,
        "dataset_fingerprint": first.dataset_fingerprint,
        "config_hash": first.config_hash,
        "checks": checks,
        "passed": all(bool(check["passed"]) for check in checks),
    }
    if arguments.json:
        print(json.dumps(summary, indent=2))
    else:
        for check in checks:
            print(f"{'PASS' if check['passed'] else 'FAIL'}  {check['name']}")
        print(f"experiment {summary['experiment_id']} fingerprint {first.dataset_fingerprint}")
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
