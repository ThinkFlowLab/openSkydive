"""When qa/release/release_verdict.py calls a new version worse than the last release."""

from dataclasses import replace

import pytest

from tests import release_path  # noqa: F401 - makes qa/release importable

from release_verdict import NotComparable, Run, failed, flags

RUN = Run(ok=True, valid=True, wall_s=10.0, calls=4, model="m")
OLD = [RUN] * 4


def test_the_same_numbers_flag_nothing():
    assert flags(OLD, OLD) == frozenset()


@pytest.mark.parametrize(("seconds", "found"), [(13.0, set()), (13.1, {"time"}), (5.0, set())])
def test_only_more_than_30_percent_longer_is_slower(seconds, found):
    assert flags(OLD, [replace(RUN, wall_s=seconds)] * 4) == found


@pytest.mark.parametrize(("calls", "found"), [(6, set()), (7, {"calls"}), (1, set())])
def test_only_more_than_two_more_calls_are_too_many(calls, found):
    assert flags(OLD, [replace(RUN, calls=calls)] * 4) == found


def test_one_wrong_run_more_is_flagged():
    assert flags(OLD, [RUN, RUN, RUN, replace(RUN, ok=False)]) == {"right"}


def test_as_many_wrong_runs_as_before_are_not_flagged():
    three_right = [RUN, RUN, RUN, replace(RUN, ok=False)]
    assert flags(three_right, three_right) == frozenset()


def test_one_slow_run_is_not_a_slow_version():
    assert flags(OLD, [RUN, RUN, RUN, replace(RUN, wall_s=90.0)]) == frozenset()


def test_the_time_of_a_wrong_run_does_not_count():
    quick_but_wrong = replace(RUN, ok=False, wall_s=1.0)
    slow = replace(RUN, wall_s=20.0)
    assert flags(OLD, [quick_but_wrong, quick_but_wrong, slow, slow]) == {"right", "time"}


def test_a_new_version_that_is_never_right_is_wrong_and_has_no_time():
    assert flags(OLD, [replace(RUN, ok=False, wall_s=90.0)] * 4) == {"right"}


@pytest.mark.parametrize(("old", "new", "why"), [
    (OLD, [], "no run"),
    ([], OLD, "no run"),
    (OLD, [RUN, RUN, RUN, replace(RUN, valid=False)], "paused"),
    (OLD, [replace(RUN, model="n")] * 4, "two models"),
    ([replace(RUN, ok=False)] * 4, OLD, "never got it right"),
])
def test_runs_that_say_nothing_are_not_compared(old, new, why):
    with pytest.raises(NotComparable, match=why):
        flags(old, new)


def test_only_the_same_reason_twice_fails():
    assert failed(frozenset({"time"}), frozenset({"calls"})) == frozenset()
    assert failed(frozenset({"time", "calls"}), frozenset({"time"})) == {"time"}
