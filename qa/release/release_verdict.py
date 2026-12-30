"""Whether a new version does one task worse than the last release: fewer right runs, slower, or more model calls."""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations
from math import comb
from typing import Literal

from verdict import MORE_CALLS, SLOWER_PCT

Reason = Literal["right", "time", "calls"]
# How often two equal versions may look this different. Six tasks with three numbers each are judged at once.
CHANCE = 0.01
CHANCE_FEW = 0.05  # with so few right runs that no result reaches CHANCE: all of the new version's are worse than all of the old
CHANCE_RIGHT = 0.03  # five right runs, then one: chance does that in 2.4 %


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
    """What is worse in the new version, beyond chance. Times and calls are those of right runs: a wrong run can end early."""
    _check(old, new)
    before, after = [run for run in old if run.ok], [run for run in new if run.ok]
    if not before and not after:
        raise NotComparable("neither version got it right")
    fewer: frozenset[Reason] = frozenset({"right"} if _fewer_right(old, new) else ())
    return fewer | (_slower(before, after) if before and after else frozenset())


def _fewer_right(old: Sequence[Run], new: Sequence[Run]) -> bool:
    before, after = [not run.ok for run in old], [not run.ok for run in new]
    lost = all(after) and sum(before) < len(before) / 2
    return lost or chance(before, after) <= CHANCE_RIGHT


def chance(old: Sequence[float], new: Sequence[float]) -> float:
    """The share of all ways to deal these numbers to two versions in which the new one's rank as high or higher."""
    both = [*old, *new]
    ranks = [2 * sum(other < one for other in both) + both.count(one) for one in both]  # doubled, so that ties stay whole
    dealt = [sum(hand) for hand in combinations(ranks, len(new))]
    return sum(hand >= sum(ranks[len(old):]) for hand in dealt) / len(dealt)


def _beyond_chance(old: Sequence[float], new: Sequence[float]) -> bool:
    smallest = 1 / comb(len(old) + len(new), len(new))
    return chance(old, new) <= max(CHANCE, min(smallest, CHANCE_FEW))


def _check(old: Sequence[Run], new: Sequence[Run]) -> None:
    if not old or not new:
        raise NotComparable("no run of one version")
    if not all(run.valid for run in (*old, *new)):
        raise NotComparable("a run was paused, or the model's provider failed")
    if len({run.model for run in (*old, *new)}) > 1:
        raise NotComparable("two models")


def _slower(before: Sequence[Run], after: Sequence[Run]) -> frozenset[Reason]:
    found: set[Reason] = set()
    old_s, new_s = [run.wall_s for run in before], [run.wall_s for run in after]
    if statistics.median(new_s) > statistics.median(old_s) * (1 + SLOWER_PCT / 100) and _beyond_chance(old_s, new_s):
        found.add("time")
    old_calls, new_calls = [run.calls for run in before], [run.calls for run in after]
    if statistics.median(new_calls) > statistics.median(old_calls) + MORE_CALLS and _beyond_chance(old_calls, new_calls):
        found.add("calls")
    return frozenset(found)
