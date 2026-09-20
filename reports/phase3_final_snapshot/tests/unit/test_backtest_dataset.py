"""Dataset loading and the data-quality policy.

Every rejection here is a refusal to run a backtest on data the system does
not trust. None of them repairs anything: there is no code path in Phase 3
that invents a candle, and these tests are what keeps it that way.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.backtest.dataset import (
    DataQualityPolicy,
    Dataset,
    DatasetWarning,
    InsufficientDataError,
    InvalidDatasetError,
    fingerprint_bars,
    load_dataset,
)
from app.collectors.repository import record_issues, store_candles
from app.collectors.validation import QualityIssue
from app.database.models import DataQualityKind, DataQualitySeverity
from tests.phase3_helpers import (
    EXCHANGE,
    NOW,
    PRICES,
    START,
    SYMBOL,
    TIMEFRAME,
    bars,
    candle,
    dataset,
    seed_candles,
)


def load(session: Session, **kwargs: object) -> Dataset:
    return load_dataset(
        session, EXCHANGE, SYMBOL, TIMEFRAME, now=NOW, **kwargs  # type: ignore[arg-type]
    )


# --- canonical form -------------------------------------------------------


def test_a_dataset_is_ordered_and_fingerprinted(db_session: Session) -> None:
    seed_candles(db_session)
    loaded = load(db_session)

    assert len(loaded) == len(PRICES)
    assert [b.open_time for b in loaded] == sorted(b.open_time for b in loaded)
    assert len(loaded.identity.fingerprint) == 64
    assert loaded.identity.rows == len(PRICES)
    assert loaded.period_start == START
    assert loaded.period_end == START + len(PRICES) * timedelta(hours=1)


def test_the_fingerprint_is_stable_across_loads(db_session: Session) -> None:
    seed_candles(db_session)
    first = load(db_session).identity.fingerprint
    db_session.expire_all()
    assert load(db_session).identity.fingerprint == first


def test_the_fingerprint_changes_when_a_price_changes() -> None:
    """Otherwise "same dataset" would be a claim nothing could check."""
    base = fingerprint_bars(EXCHANGE, SYMBOL, TIMEFRAME, bars(PRICES))
    altered = list(PRICES)
    altered[7] = "101.000000000000000001"
    assert fingerprint_bars(EXCHANGE, SYMBOL, TIMEFRAME, bars(altered)) != base


def test_the_fingerprint_is_per_series_not_just_per_price() -> None:
    series = bars(PRICES)
    assert fingerprint_bars(EXCHANGE, "ETH/USDT", TIMEFRAME, series) != fingerprint_bars(
        EXCHANGE, SYMBOL, TIMEFRAME, series
    )


def test_loading_order_does_not_change_the_dataset(db_session: Session) -> None:
    """Insert newest-first; the dataset must come out identical."""
    reversed_candles = [candle(index, price) for index, price in reversed(list(enumerate(PRICES)))]
    store_candles(db_session, EXCHANGE, reversed_candles)
    db_session.flush()

    loaded = load(db_session)
    assert loaded.identity.fingerprint == dataset().identity.fingerprint


def test_an_unordered_dataset_cannot_be_constructed() -> None:
    series = bars(PRICES)
    with pytest.raises(InvalidDatasetError, match="unordered_bars"):
        Dataset(
            exchange=EXCHANGE,
            symbol=SYMBOL,
            timeframe=TIMEFRAME,
            bars=(series[3], series[1], series[2]),
        )


def test_a_dataset_needs_at_least_two_bars() -> None:
    with pytest.raises(InvalidDatasetError, match="insufficient_bars"):
        Dataset(
            exchange=EXCHANGE, symbol=SYMBOL, timeframe=TIMEFRAME, bars=bars(PRICES[:1])
        )


# --- policy: gaps, warm-up, staleness ------------------------------------


def test_a_missing_interval_invalidates_by_default(db_session: Session) -> None:
    seed_candles(db_session, skip=(5,))
    with pytest.raises(InvalidDatasetError, match="missing_intervals") as raised:
        load(db_session)
    assert raised.value.reason == "missing_intervals"
    assert "never filled" in raised.value.detail


def test_a_tolerated_gap_is_reported_as_a_warning_not_filled(db_session: Session) -> None:
    seed_candles(db_session, skip=(5,))
    loaded = load(
        db_session, policy=DataQualityPolicy(max_missing_fraction=Decimal("0.1"))
    )

    assert len(loaded) == len(PRICES) - 1  # the gap is still a gap
    assert DatasetWarning(
        kind="missing_interval",
        detail="1 interval(s) missing, tolerated by policy, never filled",
    ) in loaded.warnings
    # Nothing was invented for the missing hour.
    assert (START + 5 * timedelta(hours=1)) not in [b.open_time for b in loaded]


def test_too_little_history_for_the_warm_up_is_refused(db_session: Session) -> None:
    seed_candles(db_session, PRICES[:6])
    with pytest.raises(InsufficientDataError, match="insufficient_warmup"):
        load(db_session, warmup_bars=10)


def test_an_empty_store_is_refused(db_session: Session) -> None:
    with pytest.raises(InsufficientDataError, match="insufficient_data"):
        load(db_session)


def test_an_unclosed_candle_cannot_be_used(db_session: Session) -> None:
    """A candle that closes after the evaluation instant is still forming."""
    seed_candles(db_session)
    # Evaluate as of a moment inside the last bar's interval.
    last_open = START + (len(PRICES) - 1) * timedelta(hours=1)
    with pytest.raises(InvalidDatasetError, match="unclosed_candle"):
        load_dataset(
            db_session,
            EXCHANGE,
            SYMBOL,
            TIMEFRAME,
            now=last_open + timedelta(minutes=30),
        )


def test_an_open_ended_range_goes_stale(db_session: Session) -> None:
    seed_candles(db_session)
    with pytest.raises(InvalidDatasetError, match="stale_series"):
        load_dataset(
            db_session, EXCHANGE, SYMBOL, TIMEFRAME, now=START + timedelta(days=400)
        )


def test_a_closed_range_is_never_stale(db_session: Session) -> None:
    """Asking for 2026 data in 2027 is history, not staleness."""
    seed_candles(db_session)
    loaded = load_dataset(
        db_session,
        EXCHANGE,
        SYMBOL,
        TIMEFRAME,
        end=START + len(PRICES) * timedelta(hours=1),
        now=START + timedelta(days=400),
    )
    assert len(loaded) == len(PRICES)


def test_a_naive_bound_is_rejected(db_session: Session) -> None:
    seed_candles(db_session)
    with pytest.raises(ValueError, match="naive start"):
        load_dataset(
            db_session,
            EXCHANGE,
            SYMBOL,
            TIMEFRAME,
            start=START.replace(tzinfo=None),
            now=NOW,
        )


def test_a_range_narrows_the_dataset(db_session: Session) -> None:
    seed_candles(db_session)
    loaded = load(
        db_session,
        start=START + 2 * timedelta(hours=1),
        end=START + 9 * timedelta(hours=1),
    )
    assert len(loaded) == 8
    assert loaded.bars[0].open_time == START + 2 * timedelta(hours=1)


# --- policy: recorded quality issues -------------------------------------


def _record(session: Session, severity: DataQualitySeverity, index: int) -> None:
    record_issues(
        session,
        EXCHANGE,
        SYMBOL,
        TIMEFRAME,
        [
            QualityIssue(
                kind=DataQualityKind.INCONSISTENT_OHLC,
                severity=severity,
                open_time=START + index * timedelta(hours=1),
                detail="recorded by the collector",
                context={},
            )
        ],
    )
    session.flush()


def test_a_recorded_rejection_invalidates_the_range(db_session: Session) -> None:
    seed_candles(db_session)
    _record(db_session, DataQualitySeverity.REJECTED, 4)
    with pytest.raises(InvalidDatasetError, match="rejected_quality_issue"):
        load(db_session)


def test_a_recorded_rejection_can_be_accepted_deliberately(db_session: Session) -> None:
    """Opt-in, and the reason stays visible - not a default that hides it."""
    seed_candles(db_session)
    _record(db_session, DataQualitySeverity.REJECTED, 4)
    loaded = load(db_session, policy=DataQualityPolicy(allow_rejected_issues=True))
    assert len(loaded) == len(PRICES)


def test_a_recorded_warning_is_carried_not_fatal(db_session: Session) -> None:
    seed_candles(db_session)
    _record(db_session, DataQualitySeverity.WARNING, 4)
    loaded = load(db_session)
    assert [w.kind for w in loaded.warnings] == ["inconsistent_ohlc"]


def test_an_issue_outside_the_range_is_ignored(db_session: Session) -> None:
    seed_candles(db_session)
    _record(db_session, DataQualitySeverity.REJECTED, 500)
    assert len(load(db_session)) == len(PRICES)


# --- slices ---------------------------------------------------------------


def test_a_slice_carries_its_own_and_its_parents_fingerprint() -> None:
    parent = dataset()
    window = parent.slice(4, 12, role="test", index=2)

    assert len(window) == 8
    assert window.parent_fingerprint == parent.identity.fingerprint
    assert window.identity.fingerprint != parent.identity.fingerprint
    assert (window.split_role, window.split_index) == ("test", 2)
    assert window.identity.fingerprint == fingerprint_bars(
        EXCHANGE, SYMBOL, TIMEFRAME, parent.bars[4:12]
    )


def test_describe_is_json_ready() -> None:
    described = dataset().describe()
    assert described["rows"] == len(PRICES)
    assert isinstance(described["first_open_time"], str)
    assert described["warnings"] == []


def test_a_policy_rejects_an_impossible_tolerance() -> None:
    with pytest.raises(ValueError, match="within"):
        DataQualityPolicy(max_missing_fraction=Decimal("1.5"))
