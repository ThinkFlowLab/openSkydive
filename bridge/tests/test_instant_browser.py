"""The rules of qa/live/instant_browser.py: what counts as a command that worked in a real browser."""

import json
import queue
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa" / "live"))
import instant_browser  # noqa: E402
from instant_commands import (  # noqa: E402
    STEPS, Seen, Step, Tab, Window, bookmarks, faults, leaves_the_page, loads_again, nothing, presses, scrolls, shows, tabs, text, ticks, zooms,
)

from instant_pages import Browser  # noqa: E402
from PIL import Image  # noqa: E402

from openskydive_bridge import commands  # noqa: E402
from openskydive_bridge.instant import match  # noqa: E402

PAGE = Tab("One", width=1000, scroll=500, bottom=4000, loaded=1.0, text="abc")
START = Window(("a", "b", "c"), PAGE)
UNTRIED = {"home_page", *(f"tab_{number}" for number in range(4, 9))}  # a window of three tabs, whose home page is the new tab


def now(**changed) -> Window:
    return replace(START, front=replace(PAGE, **changed))


def seen(window: Window, **changed) -> Seen:
    return Seen(**{"window": window, "ending": "done", "said": "Done.", "model_calls": 0, "others_changed": False, **changed})


@pytest.mark.parametrize("change, window", [
    (nothing, START),
    (nothing, now(width=1002)),
    (shows("Two"), now(name="Two", scroll=0, loaded=2.0)),
    (tabs(+1, "New Tab"), Window(("a", "b", "c", "d"), Tab("New Tab"))),
    (tabs(-1, "Two"), Window(("a", "b"), Tab("Two"))),
    (zooms("in"), now(width=900, scroll=550, bottom=4500)),
    (zooms("out"), now(width=1100)),
    (zooms("base"), START),
    (scrolls("down"), now(scroll=501)),
    (scrolls("up"), now(scroll=499)),
    (scrolls("top"), now(scroll=0)),
    (scrolls("bottom"), now(scroll=3998)),
    (loads_again, now(loaded=2.0, scroll=0)),
    (leaves_the_page, now(focused=False)),
    (text("abcabc"), now(text="abcabc")),
    (bookmarks, replace(START, bookmarks=1)),
    (presses("Save"), now(pressed=("Save",), focused=False)),
    (ticks("A", "B"), now(ticked=("A", "B"), focused=False)),
])
def test_a_command_that_did_what_it_says_has_no_fault(change, window):
    assert faults(Step("x", change), START, START, seen(window)) == []


@pytest.mark.parametrize("change, window, said", [
    (nothing, now(name="Two"), "the page's name changed"),
    (nothing, now(scroll=501, text=""), "the page's scroll, text changed"),
    (nothing, replace(START, tabs=("a", "b")), "the tabs changed"),
    (shows("Two"), START, "One is showing, not Two"),
    (shows("One"), replace(START, tabs=("a",)), "the number of tabs changed"),
    (tabs(+1, "New Tab"), START, "+0 tabs, not +1"),
    (tabs(-1, "Two"), Window(("a", "b"), PAGE), "One is showing, not Two"),
    (zooms("in"), START, "the zoom is wrong: 1000 px wide before, 1000 now"),
    (zooms("in"), now(width=997), "the zoom is wrong: 1000 px wide before, 997 now"),
    (zooms("out"), now(width=1003), "the zoom is wrong: 1000 px wide before, 1003 now"),
    (zooms("base"), now(width=900), "the zoom is wrong: 1000 px wide before, 900 now"),
    (zooms("in"), now(width=900, name="Two"), "the page's name changed"),
    (scrolls("down"), START, "scrolled from 500 to 500"),
    (scrolls("up"), START, "scrolled from 500 to 500"),
    (scrolls("top"), now(scroll=1), "scrolled from 500 to 1"),
    (scrolls("bottom"), now(scroll=3996), "scrolled from 500 to 3996"),
    (scrolls("down"), now(scroll=900, width=900), "the page's width changed"),
    (loads_again, START, "the page was not loaded again"),
    (loads_again, now(loaded=2.0, name="Two"), "the page's name changed"),
    (leaves_the_page, START, "the page still has the keys"),
    (leaves_the_page, now(focused=False, name="Two"), "the page's name changed"),
    (text(""), START, "the field says 'abc', not ''"),
    (text(""), now(text="", scroll=0), "the page's scroll changed"),
    (bookmarks, START, "there is no new bookmark"),
    (ticks("A"), START, "ticked: nothing"),
    (ticks("A"), now(ticked=("A", "B")), "ticked: A, B"),
    (ticks("A"), now(ticked=("A",), pressed=("A",)), "the page's pressed changed"),
    (presses("Save"), START, "pressed: nothing, not Save"),
    (presses("Save"), now(pressed=("Save", "Save")), "pressed: Save, Save, not Save"),
    (presses("Save"), now(pressed=("Save",), scroll=0), "the page's scroll changed"),
])
def test_what_went_wrong_is_named(change, window, said):
    assert faults(Step("x", change), START, START, seen(window)) == [said]


def test_a_reset_goes_back_to_the_zoom_of_the_start():
    assert faults(Step("x", zooms("base")), now(width=1200), START, seen(now(width=1201))) == []


@pytest.mark.parametrize("step, changed, said", [
    (Step("x", nothing), {"ending": "failed: x"}, "it ended with failed: x"),
    (Step("x", nothing), {"others_changed": True}, "another window changed"),
    (Step("x", nothing, says="already"), {}, "it said 'Done.'"),
    (Step("x", nothing), {"model_calls": 1}, "the model was asked 1 time(s)"),
    (Step("x", nothing, asks_model=True), {}, "the model was not asked"),
])
def test_how_it_ended_counts_too(step, changed, said):
    assert faults(step, START, START, seen(START, **changed)) == [said]


def test_a_request_for_the_model_may_ask_it():
    assert faults(Step("x", nothing, asks_model=True), START, START, seen(START, model_calls=2)) == []


def test_every_command_that_runs_without_a_model_is_tried_in_the_browser():
    tried = {match(step.words).action for step in STEPS if not step.asks_model and step.mode == "act"}
    assert tried == (commands.ALL.keys() | commands.AIMED.keys()) - UNTRIED
    given = {step.words for step in STEPS if step.asks_model and (found := match(step.words)) and found.action not in commands.AIMED}
    assert given == set()


def test_the_steps_come_in_a_row_and_in_both_languages():
    assert ("next tab", "next tab") in zip([step.words for step in STEPS], [step.words for step in STEPS[1:]])
    assert any(ord(letter) > 0x3000 for step in STEPS for letter in step.words)


class OnePage:
    """Stands in for the browser and the bridge: a command presses its button, and the model is asked once at the start."""

    def __init__(self, *_: object) -> None:
        self.pressed: tuple[str, ...] = ()
        self.shown: list[str] = []
        self.requests = ["at the start"]
        self.env: dict[str, str] = {}
        self.q: queue.Queue = queue.Queue()

    def window(self) -> Window:
        return now(pressed=self.pressed)

    def others(self) -> list[tuple]:
        return [("Other", 1)]

    def show(self, name: str) -> None:
        self.shown.append(name)

    def send(self, line: dict) -> None:
        if line["type"] in ("start", "follow_up"):
            self.pressed += ("Save",)
            self.q.put((0, json.dumps({"type": "done", "summary": "Pressed “Save”."})))

    def close(self) -> None:
        pass


def test_a_run_keeps_what_it_saw(tmp_path, monkeypatch):
    page = OnePage()

    async def tree() -> str:
        return "the tree"

    for name in ("Browser", "Bridge", "ScriptedModel"):
        monkeypatch.setattr(instant_browser, name, lambda *_: page)
    monkeypatch.setattr(instant_browser, "tree", tree)
    monkeypatch.setattr(instant_browser, "FILM_EVERY_S", 0.001)
    monkeypatch.setattr(instant_browser.ImageGrab, "grab", lambda: Image.new("RGB", (96, 72)))
    monkeypatch.setattr(instant_browser, "STEPS", (Step("click save", presses("Save"), on="Two", says="Pressed"), Step("click save", presses("Save"))))
    monkeypatch.setenv("OPENSKYDIVE_RUN_LOGS", "elsewhere")
    assert instant_browser.run(tmp_path, ()) == 0
    assert page.shown == ["Two", "Two"]  # before the first command, and for the tree at the end
    assert instant_browser.os.environ["OPENSKYDIVE_RUN_LOGS"] == str(tmp_path / "runs")
    assert (tmp_path / "tree.txt").read_text() == "the tree"
    assert {"01.png", "02.png", "film.gif", "steps.jsonl"} <= {path.name for path in tmp_path.iterdir()}


def test_a_page_is_brought_to_the_front_by_its_title(monkeypatch):
    browser, asked = Browser.__new__(Browser), []
    monkeypatch.setattr(browser, "_targets", lambda: [{"title": "One"}, {"title": "Two"}])
    monkeypatch.setattr(browser, "_ask", lambda target, method, params: asked.append((target["title"], method)))
    monkeypatch.setattr(browser, "window", lambda: now(name=asked[-1][0]))
    browser.show("Two")
    assert asked == [("Two", "Page.bringToFront")]
