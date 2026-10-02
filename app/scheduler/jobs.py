"""Concrete scheduled jobs (docs/phase-6.md S5.1, S22 step 8).

Step 8 adds exactly one job: **market-data collection**, which composes the
accepted Phase 2 ``collect_all`` with the accepted Step 5 runner. Nothing here
owns a lock, a claim, a transaction on the job tables or a retry. The runner
does all of that; this module decides only *what the job is* and *what its
outcome means*:

* **identity** - the job's configuration, including its cadence (S9.1), built
  from ``Settings`` by trusted code. No caller-supplied config exists;
* **the callable** - build the public exchange client, run one collection
  pass on a session of its own, close both;
* **the classification** - map the pass onto S10.1/S10.2.

Public collection never consults held-out TEST evidence, so its S2.1
classification is a constant here, not a configuration value and not something
a ``JobContext`` can carry. It still goes through ``HeldOutPolicy.guard`` so
that every concrete job has the same shape at the runner boundary.

There is no schedule, trigger or timer here - that is the Compose service
(step 13) - and no retry: the next fire time is a new logical job, and
Phase 2 resumes each series from its newest stored candle, so a failed pass is
caught up by the next one rather than re-run.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.collectors import CollectionSummary, PublicExchange, collect_all
from app.config import Settings
from app.database.base import utcnow
from app.database.identity import canonical_utc
from app.database.models import CollectionStatus, JobErrorClass, JobType
from app.scheduler.policy import HeldOutPolicy
from app.scheduler.runner import (
    JobContext,
    JobFailure,
    JobResult,
    RunReport,
    run_scheduled_job,
)

#: S2.1: public market-data collection never initiates a new held-out TEST
#: consultation. Fixed by trusted code; nothing a caller passes can change it.
COLLECTION_REQUIRES_NEW_TEST_CONSULTATION = False

#: Builds the public, credential-free exchange client for one pass. Injected so
#: tests never touch the network; production uses ``PublicExchange.create``.
ExchangeFactory = Callable[[Settings], PublicExchange]


class CollectionJobError(RuntimeError):
    """The collection job was asked to do something its contract forbids."""


def _text_tuple(name: str, value: object) -> tuple[str, ...]:
    if not isinstance(value, tuple) or not value:
        raise CollectionJobError(f"{name} must be a non-empty tuple")
    if not all(type(item) is str and item for item in value):
        raise CollectionJobError(f"{name} must contain non-empty strings")
    return value


@dataclass(frozen=True)
class CollectionJob:
    """What one collection job *is*: the identity its logical job key hashes.

    The cadence is part of it (S9.1): changing ``COLLECTION_INTERVAL_SECONDS``
    changes ``config_identity``, so a new cadence can never collide with an old
    logical job that happened to share a fire time. Every field is a string, a
    list of strings or an int - there is nothing here that could be a
    credential, and the Phase 2 settings schema has no field for one.
    """

    exchange_id: str
    symbols: tuple[str, ...]
    timeframes: tuple[str, ...]
    cadence_seconds: int

    def __post_init__(self) -> None:
        if type(self.exchange_id) is not str or not self.exchange_id:
            raise CollectionJobError("exchange_id must be a non-empty string")
        _text_tuple("symbols", self.symbols)
        _text_tuple("timeframes", self.timeframes)
        if type(self.cadence_seconds) is not int or self.cadence_seconds <= 0:
            raise CollectionJobError("cadence_seconds must be a positive integer")

    @classmethod
    def from_settings(cls, settings: Settings) -> CollectionJob:
        return cls(
            exchange_id=settings.exchange_id,
            symbols=tuple(settings.market_symbols),
            timeframes=tuple(settings.market_timeframes),
            cadence_seconds=settings.collection_interval_seconds,
        )

    def config(self) -> dict[str, Any]:
        """The canonical configuration handed to the runner (S8.4).

        List order is preserved on purpose: it is the order ``collect_all``
        walks, and S8.4 treats a reordered list as a different instruction.
        """
        return {
            "cadence_seconds": self.cadence_seconds,
            "exchange_id": self.exchange_id,
            "symbols": list(self.symbols),
            "timeframes": list(self.timeframes),
        }


def collection_result(
    summary: CollectionSummary, *, started: datetime, finished: datetime
) -> JobResult:
    """Map one collection pass onto the S10 failure semantics.

    * every series failed -> the source gave nothing usable:
      ``FAILED`` / ``upstream_unavailable`` (S10.1), raised as ``JobFailure``;
    * anything else -> ``SUCCEEDED``. ``partial`` is true when any series was
      PARTIAL *or* failed, because a gap stays a gap and says so (S10.2).

    Each series' own outcome - including the Phase 2 ``error_code`` of a
    failure - is recorded on its ``collection_runs`` row, which is where the
    detail belongs; ``window_start``/``window_end`` bound those rows'
    ``started_at``. ``collect_all`` does not expose run ids, so none is cited
    by id. The runner stores only the exception type for a failure, so the
    counts below are recorded for a successful pass only.
    """
    outcomes = summary.outcomes
    if not outcomes:
        # Settings requires at least one symbol and one timeframe, so an empty
        # pass means something upstream of this job is broken. Not a verdict.
        raise CollectionJobError("the collection pass attempted no series")
    failed = len(summary.failed)
    if failed == len(outcomes):
        raise JobFailure(JobErrorClass.UPSTREAM_UNAVAILABLE)
    partial = failed > 0 or any(
        outcome.status is CollectionStatus.PARTIAL for outcome in outcomes
    )
    elapsed_ms = int((finished - started).total_seconds() * 1000)
    return JobResult.succeeded(
        detail={
            "attempted": len(outcomes),
            "markets": len(outcomes) - failed,
            "rows": sum(outcome.fetched for outcome in outcomes),
            "candles": summary.stored,
            "partial": partial,
            "window_start": canonical_utc(started),
            "window_end": canonical_utc(finished),
            "duration_ms": max(0, elapsed_ms),
        }
    )


def run_collection_job(
    *,
    engine: Engine,
    session_factory: Callable[[], Session],
    scheduled_for: datetime,
    settings: Settings,
    exchange_factory: ExchangeFactory = PublicExchange.create,
    policy: HeldOutPolicy | None = None,
    correlation_id: str | None = None,
    now: Callable[[], datetime] = utcnow,
) -> RunReport:
    """Run the collection job for one canonical fire time, through the runner.

    ``scheduled_for`` is the trigger's fire time (S9.1) and must be
    timezone-aware: a naive value could mean any zone, and identity must not.

    The lifecycle is the accepted one, unchanged: lock -> claim + RUNNING
    commit -> held-out gate -> collection -> terminal close -> release. Under
    contention the runner returns ``NOT_RUN`` before the callback, so no
    exchange client is built and nothing is fetched.
    """
    if not isinstance(scheduled_for, datetime) or scheduled_for.utcoffset() is None:
        raise CollectionJobError("scheduled_for must be a timezone-aware fire time")
    job = CollectionJob.from_settings(settings)
    gate = HeldOutPolicy.from_settings(settings) if policy is None else policy
    if not isinstance(gate, HeldOutPolicy):
        raise CollectionJobError("policy must be a HeldOutPolicy")

    def collect(context: JobContext) -> JobResult:
        # The context is not consulted: what to collect comes from the same
        # trusted Settings that produced this job's identity.
        del context
        started = now()
        exchange = exchange_factory(settings)
        try:
            # A session of its own. Phase 2 commits each series in its own
            # short transaction; the runner's sessions are already closed.
            with session_factory() as session:
                summary = collect_all(session, exchange, settings=settings, now=started)
        finally:
            exchange.close()
        return collection_result(summary, started=started, finished=now())

    return run_scheduled_job(
        engine=engine,
        session_factory=session_factory,
        job_type=JobType.COLLECT_MARKET_DATA,
        scheduled_for=scheduled_for,
        config=job.config(),
        work=gate.guard(
            collect,
            requires_new_test_consultation=COLLECTION_REQUIRES_NEW_TEST_CONSULTATION,
        ),
        correlation_id=correlation_id,
        now=now,
    )
