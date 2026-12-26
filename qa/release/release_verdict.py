"""Whether a new version does one task worse than the last release: fewer right runs, slower, or more model calls."""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from verdict import MORE_CALLS, SLOWER_PCT

Reason = Literal["right", "time", "calls"]


class NotComparable(Exception):
    """Why the runs of the two versions say nothing about each other."""


@dataclass(frozen=True)
class Run:
    ok: bool
    valid: bool  # nobody touched the desktop, and the model's provider answered every call
    wall_s: float
    calls: int
    model: str


def flags(old: Sequence[Run], new: Sequence[Run]) -> frozenset[Reason]:
    """What is worse in the new version. Times and calls are medians over right runs: a wrong run can end early."""
    _check(old, new)
    before, after = [run for run in old if run.ok], [run for run in new if run.ok]
    if not before:
        raise NotComparable("the last release never got it right")
    fewer: frozenset[Reason] = frozenset({"right"} if len(after) / len(new) < len(before) / len(old) else ())
    return fewer | (_slower(before, after) if after else frozenset())


def _check(old: Sequence[Run], new: Sequence[Run]) -> None:
    if not old or not new:
        raise NotComparable("no run of one version")
    if not all(run.valid for run in (*old, *new)):
        raise NotComparable("a run was paused, or the model's provider failed")
    if len({run.model for run in (*old, *new)}) > 1:
        raise NotComparable("two models")


def _slower(before: Sequence[Run], after: Sequence[Run]) -> frozenset[Reason]:
    found: set[Reason] = set()
    if _median_s(after) > _median_s(before) * (1 + SLOWER_PCT / 100):
        found.add("time")
    if _median_calls(after) > _median_calls(before) + MORE_CALLS:
        found.add("calls")
    return frozenset(found)


def failed(first: frozenset[Reason], second: frozenset[Reason]) -> frozenset[Reason]:
    """What was worse in both rounds."""
    return first & second


def _median_s(runs: Sequence[Run]) -> float:
    return statistics.median(run.wall_s for run in runs)


def _median_calls(runs: Sequence[Run]) -> float:
    return statistics.median(run.calls for run in runs)
