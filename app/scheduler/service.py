"""The scheduler service: APScheduler, trusted job registration, the boot hook (S7, S9.9).

``python -m app.scheduler.service`` - the one scheduling authority (S7, S7.1).
The API process never imports this module (S17); nothing here is started by
importing it.

**What it owns.** APScheduler, the registration of two trusted jobs, and the
process lifecycle. **What it does not.** Collection, research, reports,
formatting, delivery, the held-out policy, locks, claims, attempts and
reconciliation are all the accepted Step 3-12 code, called unchanged.

* **Configuration** is read from ``Settings`` and validated *before* anything
  starts (:class:`SchedulerConfig`). A bad value refuses to start; nothing
  partial runs. ``main`` parses ``Settings`` inside the same type-only
  boundary, so a parsing error is refused the same way (exit 2) and its
  rejected input is never rendered.
* **Fire times** come from APScheduler. :class:`FireTimeExecutor` hands each
  job the trigger's own scheduled run time, which becomes the canonical UTC
  ``scheduled_for`` of every stage (S9.1). The interval grid is anchored at a
  fixed instant, so a fire time is the same on every host and every restart.
* **Overlap and misfires** (S3): ``max_instances=1`` (an overlapping tick is
  dropped, never queued), ``coalesce=True`` (a backlog collapses to its latest
  fire) and ``misfire_grace_time`` (a fire older than the grace is not run).
  An exception from the work - any ``BaseException`` - is logged by type and
  becomes an error event; it is never handed to APScheduler's ``exc_info``
  logging. These are conveniences: the runner's advisory lock is the correctness
  authority across processes (S9.6), so a second service gets ``NOT_RUN``.
  Fires missed while the service was down are not replayed; the next fire is
  a new logical job, and collection resumes from its newest candle.
* **Boot hook** (S10.1): before the first fire, the Step 7 library closes stale
  ``RUNNING`` attempts - one bounded page at a time - and executes nothing.
  The same library then runs on its own cadence.
* **Shutdown** stops the scheduler, waits for the running fire to finish, and
  disposes the engine. SIGINT/SIGTERM (SIGBREAK on Windows) trigger it.
"""

from __future__ import annotations

import concurrent.futures
import signal
import sys
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apscheduler.events import (
    EVENT_JOB_ERROR,
    EVENT_JOB_EXECUTED,
    EVENT_JOB_MISSED,
    JobExecutionEvent,
)
from apscheduler.executors.base import BaseExecutor
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.collectors import PublicExchange
from app.config import Settings
from app.database.base import utcnow
from app.observability import get_logger
from app.reporting.delivery import DeliveryConfig, delivery_config_from_settings
from app.scheduler.locks import BACKEND_POSTGRESQL
from app.scheduler.manual_research import ConsumerTick, consume_one_manual_request
from app.scheduler.pipeline import PipelineError, PipelinePlan, run_pipeline
from app.scheduler.policy import HeldOutPolicy
from app.scheduler.reconciliation import AttemptLease, reconcile_stale_attempts
from app.scheduler.research_jobs import (
    ReportJob,
    ResearchJob,
    ScheduledJobDefinitionError,
)

logger = get_logger(__name__)

#: The interval grid's origin. Fixed, so fire times are host- and restart-independent.
SCHEDULE_ANCHOR = datetime(2000, 1, 1, tzinfo=UTC)
PIPELINE_JOB_ID = "atlas.pipeline"
RECONCILIATION_JOB_ID = "atlas.reconciliation"
#: Phase 7 step 5B2: one queued manual research request per tick.
MANUAL_RESEARCH_JOB_ID = "atlas.manual-research"
#: Bound on reconciliation pages per pass; each page is the Step 7 bounded page.
#: The service's own connection pool (Phase 7 step 5B2). Sized from the jobs it
#: can run, not guessed: the executor runs at most two jobs at once
#: (``EXECUTOR_WORKERS``), and the two heaviest - a manual research run (consumer
#: lock + runner lock + session) and a pipeline delivery stage (runner lock +
#: delivery lock + session) - hold three connections each. Six, and no
#: overflow, so a seventh is never silently opened. docs/phase-7.md Step 5B2.
SCHEDULER_POOL_SIZE = 6
SCHEDULER_POOL_MAX_OVERFLOW = 0
#: Concurrent executor jobs. The pool size above is derived from it.
EXECUTOR_WORKERS = 2


def scheduler_engine(url: str, **options: Any) -> Engine:
    """The scheduler service's engine, with its production pool shape.

    ``options`` may add driver or timeout settings; the pool size and overflow
    are fixed here, and tests build their service engines through this too.
    """
    for fixed in ("pool_size", "max_overflow", "poolclass"):
        if fixed in options:
            raise SchedulerConfigurationError(f"{fixed} is fixed by the scheduler service")
    return create_engine(url, pool_size=SCHEDULER_POOL_SIZE,
                         max_overflow=SCHEDULER_POOL_MAX_OVERFLOW, pool_pre_ping=True, **options)


MAX_RECONCILIATION_PAGES = 100
RECONCILIATION_PAGE = 100


class SchedulerConfigurationError(ValueError):
    """The scheduler was configured in a way it refuses to start with."""


def _entries(text: str) -> list[list[str]]:
    return [part.strip().split(":") for part in text.split(",") if part.strip()]


def _research_jobs(text: str, cadence: int) -> tuple[ResearchJob, ...]:
    jobs = []
    for fields in _entries(text):
        if len(fields) != 3 or not fields[1].isascii() or not fields[1].isdecimal():
            raise SchedulerConfigurationError(
                "SCHEDULER_RESEARCH_JOBS entries are specification_id:version:role")
        jobs.append(ResearchJob(fields[0], int(fields[1]), fields[2], cadence))
    return tuple(jobs)


def _report_jobs(text: str, cadence: int) -> tuple[ReportJob, ...]:
    jobs = []
    for fields in _entries(text):
        if len(fields) != 2:
            raise SchedulerConfigurationError(
                "SCHEDULER_REPORT_JOBS entries are specification_hash:role")
        jobs.append(ReportJob(fields[0], fields[1], cadence))
    return tuple(jobs)


@dataclass(frozen=True)
class SchedulerConfig:
    """Everything the service will run, validated before it starts."""

    timezone: str
    plan: PipelinePlan
    reconciliation_interval_seconds: int
    misfire_grace_seconds: int
    lease: AttemptLease

    @classmethod
    def from_settings(
        cls, settings: Settings, *, delivery_config: DeliveryConfig | None
    ) -> SchedulerConfig:
        if not settings.scheduler_enabled:
            raise SchedulerConfigurationError("the scheduler is not enabled")
        try:
            ZoneInfo(settings.scheduler_timezone)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise SchedulerConfigurationError("SCHEDULER_TIMEZONE is not a known zone") from error
        cadence = settings.scheduler_pipeline_interval_seconds
        if cadence is None:
            raise SchedulerConfigurationError("SCHEDULER_PIPELINE_INTERVAL_SECONDS is required")
        reconcile = settings.scheduler_reconciliation_interval_seconds
        if reconcile is None:
            raise SchedulerConfigurationError(
                "SCHEDULER_RECONCILIATION_INTERVAL_SECONDS is required")
        try:
            lease = AttemptLease.from_settings(settings)
        except Exception as error:
            raise SchedulerConfigurationError(
                "the reconciliation lease is not configured") from error
        # No cadence-vs-lease rule is needed: a live runner holds its advisory
        # lock, so Step 7 refuses (lock_not_acquired) however old its attempt is.
        try:
            research = _research_jobs(settings.scheduler_research_jobs, cadence)
            reports = _report_jobs(settings.scheduler_report_jobs, cadence)
        except ScheduledJobDefinitionError as error:
            raise SchedulerConfigurationError(f"invalid job definition: {error}") from error
        names = tuple(part.strip() for part in settings.scheduler_delivery_recipients.split(",")
                      if part.strip())
        if names and delivery_config is None:
            raise SchedulerConfigurationError(
                "delivery recipients are configured but Telegram delivery is disabled")
        unknown = [name for name in names if delivery_config.allowlist.get(name) is None] \
            if names else []
        if unknown:
            raise SchedulerConfigurationError(
                f"{len(unknown)} delivery recipient name(s) are not on the allowlist")
        try:
            plan = PipelinePlan(cadence_seconds=cadence,
                                collection=settings.scheduler_collection_enabled,
                                research=research, reports=reports, recipients=names)
        except (ValueError, PipelineError) as error:
            raise SchedulerConfigurationError("invalid pipeline plan") from error
        return cls(timezone=settings.scheduler_timezone, plan=plan,
                   reconciliation_interval_seconds=reconcile,
                   misfire_grace_seconds=settings.scheduler_misfire_grace_seconds, lease=lease)


class ScheduledWorkError(Exception):
    """What an error event carries instead of the job's own exception.

    Its only content is the original exception's type name, so no listener or
    future logging path can ever reach the original message (S16).
    """


def _safe_error_event(job, jobstore_alias, run_time, error: BaseException) -> JobExecutionEvent:
    return JobExecutionEvent(EVENT_JOB_ERROR, job.id, jobstore_alias, run_time,
                             exception=ScheduledWorkError(type(error).__name__), traceback=None)


def run_with_fire_times(job, jobstore_alias, run_times, logger_name) -> list[JobExecutionEvent]:
    """APScheduler's ``run_job``, except the job receives its scheduled run time.

    The misfire rule is APScheduler's own. The differences besides the
    argument are about what reaches a log (S16):

    * an exception is reported by *type*, never by message or traceback;
    * like APScheduler's ``run_job``, *any* ``BaseException`` from the work -
      ``KeyboardInterrupt`` and ``SystemExit`` included - becomes an error
      event and this function returns normally. It is never re-raised into
      the thread pool, whose completion path would hand the exception object
      to APScheduler's ``exc_info`` logging. The work itself has already seen
      the exception: the runner closed its attempt ``FAILED`` and released its
      lock before the exception left it, and the pipeline ran no later stage.
      A ``BaseException`` also ends this batch: later coalesced run times are
      not run, as when it propagated.
    """
    events = []
    for run_time in run_times:
        if job.misfire_grace_time is not None:
            late = datetime.now(UTC) - run_time
            if late > timedelta(seconds=job.misfire_grace_time):
                events.append(JobExecutionEvent(EVENT_JOB_MISSED, job.id, jobstore_alias,
                                                run_time))
                logger.warning("scheduler.fire_missed", component="scheduler",
                               scheduled_for=run_time.astimezone(UTC).isoformat())
                continue
        try:
            value = job.func(run_time, *job.args, **job.kwargs)
        except BaseException as error:
            events.append(_safe_error_event(job, jobstore_alias, run_time, error))
            logger.error("scheduler.fire_failed", component="scheduler",
                         error_type=type(error).__name__)
            traceback.clear_frames(error.__traceback__)
            if not isinstance(error, Exception):
                break
        else:
            events.append(JobExecutionEvent(EVENT_JOB_EXECUTED, job.id, jobstore_alias,
                                            run_time, retval=value))
    return events


class FireTimeExecutor(BaseExecutor):
    """A thread-pool executor whose jobs receive APScheduler's scheduled run time."""

    def __init__(self, max_workers: int = 2) -> None:
        super().__init__()
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)

    def _do_submit_job(self, job, run_times) -> None:
        def done(future: concurrent.futures.Future) -> None:
            # ``run_with_fire_times`` returns normally for any failure of the
            # work; an exception here is a fault outside it. Either way the
            # instance count is released exactly once and nothing but the
            # exception type is logged.
            if future.cancelled():
                self._run_job_error(job.id, None, None)
            elif (error := future.exception()) is not None:
                self._run_job_error(job.id, error, None)
            else:
                self._run_job_success(job.id, future.result())

        future = self._pool.submit(run_with_fire_times, job, job._jobstore_alias, run_times,
                                   self._logger.name)
        future.add_done_callback(done)

    def _run_job_error(self, job_id, exc, traceback=None) -> None:
        """Release the instance count; log the type only - never ``exc_info``.

        Replaces APScheduler's ``BaseExecutor._run_job_error``, which logs the
        exception with ``exc_info`` and so its message (S16).
        """
        with self._lock:
            self._instances[job_id] -= 1
            if self._instances[job_id] == 0:
                del self._instances[job_id]
        logger.error("scheduler.fire_failed", component="scheduler",
                     error_type=type(exc).__name__ if exc is not None else "CancelledError")

    def shutdown(self, wait: bool = True) -> None:
        self._pool.shutdown(wait)


ExchangeFactory = Callable[[Settings], PublicExchange]
_FROM_SETTINGS: Any = object()


class SchedulerService:
    """The process: validate, reconcile, schedule, and stop cleanly."""

    def __init__(
        self,
        settings: Settings,
        *,
        engine: Engine | None = None,
        session_factory: Callable[[], Session] | None = None,
        exchange_factory: ExchangeFactory = PublicExchange.create,
        delivery_config: DeliveryConfig | None = _FROM_SETTINGS,
        policy: HeldOutPolicy | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        # Everything is validated here, before an engine connects or a timer exists.
        self.settings = settings
        self.delivery_config = (delivery_config_from_settings(settings)
                                if delivery_config is _FROM_SETTINGS else delivery_config)
        self.config = SchedulerConfig.from_settings(settings,
                                                    delivery_config=self.delivery_config)
        self.policy = HeldOutPolicy.from_settings(settings) if policy is None else policy
        self.exchange_factory = exchange_factory
        self.clock = clock
        self._owns_engine = engine is None
        self.engine = engine if engine is not None else scheduler_engine(settings.database_url)
        if self.engine.dialect.name != BACKEND_POSTGRESQL:
            if self._owns_engine:
                self.engine.dispose()
            raise SchedulerConfigurationError(
                "the scheduler service needs PostgreSQL: advisory locks are its exclusion")
        self.session_factory = session_factory or sessionmaker(self.engine)
        self.scheduler: BackgroundScheduler | None = None

    # --- the boot hook and the reconciliation cadence (S10.1) -------------------------

    def reconcile(self, *, as_of: datetime | None = None) -> tuple[int, int]:
        """Close stale RUNNING attempts through Step 7, page by bounded page.

        Returns (reconciled, refused). Executes nothing; re-entry is the next fire.
        """
        when = self.clock() if as_of is None else as_of
        reconciled = refused = 0
        after = 0
        for _ in range(MAX_RECONCILIATION_PAGES):
            page = reconcile_stale_attempts(engine=self.engine, lease=self.config.lease,
                                            as_of=when, after_id=after,
                                            limit=RECONCILIATION_PAGE)
            if not page:
                break
            for result in page:
                if result.outcome.value == "reconciled":
                    reconciled += 1
                else:
                    refused += 1
            after = max(result.attempt_id for result in page)
        logger.info("scheduler.reconciled", component="scheduler",
                    reconciled=reconciled, refused=refused)
        return reconciled, refused

    def fire_pipeline(self, scheduled_for: datetime):
        return run_pipeline(engine=self.engine, session_factory=self.session_factory,
                            settings=self.settings, plan=self.config.plan,
                            scheduled_for=scheduled_for, exchange_factory=self.exchange_factory,
                            delivery_config=self.delivery_config, policy=self.policy,
                            now=self.clock)

    def fire_reconciliation(self, scheduled_for: datetime) -> tuple[int, int]:
        del scheduled_for  # the lease is judged against the clock, not the grid
        return self.reconcile()

    def fire_manual_research(self, scheduled_for: datetime) -> ConsumerTick:
        """One queued manual research request, if any (Phase 7 step 5B2).

        The tick's own time is not the run's identity: a manual run's fire time
        is the instant its request was recorded, read from the row.
        """
        del scheduled_for
        return consume_one_manual_request(engine=self.engine,
                                          session_factory=self.session_factory,
                                          settings=self.settings, policy=self.policy,
                                          now=self.clock)

    # APScheduler checks a job's signature against the arguments given at
    # registration; the fire time arrives at run time, from FireTimeExecutor.
    # So the registered callables take it with a default, and refuse to run
    # without one rather than inventing a time.
    def _on_pipeline_fire(self, scheduled_for: datetime | None = None):
        if scheduled_for is None:
            raise SchedulerConfigurationError("a pipeline fire needs its scheduled time")
        return self.fire_pipeline(scheduled_for)

    def _on_reconciliation_fire(self, scheduled_for: datetime | None = None):
        if scheduled_for is None:
            raise SchedulerConfigurationError("a reconciliation fire needs its scheduled time")
        return self.fire_reconciliation(scheduled_for)

    def _on_manual_research_fire(self, scheduled_for: datetime | None = None):
        if scheduled_for is None:
            raise SchedulerConfigurationError("a manual research fire needs its scheduled time")
        return self.fire_manual_research(scheduled_for)

    # --- APScheduler --------------------------------------------------------------------

    def build_scheduler(self) -> BackgroundScheduler:
        scheduler = BackgroundScheduler(
            timezone=ZoneInfo(self.config.timezone),
            executors={"default": FireTimeExecutor(max_workers=EXECUTOR_WORKERS)},
            job_defaults={"coalesce": True, "max_instances": 1,
                          "misfire_grace_time": self.config.misfire_grace_seconds},
        )
        scheduler.add_job(self._on_pipeline_fire, IntervalTrigger(
            seconds=self.config.plan.cadence_seconds, start_date=SCHEDULE_ANCHOR, timezone=UTC),
            id=PIPELINE_JOB_ID, name="pipeline", replace_existing=True)
        scheduler.add_job(self._on_reconciliation_fire, IntervalTrigger(
            seconds=self.config.reconciliation_interval_seconds, start_date=SCHEDULE_ANCHOR,
            timezone=UTC), id=RECONCILIATION_JOB_ID, name="reconciliation",
            replace_existing=True)
        # Same executor, same defaults (max_instances=1, coalesce=True): a
        # research run longer than the poll interval drops the overlapping
        # ticks in this process, and the consumer lock covers other processes.
        scheduler.add_job(self._on_manual_research_fire, IntervalTrigger(
            seconds=self.settings.scheduler_manual_research_poll_seconds,
            start_date=SCHEDULE_ANCHOR, timezone=UTC), id=MANUAL_RESEARCH_JOB_ID,
            name="manual-research", replace_existing=True)
        return scheduler

    def start(self) -> None:
        """The boot hook: reconcile first, then start the timers."""
        self.reconcile()
        scheduler = self.build_scheduler()
        try:
            scheduler.start()
        except BaseException:
            # Published only once started, so ``stop`` never sees a scheduler
            # that did not start; anything it did start is shut down here.
            if getattr(scheduler, "running", False):
                try:
                    scheduler.shutdown(wait=False)
                except Exception as cleanup:
                    logger.error("scheduler.stop_failed", component="scheduler",
                                 error_type=type(cleanup).__name__)
            raise
        self.scheduler = scheduler
        logger.info("scheduler.started", component="scheduler",
                    jobs=len(self.scheduler.get_jobs()))

    def stop(self) -> None:
        if self.scheduler is not None:
            self.scheduler.shutdown(wait=True)
            self.scheduler = None
        if self._owns_engine:
            self.engine.dispose()
        logger.info("scheduler.stopped", component="scheduler")

    def run(self, stop: threading.Event | None = None) -> None:
        """Run until ``stop`` is set (or a signal arrives), then stop cleanly."""
        stop = stop or threading.Event()
        _install_signal_handlers(stop)
        try:
            self.start()
            while not stop.wait(1.0):
                pass
        finally:
            self.stop()


def _install_signal_handlers(stop: threading.Event) -> None:
    if threading.current_thread() is not threading.main_thread():
        return
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: stop.set())


#: The startup refusals a log may name. Anything else is reported as
#: ``unexpected``: a type name is code, but the contract names the vocabulary.
STARTUP_REFUSAL_TYPES = frozenset({
    "ValidationError", "SettingsError", "SchedulerConfigurationError",
    "DeliveryConfigurationError", "ScheduledJobDefinitionError", "PipelineError",
    "ValueError", "TypeError",
})


def _refusal_type(error: BaseException) -> str:
    name = type(error).__name__
    return name if name in STARTUP_REFUSAL_TYPES else "unexpected"


def _load_settings() -> tuple[Settings | None, str | None]:
    """Settings, or the refusal type. The error is never rendered (S16).

    Pydantic's ``ValidationError`` text carries each rejected ``input_value``,
    so a credential typed into the wrong variable would be echoed by a
    traceback. Only its type name leaves this function.
    """
    from app.config import get_settings

    try:
        return get_settings(), None
    except Exception as error:
        return None, _refusal_type(error)


def _refuse(stage: str, error_type: str) -> int:
    logger.error("scheduler.refused_to_start", component="scheduler", stage=stage,
                 error_type=error_type)
    return 2


def main(argv: list[str] | None = None) -> int:
    """``python -m app.scheduler.service``.

    Exit 2 when configuration is refused - at Settings parsing or at service
    validation, both inside the same type-only boundary, before any engine or
    timer exists. Exit 1 when a valid service fails to start or run.
    """
    del argv
    from app.observability import configure_logging

    settings, refused = _load_settings()
    if settings is None:
        # No validated Settings exist to configure logging from; the defaults
        # are used, without reading the environment that was just refused.
        configure_logging(Settings.model_construct())
        return _refuse("settings", refused)
    configure_logging(settings)
    if not settings.scheduler_enabled:
        # Idle, not exiting: under ``restart: unless-stopped`` an exit would loop.
        logger.info("scheduler.disabled", component="scheduler")
        stop = threading.Event()
        _install_signal_handlers(stop)
        while not stop.wait(5.0):
            pass
        return 0
    try:
        service = SchedulerService(settings)
    except Exception as error:
        return _refuse("service", _refusal_type(error))
    try:
        service.run()
    except Exception as error:
        # e.g. the database is unreachable at the boot reconciliation. Its
        # message may name connection details, so only the type is logged.
        # ``run`` has already stopped the service.
        logger.error("scheduler.failed", component="scheduler", error_type=type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - process entry point
    sys.exit(main())
