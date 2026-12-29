"""When qa/release/release_verdict.py calls a new version worse than the last release."""

from dataclasses import replace

import pytest

from tests import release_path  # noqa: F401 - makes qa/release importable

import release_verdict
from release_verdict import NotComparable, Run, chance, flags

RUN = Run(ok=True, valid=True, wall_s=10.0, calls=4, model="m")
WRONG = replace(RUN, ok=False)
OLD = [RUN] * 5


def _took(*seconds: float) -> list[Run]:
    return [replace(RUN, wall_s=each) for each in seconds]


def test_the_same_numbers_flag_nothing():
    assert flags(OLD, OLD) == frozenset()


@pytest.mark.parametrize(("seconds", "found"), [(13.0, set()), (13.1, {"time"}), (5.0, set())])
def test_only_more_than_30_percent_longer_is_slower(seconds, found):
    assert flags(OLD, [replace(RUN, wall_s=seconds)] * 5) == found


@pytest.mark.parametrize(("calls", "found"), [(6, set()), (7, {"calls"}), (1, set())])
def test_only_more_than_two_more_calls_are_too_many(calls, found):
    assert flags(OLD, [replace(RUN, calls=calls)] * 5) == found


@pytest.mark.parametrize(("wrong", "found"), [(1, set()), (3, set()), (4, {"right"}), (5, {"right"})])
def test_wrong_runs_count_when_chance_does_not_explain_them(wrong, found):
    assert flags(OLD, [WRONG] * wrong + [RUN] * (5 - wrong)) == found


@pytest.mark.parametrize(("right_before", "found"), [(1, set()), (2, set()), (3, {"right"}), (4, {"right"})])
def test_a_task_that_was_mostly_right_and_never_is_now_is_worse(right_before, found):
    assert flags([RUN] * right_before + [WRONG] * (5 - right_before), [WRONG] * 5) == found


@pytest.mark.parametrize(("right_before", "right_now", "found"), [
    (4, 4, {"time", "calls"}), (5, 3, {"time", "calls"}), (3, 3, {"time", "calls"}), (5, 2, {"time", "calls"}), (4, 2, set()), (1, 1, set())])
def test_with_few_right_runs_only_a_version_that_is_worse_in_all_of_them_counts(right_before, right_now, found):
    far_worse = replace(RUN, wall_s=100.0, calls=24)
    new = [far_worse] * right_now + [WRONG] * (5 - right_now)
    assert flags([RUN] * right_before + [WRONG] * (5 - right_before), new) == found


def test_with_few_right_runs_one_quick_run_is_enough_to_doubt_a_slowdown():
    assert flags([*_took(10.0, 10.0, 10.0, 14.0), WRONG], [*_took(13.5, 20.0, 20.0, 20.0), WRONG]) == frozenset()


def test_times_that_spread_alike_are_not_slower_although_the_median_is():
    assert flags(_took(6.0, 7.0, 8.0, 20.0, 24.0), _took(6.5, 7.5, 15.0, 21.0, 25.0)) == frozenset()


def test_a_version_that_is_slower_in_every_run_is_slower():
    assert flags(_took(6.0, 7.0, 8.0, 9.0, 10.0), _took(11.0, 12.0, 13.0, 14.0, 15.0)) == {"time"}


def test_the_time_of_a_wrong_run_does_not_count():
    slow_but_wrong = replace(WRONG, wall_s=90.0)
    assert flags(OLD, [slow_but_wrong, slow_but_wrong, slow_but_wrong, RUN, RUN]) == frozenset()


def test_a_new_version_that_is_never_right_is_wrong_and_has_no_time():
    assert flags(OLD, [replace(WRONG, wall_s=90.0)] * 5) == {"right"}


def test_a_task_that_only_the_new_version_gets_right_is_not_worse():
    assert flags([WRONG] * 5, [WRONG] * 4 + [replace(RUN, wall_s=90.0)]) == frozenset()


@pytest.mark.parametrize(("limit", "share", "new", "reason"), [
    ("CHANCE_RIGHT", 6 / 252, [WRONG] * 4 + [RUN], "right"),
    ("CHANCE", 1 / 252, [replace(RUN, wall_s=20.0)] * 5, "time"),
    ("CHANCE", 1 / 252, [replace(RUN, calls=9)] * 5, "calls")])
def test_a_difference_exactly_at_the_limit_counts(monkeypatch, limit, share, new, reason):
    monkeypatch.setattr(release_verdict, limit, share)
    assert flags(OLD, new) == {reason}


def test_a_task_that_was_right_half_of_the_time_and_never_is_now_can_be_chance():
    assert flags([RUN, RUN, WRONG, WRONG], [WRONG] * 4) == frozenset()


@pytest.mark.parametrize(("old", "new", "share"), [
    ([1, 2], [3, 4], 1 / 6),
    ([3, 4], [1, 2], 1.0),
    ([1, 1], [1, 1], 1.0),
    ([1, 3], [2, 4], 2 / 6),
    ([1, 2, 2], [2, 3], 3 / 10),
    ([1] * 5, [2] * 5, 1 / 252),
])
def test_chance_is_the_share_of_ways_to_deal_the_runs_that_look_as_bad(old, new, share):
    assert chance(old, new) == pytest.approx(share)


@pytest.mark.parametrize(("old", "new", "why"), [
    (OLD, [], "no run"),
    ([], OLD, "no run"),
    (OLD, [RUN, RUN, RUN, RUN, replace(RUN, valid=False)], "paused"),
    (OLD, [replace(RUN, model="n")] * 5, "two models"),
    ([WRONG] * 5, [WRONG] * 5, "neither version got it right"),
])
def test_runs_that_say_nothing_are_not_compared(old, new, why):
    with pytest.raises(NotComparable, match=why):
        flags(old, new)
