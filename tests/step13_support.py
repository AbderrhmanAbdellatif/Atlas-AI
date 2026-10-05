"""Step 13 fixtures: scheduler settings, pipeline evidence, and child processes.

Everything external is fake: the public venue is the Step 8 ``FakeVenue``, and
Telegram is the Step 11 ``FakeTelegram`` (an ``httpx.MockTransport``). Child
processes are importable here so ``spawn`` can start them.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text, update
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.database.models import OhlcvCandle
from tests.collection_support import VenueFactory
from tests.delivery_support import FakeTelegram, config
from tests.phase3_helpers import EXCHANGE, NOW
from tests.phase5_helpers import AS_OF, CONFIG, add_collection_run, research_history

#: The fire every pipeline test uses: after every research window, so a report's
#: as_of (= the fire time) is never before its evidence.
FIRE = AS_OF
#: Runner and research clock: after the seeded candles.
CLOCK = NOW
CADENCE = 86_400


def scheduler_settings(**overrides: Any) -> Settings:
    """Enabled scheduler settings with a fake-venue market that research does not read."""
    values: dict[str, Any] = dict(
        exchange_id=EXCHANGE, market_symbols=("ETH/USDT",), market_timeframes=("1h",),
        history_days=1, exchange_max_retries=0, exchange_retry_backoff_seconds=0.0,
        backtest_initial_capital=CONFIG.initial_capital, backtest_fee_bps=CONFIG.fee_bps,
        backtest_slippage_bps=CONFIG.slippage_bps,
        backtest_min_order_quote=CONFIG.min_order_quote,
        scheduler_enabled=True, scheduler_pipeline_interval_seconds=CADENCE,
        scheduler_reconciliation_interval_seconds=600,
        scheduler_attempt_lease_seconds=3600, scheduler_longest_expected_job_seconds=1800,
    )
    values.update(overrides)
    return Settings(_env_file=None, **values)


def seed_pipeline_rule(session: Session) -> dict[str, Any]:
    """An accepted rule with no evaluations yet, and the candle lineage suitability reads."""
    history = research_history(session, roles=())
    run = add_collection_run(session)
    session.execute(update(OhlcvCandle).values(collection_run_id=run.id))
    session.commit()
    return history


def pipeline_settings(history: dict[str, Any], **overrides: Any) -> Settings:
    stored = history["proposal"].stored
    return scheduler_settings(
        scheduler_research_jobs=f"{stored.specification_id}:{stored.version}:development",
        scheduler_report_jobs=f"{history['specification_hash']}:development",
        scheduler_delivery_recipients="ops", **overrides)


def make_service(url: str, settings: Settings, *, fake: FakeTelegram | None = None,
                 venue: VenueFactory | None = None):
    from app.scheduler.service import SchedulerService, scheduler_engine

    # The production pool shape, never a test-specific one (P7 step 5B2: a
    # larger helper pool once hid a production pool exhaustion).
    engine = scheduler_engine(url)
    service = SchedulerService(settings, engine=engine, session_factory=sessionmaker(engine),
                               exchange_factory=venue or VenueFactory(now=CLOCK),
                               delivery_config=config(fake or FakeTelegram()),
                               clock=lambda: CLOCK)
    return service, engine


def _lock_pid(engine) -> int:
    with engine.connect() as c:
        return c.scalar(text(
            "SELECT pid FROM pg_locks WHERE locktype='advisory' AND granted "
            "AND database=(SELECT oid FROM pg_database WHERE datname=current_database()) "
            "ORDER BY pid LIMIT 1"))


def service_child(url: str, conn, settings_kwargs: dict[str, Any], mode: str) -> None:
    """Child process running a real SchedulerService.

    ``boot``  - start (boot hook + APScheduler), report registered jobs, stop on request;
    ``fire``  - start, wait for "fire", run one explicit fire, report outcomes, stop;
    ``block:<stage>`` - start, then fire with ``<stage>`` blocking forever (to be killed).
    """
    from app.evaluation import report as phase5_report
    from app.scheduler import research_jobs

    settings = Settings(_env_file=None, **settings_kwargs)
    venue = VenueFactory(now=CLOCK)
    fake = FakeTelegram()
    engine_holder: dict[str, Any] = {}

    def block(*args, **kwargs):  # noqa: ARG001
        conn.send({"event": "blocked", "lock_pid": _lock_pid(engine_holder["engine"])})
        time.sleep(600)

    if mode == "block:collection":
        venue = VenueFactory(now=CLOCK, on_fetch=block)
    elif mode == "block:research":
        research_jobs.evaluate_specification = block
    elif mode == "block:report":
        phase5_report.build_evaluation_report = block
    elif mode == "block:delivery":
        fake = FakeTelegram([lambda request: block()])
    service, engine = make_service(url, settings, fake=fake, venue=venue)
    engine_holder["engine"] = engine
    if mode == "boot":
        stop = threading.Event()
        runner = threading.Thread(target=service.run, args=(stop,), daemon=True)
        runner.start()
        deadline = time.monotonic() + 30
        while service.scheduler is None and time.monotonic() < deadline:
            time.sleep(0.05)
        jobs = sorted(job.id for job in service.scheduler.get_jobs())
        conn.send({"event": "started", "jobs": jobs})
        conn.recv()  # "stop"
        stop.set()
        runner.join(30)
        conn.send({"event": "stopped", "alive": runner.is_alive()})
        return
    service.start()
    try:
        if mode == "fire":
            conn.send({"event": "ready"})
            fire = datetime.fromisoformat(conn.recv())
            run = service.fire_pipeline(fire)
            conn.send({"event": "fired", "stages": [
                (name, outcome if isinstance(outcome, str) else outcome.outcome.value)
                for name, outcome in run.stages], "requests": len(fake.requests)})
        else:
            service.fire_pipeline(FIRE)
    finally:
        service.stop()
        engine.dispose()


def settings_kwargs(settings: Settings) -> dict[str, Any]:
    """The explicitly set fields of ``settings``, picklable for a child process."""
    return {name: getattr(settings, name) for name in settings.model_fields_set}


def later(hours: int = 3) -> datetime:
    return CLOCK + timedelta(hours=hours)
