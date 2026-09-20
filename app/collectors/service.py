"""Collection orchestration: fetch, validate, store, record.

The four steps are kept in that order and in that separation on purpose.
Fetching talks to the network, validation is pure, storage is the only thing
that writes, and recording makes the whole attempt auditable afterwards -
including the attempts that failed, which is what makes a suspicious number
in a Phase 5 report traceable back to the request that produced it.

A failure to collect one series never aborts the others: a venue can delist
a symbol or return an error for one market while serving the rest.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.collectors import repository
from app.collectors.exchange import ExchangeNotUsableError, PublicExchange
from app.collectors.ohlcv import OhlcvFetchError, fetch_closed_candles
from app.collectors.timeframes import timeframe_delta
from app.collectors.validation import (
    QualityIssue,
    check_freshness,
    summarise,
    validate_series,
)
from app.config import Settings, get_settings
from app.database.models import (
    CollectionStatus,
    DataQualityKind,
    DataQualitySeverity,
)
from app.errors import ErrorCode
from app.observability import get_logger

logger = get_logger(__name__)


@dataclass
class SeriesOutcome:
    """What collecting one series achieved, good or bad."""

    exchange: str
    symbol: str
    timeframe: str
    status: CollectionStatus
    fetched: int = 0
    stored: int = 0
    duplicates_skipped: int = 0
    pages: int = 0
    dropped_forming: int = 0
    rejected: int = 0
    issue_counts: dict[str, int] = field(default_factory=dict)
    error_code: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.status is not CollectionStatus.FAILED


@dataclass
class CollectionSummary:
    """The result of one pass over every configured series."""

    outcomes: list[SeriesOutcome] = field(default_factory=list)

    @property
    def stored(self) -> int:
        return sum(outcome.stored for outcome in self.outcomes)

    @property
    def failed(self) -> list[SeriesOutcome]:
        return [outcome for outcome in self.outcomes if not outcome.succeeded]

    @property
    def all_succeeded(self) -> bool:
        return not self.failed


def _default_since(
    session: Session,
    exchange_id: str,
    symbol: str,
    timeframe: str,
    settings: Settings,
    now: datetime,
) -> datetime:
    """Where to resume from.

    One interval before the newest stored candle, so a candle that was
    revised after we first read it is re-fetched; the unique constraint makes
    the overlap harmless. With nothing stored, reach back ``history_days``.
    """
    newest = repository.newest_open_time(session, exchange_id, symbol, timeframe)
    if newest is None:
        return now - timedelta(days=settings.history_days)
    return newest - timeframe_delta(timeframe)


def _malformed_issues(
    result: object, symbol: str, timeframe: str
) -> list[QualityIssue]:
    """Turn unreadable source rows into recorded quality issues.

    A row the venue sent but we could not parse is a data-quality fact about
    the source, so it belongs in the issue log next to gaps and bad OHLC -
    not raised as an exception that skips the run record entirely (P2-06).
    """
    return [
        QualityIssue(
            DataQualityKind.MALFORMED_ROW,
            DataQualitySeverity.REJECTED,
            f"unreadable row at page {row.page} index {row.index}: {row.reason}",
            None,
            {"symbol": symbol, "timeframe": timeframe, "page": row.page},
        )
        for row in getattr(result, "malformed", [])
    ]


def _status_for(
    issues: list[QualityIssue], *, truncated: bool
) -> CollectionStatus:
    """Apply the documented policy: any issue at all means not clean.

    The policy in the handoff says a run with a WARNING or a REJECTED issue
    is PARTIAL. The previous condition only looked at rejections, freshness
    and truncation, so a series with a recorded gap reported a clean
    SUCCEEDED (P2-05) - the hole was in the issue log and invisible in the
    run status, which is precisely the place a later phase would look.
    """
    if issues or truncated:
        return CollectionStatus.PARTIAL
    return CollectionStatus.SUCCEEDED


def collect_series(
    session: Session,
    exchange: PublicExchange,
    symbol: str,
    timeframe: str,
    *,
    settings: Settings | None = None,
    since: datetime | None = None,
    now: datetime | None = None,
) -> SeriesOutcome:
    """Collect one symbol/timeframe pair end to end.

    Every path out of this function leaves the CollectionRun in a terminal
    state. That is the point of the broad handler: an unexpected exception
    used to escape before ``finish_run``, leaving a run row that said
    "started" forever and, after the caller's rollback, no record of the
    attempt at all (P2-06).
    """
    settings = settings or get_settings()
    now = now or datetime.now(tz=UTC)
    exchange_id = exchange.id

    resume_from = since or _default_since(
        session, exchange_id, symbol, timeframe, settings, now
    )
    run = repository.start_run(
        session, exchange_id, symbol, timeframe, requested_since=resume_from
    )

    def fail(code: str, error_type: str) -> SeriesOutcome:
        """Record a failed attempt durably, then report it."""
        logger.warning(
            "series_collection_failed",
            component="collector",
            event_type="collection_failed",
            error_code=code,
            error_type=error_type,
        )
        # Roll back whatever the failed attempt left half-done, then write
        # the run record in a clean transaction so the failure is durable
        # rather than discarded with the rollback.
        session.rollback()
        failed_run = repository.start_run(
            session, exchange_id, symbol, timeframe, requested_since=resume_from
        )
        repository.finish_run(
            session, failed_run, status=CollectionStatus.FAILED, error_code=code
        )
        session.commit()
        return SeriesOutcome(
            exchange=exchange_id,
            symbol=symbol,
            timeframe=timeframe,
            status=CollectionStatus.FAILED,
            error_code=code,
        )

    try:
        exchange.validate_series(symbol, timeframe)
        repository.upsert_market(session, exchange.describe_market(symbol))

        result = fetch_closed_candles(
            exchange, symbol, timeframe, resume_from, now=now, settings=settings
        )
    except (OhlcvFetchError, ExchangeNotUsableError) as error:
        code = str(getattr(error, "code", ErrorCode.MARKET_DATA_REJECTED))
        return fail(code, type(error).__name__)
    except Exception as error:  # noqa: BLE001 - every attempt must terminate
        return fail(str(ErrorCode.MARKET_DATA_INVALID), type(error).__name__)

    try:
        report = validate_series(result.candles, timeframe, now=now)

        stored = repository.store_candles(
            session, exchange_id, report.accepted, run_id=run.id
        )

        issues = list(report.issues)
        issues.extend(_malformed_issues(result, symbol, timeframe))

        freshness = check_freshness(
            repository.newest_open_time(session, exchange_id, symbol, timeframe),
            timeframe,
            now=now,
            tolerance_intervals=settings.freshness_tolerance_intervals,
            symbol=symbol,
        )
        if freshness is not None:
            issues.append(freshness)

        repository.record_issues(
            session, exchange_id, symbol, timeframe, issues, run_id=run.id
        )

        status = _status_for(issues, truncated=result.truncated)

        repository.finish_run(
            session,
            run,
            status=status,
            candles_fetched=len(result.candles),
            candles_stored=stored.stored,
            duplicates_skipped=stored.duplicates_skipped,
            pages_fetched=result.pages,
        )
        session.commit()
    except Exception as error:  # noqa: BLE001 - every attempt must terminate
        return fail(str(ErrorCode.MARKET_DATA_INVALID), type(error).__name__)

    logger.info(
        "series_collected",
        component="collector",
        event_type="collection_finished",
    )

    return SeriesOutcome(
        exchange=exchange_id,
        symbol=symbol,
        timeframe=timeframe,
        status=status,
        fetched=len(result.candles),
        stored=stored.stored,
        duplicates_skipped=stored.duplicates_skipped,
        pages=result.pages,
        dropped_forming=result.dropped_forming,
        rejected=report.rejected_count + len(result.malformed),
        issue_counts=summarise(report),
    )


def collect_all(
    session: Session,
    exchange: PublicExchange,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> CollectionSummary:
    """Collect every configured series, continuing past individual failures."""
    settings = settings or get_settings()
    summary = CollectionSummary()

    for symbol in settings.market_symbols:
        for timeframe in settings.market_timeframes:
            try:
                outcome = collect_series(
                    session, exchange, symbol, timeframe, settings=settings, now=now
                )
            except Exception as error:  # noqa: BLE001 - isolate the series
                # collect_series already terminates its own run on every
                # known path; this is the backstop that keeps one series
                # from aborting the rest of the pass (P2-06).
                logger.error(
                    "series_isolated_after_failure",
                    component="collector",
                    event_type="series_isolated",
                    error_type=type(error).__name__,
                )
                session.rollback()
                outcome = SeriesOutcome(
                    exchange=exchange.id,
                    symbol=symbol,
                    timeframe=timeframe,
                    status=CollectionStatus.FAILED,
                    error_code=str(ErrorCode.MARKET_DATA_INVALID),
                )
            summary.outcomes.append(outcome)

    logger.info(
        "collection_pass_finished",
        component="collector",
        event_type="pass_finished",
    )
    return summary


@dataclass(frozen=True)
class SeriesHealth:
    """Whether one stored series is usable right now."""

    symbol: str
    timeframe: str
    candles: int
    newest_open_time: datetime | None
    stale: bool
    detail: str | None = None

    @property
    def usable(self) -> bool:
        return self.candles > 0 and not self.stale


def series_health(
    session: Session,
    exchange_id: str,
    *,
    settings: Settings | None = None,
    now: datetime | None = None,
) -> list[SeriesHealth]:
    """Report freshness per configured series, without fetching anything.

    Read-only, so it is safe for a health endpoint or a daily report: it
    answers "is what we already have good enough to analyse" rather than
    going to the network to find out.
    """
    settings = settings or get_settings()
    now = now or datetime.now(tz=UTC)

    health: list[SeriesHealth] = []
    for symbol in settings.market_symbols:
        for timeframe in settings.market_timeframes:
            newest = repository.newest_open_time(session, exchange_id, symbol, timeframe)
            count = repository.count_candles(session, exchange_id, symbol, timeframe)
            issue = check_freshness(
                newest,
                timeframe,
                now=now,
                tolerance_intervals=settings.freshness_tolerance_intervals,
                symbol=symbol,
            )
            health.append(
                SeriesHealth(
                    symbol=symbol,
                    timeframe=timeframe,
                    candles=count,
                    newest_open_time=newest,
                    stale=issue is not None,
                    detail=issue.detail if issue is not None else None,
                )
            )
    return health
