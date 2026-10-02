"""Chronological splits and rolling walk-forward windows."""

from __future__ import annotations

import pytest

from app.backtest.splits import (
    SplitBounds,
    SplitRole,
    materialise,
    three_way_split,
    walk_forward_windows,
)
from tests.phase3_helpers import PRICES, dataset

DATA = dataset(PRICES)  # 20 bars


def test_a_three_way_split_is_contiguous_and_chronological() -> None:
    train, validation, test = three_way_split(DATA, train=10, validation=5, test=4)

    assert (train.role, validation.role, test.role) == (
        SplitRole.TRAIN,
        SplitRole.VALIDATION,
        SplitRole.TEST,
    )
    assert (train.start, train.stop) == (0, 10)
    assert (validation.start, validation.stop) == (10, 15)
    assert (test.start, test.stop) == (15, 19)
    # No overlap and no gap: every bar belongs to at most one window, in order.
    assert train.stop == validation.start and validation.stop == test.start


def test_a_split_larger_than_the_dataset_is_refused() -> None:
    with pytest.raises(ValueError, match="needs 40 bars"):
        three_way_split(DATA, train=20, validation=10, test=10)


def test_each_window_needs_enough_bars_to_simulate() -> None:
    with pytest.raises(ValueError, match="validation window needs at least"):
        three_way_split(DATA, train=10, validation=1, test=4)


def test_materialising_a_window_gives_a_real_dataset() -> None:
    _, _, test = three_way_split(DATA, train=10, validation=5, test=4)
    window = materialise(DATA, test)

    assert len(window) == 4
    assert window.bars == DATA.bars[15:19]
    assert window.split_role == "test"
    assert window.parent_fingerprint == DATA.identity.fingerprint


def test_windows_roll_forward_by_the_test_length_by_default() -> None:
    windows = list(walk_forward_windows(DATA, train=6, validation=2, test=2))

    # 20 bars, window of 10, step of 2 -> offsets 0, 2, 4, 6, 8, 10.
    assert [window[0].start for window in windows] == [0, 2, 4, 6, 8, 10]
    assert [window[2].stop for window in windows] == [10, 12, 14, 16, 18, 20]
    assert [window[0].index for window in windows] == list(range(6))


def test_consecutive_test_windows_do_not_overlap_by_default() -> None:
    """Each out-of-sample bar is evaluated once, and none is skipped."""
    windows = list(walk_forward_windows(DATA, train=6, validation=2, test=2))
    test_ranges = [(window[2].start, window[2].stop) for window in windows]
    for (_, previous_stop), (next_start, _) in zip(
        test_ranges, test_ranges[1:], strict=False
    ):
        assert next_start == previous_stop


def test_an_explicit_step_is_honoured() -> None:
    windows = list(walk_forward_windows(DATA, train=6, validation=2, test=2, step=5))
    assert [window[0].start for window in windows] == [0, 5, 10]


def test_a_window_longer_than_the_dataset_yields_nothing_and_says_so() -> None:
    with pytest.raises(ValueError, match="needs 30 bars"):
        list(walk_forward_windows(DATA, train=20, validation=5, test=5))


def test_a_non_positive_step_is_refused() -> None:
    with pytest.raises(ValueError, match="step must be positive"):
        list(walk_forward_windows(DATA, train=6, validation=2, test=2, step=0))


def test_every_window_is_in_the_past_of_the_next_one() -> None:
    """A shuffled split would leak the future into training."""
    windows = list(walk_forward_windows(DATA, train=6, validation=2, test=2))
    for window in windows:
        train, validation, test = window
        assert train.stop == validation.start
        assert validation.stop == test.start
        assert DATA.bars[train.start].open_time < DATA.bars[test.start].open_time


def test_invalid_bounds_are_rejected() -> None:
    with pytest.raises(ValueError, match="invalid split bounds"):
        SplitBounds(role=SplitRole.TRAIN, start=5, stop=5)


def test_materialised_windows_have_distinct_fingerprints() -> None:
    windows = [
        materialise(DATA, window[2])
        for window in walk_forward_windows(DATA, train=6, validation=2, test=2)
    ]
    fingerprints = {window.identity.fingerprint for window in windows}
    assert len(fingerprints) == len(windows)
