"""Where a reported number came from, or an explicit admission that we cannot say.

The chain:

```
reported number -> aggregate -> experiment / evaluation -> config_hash
    -> dataset_fingerprint -> candles -> collection_run -> data_quality_issues
```

Phase 2 separated fetch, validate, store and record specifically so this
chain would exist ("what will make a suspicious number in a Phase 5 report
traceable to the request that fetched it", docs/phase-2.md §3). This module
walks it.

One rule governs the whole module: **it never guesses.** Every link either
resolves, or is returned as ``resolved=False`` with a reason code. A chain
with any unresolved required link has ``complete=False``, and a report that
requires complete provenance refuses with ``incomplete_provenance`` rather
than presenting a number whose origin it could not establish. The link from
a candle to its collection run is ``ON DELETE SET NULL``, so a missing link
is a real possibility rather than a theoretical one.

And "some" is not "all" (P5-06). A chain is complete only when **every**
candle the experiment used is present and **every** one of them names the
request that fetched it. Finding a few linked candles among many says the
audit trail exists in places, which is precisely the situation provenance is
supposed to report rather than paper over.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.backtest.config import canonical_utc_text
from app.database.models import (
    CollectionRun,
    DataQualityIssue,
    Experiment,
    HypothesisEvaluation,
    OhlcvCandle,
)

#: Why a link could not be resolved. Fixed, safe strings: a reason is chosen
#: by code, never built from caller input (the P4-01 rule).
MISSING_EXPERIMENT = "experiment_absent"
MISSING_EVALUATION = "evaluation_absent"
MISSING_CONFIG_HASH = "config_hash_absent"
MISSING_FINGERPRINT = "dataset_fingerprint_absent"
MISSING_CANDLES = "candles_absent"
MISSING_WINDOW = "window_absent"
MISSING_COLLECTION_RUN = "collection_run_absent"
UNLINKED_CANDLES = "candles_not_linked_to_a_run"
PARTIALLY_UNLINKED = "some_candles_not_linked_to_a_run"
INCOMPLETE_CANDLES = "candles_missing_from_the_window"


@dataclass(frozen=True, slots=True)
class ProvenanceLink:
    """One step of the chain: what it is, whether it resolved, and the evidence."""

    name: str
    resolved: bool
    reason: str | None = None
    detail: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "resolved": self.resolved,
            "reason": self.reason,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class ProvenanceChain:
    """The whole chain for one cited number.

    ``complete`` is true only when every link resolved. It is not a quality
    judgement about the data - that is :mod:`app.evaluation.suitability` -
    but about whether this system can still say where a number came from.
    """

    subject: dict[str, Any]
    links: tuple[ProvenanceLink, ...]

    @property
    def complete(self) -> bool:
        return all(link.resolved for link in self.links)

    @property
    def missing(self) -> tuple[str, ...]:
        return tuple(link.name for link in self.links if not link.resolved)

    def as_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "complete": self.complete,
            "missing": list(self.missing),
            "links": [link.as_dict() for link in self.links],
        }


def _iso(value: datetime | None) -> str | None:
    return None if value is None else canonical_utc_text(value)


def candles_in_window(
    session: Session,
    *,
    exchange: str,
    symbol: str,
    timeframe: str,
    period_start: datetime,
    period_end: datetime,
) -> list[Any]:
    """The persisted candles one experiment window actually rests on.

    The single definition of that scope, because two subtly different
    versions of this query would be two different answers to "which data
    produced this number". Half-open, ``[period_start, period_end)``, and
    keyed on the series the experiment names - which is what keeps another
    market, another timeframe or a neighbouring window out of the answer.
    """
    return list(
        session.execute(
            select(OhlcvCandle.id, OhlcvCandle.open_time, OhlcvCandle.collection_run_id)
            .where(
                OhlcvCandle.exchange == exchange,
                OhlcvCandle.symbol == symbol,
                OhlcvCandle.timeframe == timeframe,
                OhlcvCandle.open_time >= period_start,
                OhlcvCandle.open_time < period_end,
            )
            .order_by(OhlcvCandle.open_time, OhlcvCandle.id)
        ).all()
    )


def collection_runs_for_window(
    session: Session,
    *,
    exchange: str,
    symbol: str,
    timeframe: str,
    period_start: datetime | None,
    period_end: datetime | None,
) -> tuple[int, ...]:
    """Which collection runs contributed the candles behind one window.

    Derived from the lineage the record holds: the candles inside the window,
    and the run that stored each one. Nothing is invented - a window whose
    candles carry no run, or a window the experiment never stated, yields an
    empty result rather than a guess (P5E-01).
    """
    if period_start is None or period_end is None:
        return ()
    rows = candles_in_window(
        session,
        exchange=exchange,
        symbol=symbol,
        timeframe=timeframe,
        period_start=period_start,
        period_end=period_end,
    )
    return tuple(sorted({row.collection_run_id for row in rows if row.collection_run_id}))


def _candle_links(
    session: Session, experiment: Experiment
) -> list[ProvenanceLink]:
    """Candles -> collection runs -> recorded quality issues, for one window."""
    links: list[ProvenanceLink] = []

    if experiment.period_start is None or experiment.period_end is None:
        links.append(ProvenanceLink("candles", False, MISSING_WINDOW))
        links.append(ProvenanceLink("collection_runs", False, MISSING_WINDOW))
        links.append(ProvenanceLink("data_quality_issues", False, MISSING_WINDOW))
        return links

    # Half-open, ``[period_start, period_end)``. The recorded window's end is
    # the instant the window stops rather than the last bar's open time - the
    # rows show it directly: a six-bar window records period_end one interval
    # past its last bar, and exactly ``dataset_rows`` candles fall inside the
    # half-open range. Reading it as closed counted one extra bar, which is
    # what let a *missing* candle still look like a complete set (P5-06).
    candle_rows = candles_in_window(
        session,
        exchange=experiment.exchange,
        symbol=experiment.symbol,
        timeframe=experiment.timeframe,
        period_start=experiment.period_start,
        period_end=experiment.period_end,
    )
    if not candle_rows:
        links.append(ProvenanceLink("candles", False, MISSING_CANDLES))
        links.append(ProvenanceLink("collection_runs", False, MISSING_CANDLES))
        links.append(ProvenanceLink("data_quality_issues", False, MISSING_CANDLES))
        return links

    run_ids = sorted({row.collection_run_id for row in candle_rows if row.collection_run_id})
    unlinked = sum(1 for row in candle_rows if row.collection_run_id is None)

    # Every candle the experiment used must still be there. ``dataset_rows``
    # is what the engine actually read, so a smaller count now means a row
    # has gone missing since - and a chain that ignored that would be
    # vouching for numbers computed from data it cannot show.
    # One question per link, so a chain says *which* thing is missing:
    #   "candles"          - is every candle the experiment used still here?
    #   "collection_runs"  - does every one of them name a run that exists?
    expected = experiment.dataset_rows or 0
    complete_set = expected == 0 or len(candle_rows) >= expected
    links.append(
        ProvenanceLink(
            "candles",
            complete_set,
            None if complete_set else INCOMPLETE_CANDLES,
            detail={
                "count": len(candle_rows),
                "expected": expected,
                "first_open_time": _iso(candle_rows[0].open_time),
                "last_open_time": _iso(candle_rows[-1].open_time),
                "unlinked_to_run": unlinked,
            },
        )
    )

    if not run_ids:
        # Every candle exists but none names the request that fetched it. The
        # chain stops here and says so; inferring a run from timestamps would
        # be exactly the guess this module refuses to make.
        links.append(ProvenanceLink("collection_runs", False, UNLINKED_CANDLES))
        links.append(ProvenanceLink("data_quality_issues", False, UNLINKED_CANDLES))
        return links

    runs = list(
        session.execute(
            select(CollectionRun)
            .where(CollectionRun.id.in_(run_ids))
            .order_by(CollectionRun.id)
        ).scalars()
    )
    found = {run.id for run in runs}
    # Resolved only when every cited run exists *and* every candle cited one:
    # a run that explains half the window explains half the number.
    resolved = len(found) == len(run_ids) and unlinked == 0
    links.append(
        ProvenanceLink(
            "collection_runs",
            resolved,
            None
            if resolved
            else (
                MISSING_COLLECTION_RUN
                if len(found) != len(run_ids)
                else PARTIALLY_UNLINKED
            ),
            detail={
                "run_ids": run_ids,
                "statuses": sorted({run.status for run in runs}),
                "unresolved_run_ids": [rid for rid in run_ids if rid not in found],
                "candles_not_linked_to_a_run": unlinked,
            },
        )
    )

    issues = list(
        session.execute(
            select(DataQualityIssue)
            .where(
                DataQualityIssue.exchange == experiment.exchange,
                DataQualityIssue.symbol == experiment.symbol,
                DataQualityIssue.timeframe == experiment.timeframe,
            )
            .order_by(DataQualityIssue.id)
        ).scalars()
    )
    # An issue with no open_time is about the series, not one interval, so it
    # is relevant to every window of that series.
    relevant = [
        issue
        for issue in issues
        if issue.open_time is None
        or (experiment.period_start <= issue.open_time < experiment.period_end)
    ]
    links.append(
        ProvenanceLink(
            "data_quality_issues",
            True,  # an empty set is a resolved answer: nothing was recorded
            detail={
                "count": len(relevant),
                "by_severity": {
                    severity: sum(1 for issue in relevant if issue.severity == severity)
                    for severity in sorted({issue.severity for issue in relevant})
                },
                "kinds": sorted({issue.kind for issue in relevant}),
                "issue_ids": [issue.id for issue in relevant],
            },
        )
    )
    return links


def resolve_provenance(
    session: Session,
    *,
    experiment_id: str | None = None,
    evaluation_id: str | None = None,
    metric: str | None = None,
) -> ProvenanceChain:
    """Walk the chain for one number, citing every row it rests on.

    Either an ``experiment_id`` or an ``evaluation_id`` identifies the
    subject; an ``evaluation_id`` resolves to the experiment it cites, which
    is the link that matters most - an evaluation whose experiment cannot be
    found is exactly the P4F-02 shape of unverifiable citation.
    """
    subject: dict[str, Any] = {
        "experiment_id": experiment_id,
        "evaluation_id": evaluation_id,
        "metric": metric,
    }
    links: list[ProvenanceLink] = []
    experiment: Experiment | None = None

    if evaluation_id is not None:
        evaluation = session.execute(
            select(HypothesisEvaluation).where(
                HypothesisEvaluation.evaluation_id == evaluation_id
            )
        ).scalar_one_or_none()
        if evaluation is None:
            links.append(ProvenanceLink("evaluation", False, MISSING_EVALUATION))
            return ProvenanceChain(subject=subject, links=tuple(links))
        links.append(
            ProvenanceLink(
                "evaluation",
                True,
                detail={
                    "evaluation_id": evaluation.evaluation_id,
                    "hypothesis_id": evaluation.hypothesis_id,
                    "hypothesis_version": evaluation.hypothesis_version,
                    "specification_hash": evaluation.specification_hash,
                    "specification_version": evaluation.specification_version,
                    "split_role": evaluation.split_role,
                    "verdict": evaluation.verdict,
                    "validation_status": evaluation.validation_status,
                    "period_start": _iso(evaluation.period_start),
                    "period_end": _iso(evaluation.period_end),
                },
            )
        )
        subject["experiment_id"] = experiment_id = evaluation.experiment_id
        if experiment_id is None:
            links.append(ProvenanceLink("experiment", False, MISSING_EXPERIMENT))
            links.append(ProvenanceLink("config_hash", False, MISSING_EXPERIMENT))
            links.append(ProvenanceLink("dataset_fingerprint", False, MISSING_EXPERIMENT))
            links.append(ProvenanceLink("candles", False, MISSING_EXPERIMENT))
            links.append(ProvenanceLink("collection_runs", False, MISSING_EXPERIMENT))
            links.append(ProvenanceLink("data_quality_issues", False, MISSING_EXPERIMENT))
            return ProvenanceChain(subject=subject, links=tuple(links))

    if experiment_id is not None:
        experiment = session.execute(
            select(Experiment).where(Experiment.experiment_id == experiment_id)
        ).scalar_one_or_none()

    if experiment is None:
        links.append(ProvenanceLink("experiment", False, MISSING_EXPERIMENT))
        for name in (
            "config_hash",
            "dataset_fingerprint",
            "candles",
            "collection_runs",
            "data_quality_issues",
        ):
            links.append(ProvenanceLink(name, False, MISSING_EXPERIMENT))
        return ProvenanceChain(subject=subject, links=tuple(links))

    links.append(
        ProvenanceLink(
            "experiment",
            True,
            detail={
                "experiment_id": experiment.experiment_id,
                "strategy_name": experiment.strategy_name,
                "engine": experiment.engine,
                "code_version": experiment.code_version,
                "status": experiment.status,
                "exchange": experiment.exchange,
                "symbol": experiment.symbol,
                "timeframe": experiment.timeframe,
                "period_start": _iso(experiment.period_start),
                "period_end": _iso(experiment.period_end),
                "requested_start": _iso(experiment.requested_start),
                "requested_end": _iso(experiment.requested_end),
                "dataset_rows": experiment.dataset_rows,
            },
        )
    )
    links.append(
        ProvenanceLink(
            "config_hash",
            bool(experiment.config_hash),
            None if experiment.config_hash else MISSING_CONFIG_HASH,
            detail={"config_hash": experiment.config_hash},
        )
    )
    links.append(
        ProvenanceLink(
            "dataset_fingerprint",
            bool(experiment.dataset_fingerprint),
            None if experiment.dataset_fingerprint else MISSING_FINGERPRINT,
            detail={
                "dataset_fingerprint": experiment.dataset_fingerprint,
                "dataset_parent_fingerprint": experiment.dataset_parent_fingerprint,
            },
        )
    )
    links.extend(_candle_links(session, experiment))
    return ProvenanceChain(subject=subject, links=tuple(links))


def candle_count(
    session: Session, exchange: str, symbol: str, timeframe: str, start: datetime, end: datetime
) -> int:
    """How many stored candles fall in the **half-open** window ``[start, end)``.

    Half-open, because that is what a research window is everywhere else in
    the system, and because a closed count made a six-hour window look like
    seven candles - which is how P5-07's coverage check would have gone
    wrong in the other direction.
    """
    return int(
        session.execute(
            select(func.count())
            .select_from(OhlcvCandle)
            .where(
                OhlcvCandle.exchange == exchange,
                OhlcvCandle.symbol == symbol,
                OhlcvCandle.timeframe == timeframe,
                OhlcvCandle.open_time >= start,
                OhlcvCandle.open_time < end,
            )
        ).scalar_one()
    )
