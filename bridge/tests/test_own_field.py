"""The judges of live_own_field.py."""

import pytest

from tests.live_own_field import Round, at_the_back, in_front

REFUSED = "error: the old text could not be selected, so nothing was typed; try again"


@pytest.mark.parametrize("each, good", (
    (Round(["X", "char"], "startx", REFUSED), True), (Round([], "", REFUSED), True), (Round(["Ctrl+A", "Ctrl+X"], "", REFUSED), False),
    (Round(["Ctrl+A", "char"], "new", "dispatched"), False), (Round(["Ctrl+A", "Ctrl+X", "char"], "new", "dispatched"), False),
))
def test_in_front_no_letter_may_come_with_ctrl_and_the_driver_must_refuse(each, good):
    assert (in_front(each) == "") is good


@pytest.mark.parametrize("each, good", (
    (Round(["Ctrl+A", "char"], "new", "dispatched"), True), (Round(["char"], "new", "dispatched"), False), (Round(["Ctrl+A"], "start", REFUSED), False),
))
def test_at_the_back_the_old_text_is_replaced_by_the_way_that_borrows_ctrl(each, good):
    assert (at_the_back(each) == "") is good
