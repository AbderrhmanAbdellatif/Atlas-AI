"""Chronological splits and walk-forward windows.

Phase 3 runs no optimisation. What it must not do is build an architecture
that can only ever treat the whole history as one undifferentiated sample -
because the moment a later phase searches over parameters, a single
in-sample number becomes actively misleading.

So the split vocabulary exists now: every dataset can be cut into
contiguous, chronological train/validation/test windows, every window is a
real :class:`~app.backtest.dataset.Dataset` with its own fingerprint and its
parent's, and every experiment records which window it ran on. Nothing here
shuffles or samples: a split that mixed time order would leak the future
into the past, which is the same defect as look-ahead bias wearing a
different hat.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum

from app.backtest.dataset import MIN_BARS, Dataset


class SplitRole(StrEnum):
    TRAIN = "train"
    VALIDATION = "validation"
    TEST = "test"
    #: The whole series, for a single-sample run that is honest about it.
    FULL = "full"


@dataclass(frozen=True, slots=True)
class SplitBounds:
    """Half-open bar-index range ``[start, stop)`` plus its role."""

    role: SplitRole
    start: int
    stop: int
    index: int = 0

    def __post_init__(self) -> None:
        if self.start < 0 or self.stop <= self.start:
            raise ValueError(f"invalid split bounds [{self.start}, {self.stop})")

    @property
    def bars(self) -> int:
        return self.stop - self.start


def three_way_split(
    dataset: Dataset,
    *,
    train: int,
    validation: int,
    test: int,
    index: int = 0,
) -> tuple[SplitBounds, SplitBounds, SplitBounds]:
    """Contiguous train/validation/test bounds, counted in bars.

    Bars rather than fractions: a fraction of a series has to be rounded,
    and two callers rounding differently would produce two "same" splits
    that are not the same. The caller can compute bars from fractions if it
    wants to, and then the rounding is visible in the stored config.
    """
    for name, size in (("train", train), ("validation", validation), ("test", test)):
        if size < MIN_BARS:
            raise ValueError(f"{name} window needs at least {MIN_BARS} bars, got {size}")
    total = train + validation + test
    if total > len(dataset):
        raise ValueError(
            f"a {train}/{validation}/{test} split needs {total} bars; "
            f"the dataset has {len(dataset)}"
        )
    first = SplitBounds(role=SplitRole.TRAIN, start=0, stop=train, index=index)
    second = SplitBounds(
        role=SplitRole.VALIDATION, start=train, stop=train + validation, index=index
    )
    third = SplitBounds(role=SplitRole.TEST, start=train + validation, stop=total, index=index)
    return first, second, third


def walk_forward_windows(
    dataset: Dataset,
    *,
    train: int,
    validation: int,
    test: int,
    step: int | None = None,
) -> Iterator[tuple[SplitBounds, SplitBounds, SplitBounds]]:
    """Rolling train/validation/test windows, oldest first.

    ``step`` defaults to the test length, which is the usual walk-forward
    arrangement: each test window starts where the previous one ended, so no
    bar is evaluated out of sample twice and none is skipped.
    """
    window = train + validation + test
    stride = test if step is None else step
    if stride < 1:
        raise ValueError("step must be positive")
    if window > len(dataset):
        raise ValueError(
            f"a {train}/{validation}/{test} window needs {window} bars; "
            f"the dataset has {len(dataset)}"
        )
    offset = 0
    index = 0
    while offset + window <= len(dataset):
        yield (
            SplitBounds(
                role=SplitRole.TRAIN, start=offset, stop=offset + train, index=index
            ),
            SplitBounds(
                role=SplitRole.VALIDATION,
                start=offset + train,
                stop=offset + train + validation,
                index=index,
            ),
            SplitBounds(
                role=SplitRole.TEST,
                start=offset + train + validation,
                stop=offset + window,
                index=index,
            ),
        )
        offset += stride
        index += 1


def materialise(dataset: Dataset, bounds: SplitBounds) -> Dataset:
    """The sub-dataset for one window, fingerprinted in its own right."""
    return dataset.slice(
        bounds.start, bounds.stop, role=bounds.role.value, index=bounds.index
    )
