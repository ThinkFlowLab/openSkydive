"""How live_notepad_keys.py judges a shortcut for Notepad."""

import pytest

from tests.live_notepad_keys import BEGINS, Came, faults

BEFORE = BEGINS + "b"
REFUSED = "error: the shortcut was not sent\nEffect: none"


@pytest.mark.parametrize("came, arrives", (
    (Came("sent", BEFORE, BEFORE), True), (Came("sent", BEFORE, BEFORE), None), (Came(REFUSED, BEFORE, BEGINS), False), (Came(REFUSED, BEFORE, BEGINS), None),
    (Came("sent", BEFORE + "x", BEFORE, 1), None), (Came("sent", BEFORE + "x", BEFORE + "x", 1), None), (Came(REFUSED, BEFORE + "x", BEGINS, 1), None),
))
def test_a_whole_shortcut_and_a_refusal_have_no_fault(came, arrives):
    assert faults(came, BEFORE, arrives) == []


@pytest.mark.parametrize("came, arrives, said", (
    (Came("sent", BEFORE + "s", BEGINS), None, "the text is"), (Came(REFUSED, BEFORE + "s", BEGINS), False, "the text is"),
    (Came("sent", BEFORE, BEFORE, 1), None, "after 1 typed letters"), (Came("error: lost\nEffect: possible", BEFORE, BEGINS), None, "does not know"),
    (Came(REFUSED, BEFORE, BEGINS), True, "the driver says"), (Came("sent", BEFORE, BEFORE), False, "the driver says"),
    (Came(REFUSED, BEFORE, BEFORE), False, "the file has"), (Came("sent", BEFORE, "other text"), True, "the file has"),
    (Came("sent", BEFORE, BEGINS), True, "not saved"),
))
def test_what_went_wrong_is_said(came, arrives, said):
    assert any(said in fault for fault in faults(came, BEFORE, arrives))
