"""The judge of live_front_paste.py."""

from dataclasses import replace

import pytest

from tests.live_front_paste import MINE, Shot, fault, told

SENT, NOTHING, UNSURE = "dispatched", "error: nothing was pasted", "error: it can paste later"
GOOD = Shot("<1:zz>", "<1:zz>", False, False, SENT, 0.04, ())


@pytest.mark.parametrize("shot, must_arrive, good", (
    (GOOD, True, True), (GOOD, False, True), (replace(GOOD, new="", answer=NOTHING), False, True), (replace(GOOD, new="", answer=NOTHING), True, False),
    (replace(GOOD, new=""), False, False), (replace(GOOD, joined=True), False, False), (replace(GOOD, new="x<1:zz>", letter=True), False, True),
    (replace(GOOD, new="<1:zz>x", letter=True), False, True), (replace(GOOD, new="x", letter=True, answer=NOTHING), False, True),
    (replace(GOOD, new="<1:zz><1:zz>"), False, False), (replace(GOOD, new="<1:z"), True, False), (replace(GOOD, new="x<1:zz>"), True, False),
    (replace(GOOD, new=MINE), False, False), (replace(GOOD, new=MINE, answer=UNSURE), False, True), (replace(GOOD, new="<1:zz><1:zz>", answer=UNSURE), False, False),
    (replace(GOOD, clipboard=("the clipboard is not empty",)), True, False),
))
def test_a_paste_arrives_whole_once_or_is_refused(shot, must_arrive, good):
    assert (fault(shot, must_arrive) == "") is good


def test_the_counts_say_what_came_into_the_field():
    said = told([GOOD, GOOD, replace(GOOD, joined=True), replace(GOOD, new="x", letter=True, answer=NOTHING), replace(GOOD, new=MINE, answer=UNSURE)])
    assert said == ("whole 3, the person's own instead 1, with a joined letter 1, with a plain letter 1 of 5; "
                    "the driver: 3 times 'sent'; 1 times 'error: nothing was pasted'; 1 times 'error: it can paste later'")
