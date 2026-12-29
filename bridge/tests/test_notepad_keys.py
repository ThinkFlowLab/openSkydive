"""How live_notepad_keys.py judges a shortcut for Notepad."""

import pytest

from tests.live_notepad_keys import BEGINS, TRIALS, Came, Notepad, Round, faults, told, unproven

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


@pytest.mark.parametrize("error, waits", (("bounded UIA observation budget exhausted", True), ("the driver ended", False)))
def test_only_a_listing_that_ran_out_of_time_is_asked_for_again(tmp_path, error, waits):
    class Slow:
        def list_windows(self, app_name: str) -> None:
            raise RuntimeError(f"inspect [request]: {error}")

    note = Notepad.__new__(Notepad)
    note.file, note._computer = tmp_path / "a.txt", Slow()
    if waits:
        assert note._row() is None
    else:
        with pytest.raises(RuntimeError, match=error):
            note._row()


def rounds(*moments: tuple[float | None, bool]) -> list[Round]:
    return [Round(Came("sent", BEFORE, BEFORE), [], 0.2, after, still) for after, still in moments]


LETTER, BUSY, BUSY_LETTER = TRIALS[5:]


def test_each_trial_says_how_near_the_letter_came_and_whether_notepad_stood_still():
    assert told(LETTER, rounds((-4.0, False), (2.5, False), (9.0, False))) == "0 refused, the letter came first 1 times and after it 2 times, the nearest 2.5 ms away"
    assert told(BUSY, rounds((None, True), (None, False))) == "0 refused, Notepad stood still at the shortcut 1 times"


@pytest.mark.parametrize("trial, shown, proven", (
    (LETTER, rounds((-4.0, False), (2.5, False)), True), (LETTER, rounds((2.5, False), (3.0, False)), False), (LETTER, rounds((None, False)), False),
    (BUSY, rounds((None, True), (None, False)), True), (BUSY, rounds((None, False)), False), (BUSY_LETTER, rounds((1.0, True)), True),
    (TRIALS[0], rounds((None, False)), True),
))
def test_a_trial_without_the_overlap_it_is_for_fails(trial, shown, proven):
    assert (unproven(trial, shown) == []) is proven
