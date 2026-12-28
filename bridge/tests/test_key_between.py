"""The judge of live_key_between.py."""

import pytest

from tests.live_key_between import CTRL, TOLD, Round, came_between, faults, refusals, told

DOWN, UP = (CTRL, False, 0.0), (CTRL, True, 0.0)
S, S_UP, X, X_UP = (83, False, 0.0), (83, True, 0.0), (88, False, 0.0), (88, True, 0.0)
SHIFT, SHIFT_UP, RIGHT, RIGHT_UP = (16, False, 0.0), (16, True, 0.0), (39, False, 0.0), (39, True, 0.0)


@pytest.mark.parametrize("seen, own, between", (
    ([DOWN, S, S_UP, UP], 4, False), ([X, X_UP, DOWN, S, S_UP, UP, X, X_UP], 4, False), ([X, DOWN, S, S_UP, UP, X_UP], 4, False), ([], 4, False), ([DOWN, S], 4, False),
    ([DOWN, X, S, S_UP, X_UP, UP], 4, True), ([DOWN, S, S_UP, X, UP, X_UP], 4, True), ([X, DOWN, X_UP, S, S_UP, UP], 4, True),
    ([DOWN, SHIFT, RIGHT, RIGHT_UP, SHIFT_UP, UP], 6, False), ([DOWN, SHIFT, RIGHT, X, RIGHT_UP, SHIFT_UP, UP], 6, True),
))
def test_the_order_tells_whether_a_key_came_between(seen, own, between):
    assert came_between(seen, own) is between


SENT, NAMED, MISSED, FALSE = Round(False, "sent"), Round(True, f"error: {TOLD}"), Round(True, "sent"), Round(False, f"error: {TOLD}")


@pytest.mark.parametrize("rounds, hooked, good", (
    ([SENT, NAMED], True, True), ([SENT, SENT], False, True), ([SENT, SENT], True, False), ([SENT, NAMED], False, False),
    ([NAMED, MISSED], True, False), ([NAMED, FALSE], True, False), ([SENT, FALSE], False, False),
))
def test_the_driver_must_tell_each_time_and_only_then(rounds, hooked, good):
    assert (faults(rounds, hooked) == []) is good


def test_the_counts_name_what_was_missed_and_what_was_not_there():
    assert told([SENT, NAMED, NAMED, MISSED, FALSE, Round(False, "error: a key is held\nEffect: none")]) == (
        "a key came between in 3 of 6 rounds: the driver told of 2, missed 1, and told of one that was not there in 1; it refused 1")


def test_the_reasons_of_the_refusals_are_counted():
    held = Round(False, "error: a key\nis held\nEffect: none")
    assert refusals([held, SENT, held, Round(False, "error: gone\nEffect: none")]) == "2 times 'error: a key is held Effect: none'; 1 times 'error: gone Effect: none'"
    assert refusals([SENT]) == ""
