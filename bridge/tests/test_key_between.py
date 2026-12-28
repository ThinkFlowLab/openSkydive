"""The judge of live_key_between.py."""

import pytest

from tests.live_key_between import CTRL, TOLD, Round, came_between, faults

DOWN, UP = (CTRL, False, 0.0), (CTRL, True, 0.0)
S, S_UP, X, X_UP = (83, False, 0.0), (83, True, 0.0), (88, False, 0.0), (88, True, 0.0)


@pytest.mark.parametrize("seen, between", (
    ([DOWN, S, S_UP, UP], False), ([X, X_UP, DOWN, S, S_UP, UP, X, X_UP], False), ([X, DOWN, S, S_UP, UP, X_UP], False), ([], False), ([DOWN, S], False),
    ([DOWN, X, S, S_UP, X_UP, UP], True), ([DOWN, S, S_UP, X, UP, X_UP], True), ([X, DOWN, X_UP, S, S_UP, UP], True),
))
def test_the_order_tells_whether_a_key_came_between(seen, between):
    assert came_between(seen) is between


SENT, NAMED = Round(False, "sent"), Round(True, f"error: a key {TOLD}")


@pytest.mark.parametrize("rounds, hooked, good", (
    ([SENT, NAMED], True, True), ([SENT, SENT], False, True), ([SENT, SENT], True, False), ([SENT, NAMED], False, False),
    ([NAMED, Round(True, "sent")], True, False), ([NAMED, Round(False, f"error: a key {TOLD}")], True, False),
))
def test_the_driver_must_tell_each_time_and_only_then(rounds, hooked, good):
    assert (faults(rounds, hooked) == []) is good
