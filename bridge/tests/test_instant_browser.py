"""The rules of qa/live/instant_browser.py: what counts as a command that worked in a real browser."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa" / "live"))
from instant_commands import STEPS, Page, Seen, Step, faults, page_of  # noqa: E402

from openskydive_bridge.instant import match  # noqa: E402

START = Page(tab=1, width=1000)


def seen(page: Page, **changed) -> Seen:
    return Seen(**{"page": page, "ending": "done", "model_calls": 0, "elsewhere": 0, **changed})


@pytest.mark.parametrize("step, page", [
    (Step("next tab", tabs=1), Page(tab=2, width=1000)),
    (Step("previous tab", tabs=-1), Page(tab=3, width=1000)),
    (Step("zoom in", zoom="in"), Page(tab=1, width=900)),
    (Step("zoom out", zoom="out"), Page(tab=1, width=1100)),
    (Step("reset zoom", zoom="base"), Page(tab=1, width=1000)),
    (Step("next tab", mode="dry"), START),
])
def test_a_command_that_did_what_it_says_has_no_fault(step, page):
    assert faults(step, START, START, seen(page)) == []


@pytest.mark.parametrize("step, now, said", [
    (Step("next tab", tabs=1), seen(START), "tab 1 is showing, not tab 2"),
    (Step("next tab", tabs=1), seen(Page(tab=3, width=1000)), "tab 3 is showing, not tab 2"),
    (Step("zoom in", zoom="in"), seen(START), "the page did not zoom in"),
    (Step("zoom out", zoom="out"), seen(Page(tab=1, width=900)), "the page did not zoom out"),
    (Step("reset zoom", zoom="base"), seen(Page(tab=1, width=900)), "the zoom is not back"),
    (Step("next tab", tabs=1), seen(Page(tab=2, width=900)), "the zoom changed"),
    (Step("next tab", tabs=1), seen(Page(tab=2, width=1000), model_calls=1), "the model was asked 1 time(s)"),
    (Step("next tab", tabs=1), seen(Page(tab=2, width=1000), elsewhere=1), "another window changed"),
    (Step("next tab", tabs=1), seen(Page(tab=2, width=1000), ending="failed: x"), "it ended with failed: x"),
    (Step("next tab and reload", asks_model=True), seen(START), "the model was not asked"),
    (Step("next tab", mode="dry"), seen(Page(tab=2, width=1000)), "tab 2 is showing, not tab 1"),
])
def test_what_went_wrong_is_named(step, now, said):
    assert faults(step, START, START, now) == [said]


def test_the_page_is_the_one_that_showed_itself_last():
    class Event:
        def __init__(self, win, tab, visible, width):
            self.win, self.tab, self.visible, self.width = win, tab, visible, width

    events = [Event("W2", "T1", True, 1000), Event("W2", "T2", False, 1000), Event("W2", "T2", True, 990), Event("W1", "A", True, 500)]
    assert page_of(events) == Page(tab=2, width=990)
    assert page_of([]) is None


def test_every_command_that_runs_without_a_model_is_tried_in_the_browser():
    tried = {match(step.words).action for step in STEPS if not step.asks_model and step.mode == "act"}
    assert tried == {"next_tab", "prev_tab", "zoom_in", "zoom_out", "zoom_reset"}
    assert all(match(step.words) is None for step in STEPS if step.asks_model)


def test_the_steps_come_in_a_row_and_in_both_languages():
    assert [step.words for step in STEPS[:2]] == ["next tab", "next tab"]
    assert any(ord(letter) > 0x3000 for step in STEPS for letter in step.words)
