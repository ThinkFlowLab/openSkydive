"""The judges of live_own_field.py."""

import pytest

from tests.live_own_field import Round, at_the_back, in_front

REFUSED = "error: the old text could not be selected, so nothing was typed; empty the field first"
UNCHANGED = "dispatched, Native replacement returned. Control value: unchanged."


@pytest.mark.parametrize("keys, text, answer, good", (
    (["X", "char"], "startx", REFUSED, True), (["X", "char"], "startx", UNCHANGED, True), ([], "start", REFUSED, True),
    (["X", "char"], "startx", "error: the user took over during directed input", True), (["Ctrl+A", "Ctrl+X"], "", REFUSED, False),
    (["Ctrl+A", "char"], "new", "dispatched", False), (["Ctrl+A", "Ctrl+X", "char"], "new", "dispatched", False), (["Ctrl+A"], "start", REFUSED, False),
    (["Packet", "char"], "startnew", "dispatched", False), (["X", "char"], "", REFUSED, False), (["X", "char"], "x", REFUSED, False), (["X", "char"], "start", REFUSED, False),
))
def test_in_front_no_key_comes_with_ctrl_and_the_old_text_stays_whole(keys, text, answer, good):
    assert (in_front(Round(keys, "start", text, answer, None)) == "") is good


@pytest.mark.parametrize("keys, text, answer, good", (
    (["Ctrl+A", "char"], "new", "dispatched", True), (["char"], "new", "dispatched", False), (["Ctrl+A"], "start", REFUSED, False),
))
def test_at_the_back_the_old_text_is_replaced_by_the_way_that_borrows_ctrl(keys, text, answer, good):
    assert (at_the_back(Round(keys, "start", text, answer, None)) == "") is good
