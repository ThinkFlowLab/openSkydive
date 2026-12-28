"""The judges of live_own_field.py."""

import pytest

from tests.live_own_field import Round, at_the_back, in_front

REFUSED = "error: the old text could not be selected, so nothing was typed; try again"


@pytest.mark.parametrize("each, good", (
    (Round(["X", "char"], "startx", REFUSED, None), True), (Round(["X", "char"], "startx", "Native replacement returned.", None), True), (Round([], "", REFUSED, None), True), (Round(["Ctrl+A", "Ctrl+X"], "", REFUSED, None), False),
    (Round(["X", "char"], "startx", "error: the user took over during directed input", None), True), (Round(["Ctrl+A", "char"], "new", "dispatched", None), False), (Round(["Ctrl+A", "Ctrl+X", "char"], "new", "dispatched", None), False),
))
def test_in_front_no_key_may_come_with_ctrl(each, good):
    assert (in_front(each) == "") is good


@pytest.mark.parametrize("each, good", (
    (Round(["Ctrl+A", "char"], "new", "dispatched", None), True), (Round(["char"], "new", "dispatched", None), False), (Round(["Ctrl+A"], "start", REFUSED, None), False),
))
def test_at_the_back_the_old_text_is_replaced_by_the_way_that_borrows_ctrl(each, good):
    assert (at_the_back(each) == "") is good
