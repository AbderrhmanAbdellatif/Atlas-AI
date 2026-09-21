"""Is a window fit to draw a conclusion from? Three answers, and no repairs.

Phase 2 records defects and never fixes them: "a gap stays a gap and becomes
a `MISSING_INTERVAL` row; an inconsistent candle is rejected rather than
corrected" (docs/phase-2.md §3). It left one question open - "whether a hole
is an outage or a delisting is a judgement for Phase 5's evaluation work"
(§5.8) - and this module answers it in the only honest way available: by
classifying what was *recorded*, and by saying `UNKNOWN` about the cause
when the record does not contain one.

Three rules, and they are the whole module:

1. **No thresholds.** The judgement is a function of recorded severities and
   statuses. There is no fraction, no tolerance and no tunable number, so
   two reviewers reading the same rows must reach the same judgement.
2. **Classify, never mutate.** Nothing here fetches, backfills or repairs.
   The module cannot: it has no collector, no network and no writer.
3. **Absence of evidence is not evidence of absence.** A window the stored
   candles do not *cover* is `UNUSABLE` - not `USABLE` because a few bars
   happen to fall inside it, which was P5-07. Coverage is counted exactly,
   against the intervals the timeframe implies; it is not a threshold.
4. **The window is half-open**, `[start, end)`, like every other window in
   the system. An issue at exactly `end` belongs to the next window.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backtest.config import canonical_utc_text
from app.collectors.timeframes import timeframe_delta
from app.database.models import CollectionRun, CollectionStatus, DataQualityIssue
from app.tracking.provenance import candle_count


def expected_intervals(timeframe: str, start: datetime, end: datetime) -> int:
    """How many candles a half-open window contains when fully covered.

    Exact arithmetic on the timeframe, not a tolerance: a window of six
    hours at ``1h`` needs six candles, and five is not "close enough" - it is
    a hole, which Phase 2 records and this module reports.
    """
    if end <= start:
        return 0
    step = timeframe_delta(timeframe)
    span = end - start
    return int(span // step)


class Suitability(StrEnum):
    """How much weight a window's numbers can carry."""

    USABLE = "usable"
    IMPERFECT = "imperfect"
    UNUSABLE = "unusable"


class SuitabilityCause(StrEnum):
    """*Why* a window is not usable, when the record says why.

    ``UNKNOWN`` is a first-class answer, and the reason this enum exists. A
    gap in a series may be an exchange outage, a delisting, a collector
    failure that predates the audit trail, or a venue that never listed the
    pair - and the stored rows usually do not distinguish them. Deciding
    between them from the shape of the gap would be fabricating a fact about
    a venue, which is the same class of error as fabricating a price.
    """

    NONE = "none"
    COLLECTION_FAILURE = "collection_failure"
    REJECTED_DATA = "rejected_data"
    INCOMPLETE_COLLECTION = "incomplete_collection"
    INSUFFICIENT_COVERAGE = "insufficient_coverage"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class SuitabilityJudgement:
    """The judgement, the cause, and every row it rests on."""

    judgement: Suitability
    cause: SuitabilityCause
    exchange: str
    symbol: str
    timeframe: str
    window_start: datetime | None
    window_end: datetime | None
    candles: int
    #: How many candles the window would contain if it were fully covered.
    #: Reported beside ``candles`` so a reader can see the gap rather than
    #: having to trust the verdict.
    expected_candles: int
    cited_collection_run_ids: tuple[int, ...]
    cited_issue_ids: tuple[int, ...]
    run_statuses: tuple[str, ...]
    issue_severities: tuple[str, ...]
    issue_kinds: tuple[str, ...]

    @property
    def usable(self) -> bool:
        return self.judgement is Suitability.USABLE

    @property
    def blocks_analysis(self) -> bool:
        return self.judgement is Suitability.UNUSABLE

    def as_dict(self) -> dict[str, Any]:
        """Canonical, sorted, JSON-ready - this goes inside a hashed payload."""
        return {
            "judgement": self.judgement.value,
            "cause": self.cause.value,
            "series": {
                "exchange": self.exchange,
                "symbol": self.symbol,
                "timeframe": self.timeframe,
            },
            "window_start": (
                None if self.window_start is None else canonical_utc_text(self.window_start)
            ),
            "window_end": (
                None if self.window_end is None else canonical_utc_text(self.window_end)
            ),
            "candles": self.candles,
            "expected_candles": self.expected_candles,
            "citations": {
                "collection_run_ids": list(self.cited_collection_run_ids),
                "data_quality_issue_ids": list(self.cited_issue_ids),
            },
            "run_statuses": list(self.run_statuses),
            "issue_severities": list(self.issue_severities),
            "issue_kinds": list(self.issue_kinds),
        }


def _relevant_issues(
    session: Session,
    exchange: str,
    symbol: str,
    timeframe: str,
    window_start: datetime | None,
    window_end: datetime | None,
) -> list[DataQualityIssue]:
    """Issues for this series that touch this window.

    An issue with no ``open_time`` is about the series rather than one
    interval (a stale series, a malformed page), so it is relevant to every
    window of it. That is the conservative reading, and the conservative
    reading is the right default when the alternative is silently ignoring a
    recorded defect.
    """
    rows = list(
        session.execute(
            select(DataQualityIssue)
            .where(
                DataQualityIssue.exchange == exchange,
                DataQualityIssue.symbol == symbol,
                DataQualityIssue.timeframe == timeframe,
            )
            .order_by(DataQualityIssue.id)
        ).scalars()
    )
    if window_start is None or window_end is None:
        return rows
    # Half-open: an issue at exactly ``window_end`` is the next window's
    # problem, not this one's (P5-07). The same convention P4-02 established
    # for research periods, applied to the evidence about them.
    return [
        issue
        for issue in rows
        if issue.open_time is None or (window_start <= issue.open_time < window_end)
    ]


def _relevant_runs(
    session: Session, exchange: str, symbol: str, timeframe: str
) -> list[CollectionRun]:
    return list(
        session.execute(
            select(CollectionRun)
            .where(
                CollectionRun.exchange == exchange,
                CollectionRun.symbol == symbol,
                CollectionRun.timeframe == timeframe,
            )
            .order_by(CollectionRun.id)
        ).scalars()
    )


def judge_suitability(
    session: Session,
    *,
    exchange: str,
    symbol: str,
    timeframe: str,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> SuitabilityJudgement:
    """Classify one window from persisted Phase 2 evidence alone.

    The decision table, in order, with no numbers in it:

    * ``UNUSABLE`` - a relevant collection run ``failed``; or any relevant
      issue has severity ``rejected``; or the window has no covering candles.
    * ``IMPERFECT`` - a relevant ``warning`` issue and/or a ``partial`` run
      exists, and no ``rejected`` issue does.
    * ``USABLE`` - the collection succeeded and no relevant ``warning`` or
      ``rejected`` issue exists.
    """
    issues = _relevant_issues(session, exchange, symbol, timeframe, window_start, window_end)
    runs = _relevant_runs(session, exchange, symbol, timeframe)

    severities = sorted({issue.severity for issue in issues})
    kinds = sorted({issue.kind for issue in issues})
    statuses = sorted({run.status for run in runs})
    run_ids = tuple(run.id for run in runs)
    issue_ids = tuple(issue.id for issue in issues)

    candles = (
        candle_count(session, exchange, symbol, timeframe, window_start, window_end)
        if window_start is not None and window_end is not None
        else 0
    )
    expected = (
        expected_intervals(timeframe, window_start, window_end)
        if window_start is not None and window_end is not None
        else 0
    )

    def judged(
        judgement: Suitability, cause: SuitabilityCause
    ) -> SuitabilityJudgement:
        return SuitabilityJudgement(
            judgement=judgement,
            cause=cause,
            exchange=exchange,
            symbol=symbol,
            timeframe=timeframe,
            window_start=window_start,
            window_end=window_end,
            candles=candles,
            expected_candles=expected,
            cited_collection_run_ids=run_ids,
            cited_issue_ids=issue_ids,
            run_statuses=tuple(statuses),
            issue_severities=tuple(severities),
            issue_kinds=tuple(kinds),
        )

    has_rejected = "rejected" in severities
    has_warning = "warning" in severities
    has_failed_run = CollectionStatus.FAILED.value in statuses
    has_partial_run = CollectionStatus.PARTIAL.value in statuses

    # --- UNUSABLE ---------------------------------------------------------
    if has_failed_run:
        return judged(Suitability.UNUSABLE, SuitabilityCause.COLLECTION_FAILURE)
    if has_rejected:
        return judged(Suitability.UNUSABLE, SuitabilityCause.REJECTED_DATA)
    if window_start is not None and window_end is not None and candles < expected:
        # The dataset does not *cover* the requested analysis. P5-07 was that
        # this only asked whether *any* candle existed, so a thirty-day
        # window over twenty hours of data was called usable. Coverage is
        # counted exactly - every interval the timeframe implies - which is
        # arithmetic about the request, not a statistical threshold.
        #
        # Whether the missing part is an outage, a delisting or a series
        # never collected is exactly the question the record does not answer,
        # unless a run or an issue says so - and neither did.
        return judged(
            Suitability.UNUSABLE,
            SuitabilityCause.INSUFFICIENT_COVERAGE
            if runs or issues
            else SuitabilityCause.UNKNOWN,
        )

    # --- IMPERFECT --------------------------------------------------------
    if has_warning or has_partial_run:
        return judged(Suitability.IMPERFECT, SuitabilityCause.INCOMPLETE_COLLECTION)

    # --- USABLE -----------------------------------------------------------
    if not runs:
        # Candles exist but no run explains them: something is unaccounted
        # for, and the honest classification is "imperfect, cause unknown"
        # rather than a clean bill of health.
        return judged(Suitability.IMPERFECT, SuitabilityCause.UNKNOWN)
    return judged(Suitability.USABLE, SuitabilityCause.NONE)
