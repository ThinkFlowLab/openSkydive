"""The judge of live_menu_command.py."""

import pytest

from tests.live_menu_command import TRIALS, fault

FRONT, _, BACK = TRIALS[:3]


@pytest.mark.parametrize("trial, answer, saved, good", (
    (FRONT, "error: not sent", 0, True), (FRONT, "error: not sent", 1, False), (FRONT, "Invoked", 1, False), (FRONT, "Invoked", 0, False),
    (BACK, "Invoked", 1, True), (BACK, "Invoked", 2, False), (BACK, "error: not sent", 0, False),
))
def test_a_command_in_front_must_be_refused_and_one_at_the_back_must_run_once(trial, answer, saved, good):
    assert (fault(trial, answer, saved) == "") is good
