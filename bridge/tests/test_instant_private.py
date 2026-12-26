"""An instant command in Private mode on macOS: it goes to the shared app's window in front, or to the agent."""

import contextlib
import io
from types import SimpleNamespace

import pytest

from openskydive_bridge import session as session_mod
from openskydive_bridge.driver import Driving
from openskydive_bridge.instant import Target
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.scope import OneApp
from openskydive_bridge.session import Session

from .test_instant import FakeDesktop, RecordingPlanner, _auto_ack_keys, _wait_for

APP = "Google Chrome"
OTHER = 'Window 1: "Other - Google Chrome" (not expanded); window=1'
# As the driver writes it: the window's name is left out of its line when the tree says it.
NAMED_IN_THE_TREE = "Window 0: (main, current, reports input); window=0"
TREE = '0 standard window One - Google Chrome, Document: http://127.0.0.1/One\n\t3 container\n\t\t18 HTML content One'


class Browser:
    def __init__(self, *lines: str) -> None:
        self.text = f'App: "{APP}".\n' + "\n".join(lines)
        self.pressed: list[tuple] = []
        self.asked_for: set[str] = set()

    def app(self, name: str) -> "Browser":
        self.asked_for.add(name)
        return self

    def read(self, *, view: str) -> SimpleNamespace:
        return SimpleNamespace(text=self.text)

    def press_key(self, keys: str, *, window: int | None = None) -> None:
        self.pressed.append((keys, window))


class Desktop(FakeDesktop):
    def __init__(self, browser: Browser) -> None:
        super().__init__()
        self.browser = browser

    async def call(self, title: str, code: str, *, real_keys: str | None = None) -> dict:
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            exec(code, {"computer": self.browser})  # noqa: S102 - our own generated code
        return {"content": [{"type": "text", "text": said.getvalue()}], "isError": False}


async def told(monkeypatch, browser: Browser, title: str | None) -> tuple[list[tuple], int]:
    """(what was pressed, how often the agent got the request)"""
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")
    events: list[Event] = []
    planner = RecordingPlanner()
    session = Session(planner, lambda _: None, confirm=True, driving=Driving(Desktop(browser), lambda _: None), scope=OneApp(APP), instant=True,
                      instant_target=lambda: Target(APP, window=66, title=title, visible_count=2))
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t", "text": "zoom in", "mode": "act"}))
    await _wait_for(events, "done")
    await session.close()
    assert browser.asked_for == {APP}
    return browser.pressed, len(planner.queries)


@pytest.mark.parametrize("title", ("One", None))  # without Screen Recording the bridge does not know the title
@pytest.mark.parametrize("lines", (
    (OTHER, NAMED_IN_THE_TREE, TREE),
    (OTHER, 'Window 0: "One - Google Chrome" (current, reports input); window=0', "Reported AX focus in window 0 at capture: element 18."),
    (NAMED_IN_THE_TREE, 'Interface source 2: "Window" (parent=0, not expanded); window=2 (unclassified)', TREE),
    (f'Window 0: "One - Google Chrome", App: "{APP}"; computer.app(\'x\').read(window=0).', TREE),
), ids=("named in the tree", "named in its line", "a mark of macOS", "one window"))
async def test_the_keys_go_to_the_window_in_front(monkeypatch, lines, title):
    assert await told(monkeypatch, Browser(*lines), title) == ([("cmd+=", 0)], 0)


async def test_two_windows_of_the_same_name_are_told_apart_by_the_one_in_front(monkeypatch):
    lines = 'Window 0: "One - Google Chrome" (not expanded); window=0', 'Window 3: "One - Google Chrome" (current, reports input); window=3'
    assert await told(monkeypatch, Browser(*lines), "One") == ([("cmd+=", 3)], 0)


@pytest.mark.parametrize("lines", (
    (OTHER, 'Window 0: "One - Google Chrome" (current); window=0', TREE),
    (OTHER, 'Window 0: "One - Google Chrome" (main, reports input); window=0', TREE),
    ('Window 1: "Other (current, reports input)" (not expanded); window=1', 'Window 0: "One" (main); window=0'),
    ('Window 1: "Other - Google Chrome" (current, reports input); window=1', 'Window 0: "One" (not expanded); window=0', "0 standard window Other"),
    (TREE,),
), ids=("not with the keyboard", "not the one read", "a page that says so", "another page", "no window"))
async def test_what_is_not_sure_goes_to_the_agent_and_no_key_is_pressed(monkeypatch, lines):
    assert await told(monkeypatch, Browser(*lines), "One") == ([], 1)


async def test_a_long_title_counts_by_its_beginning(monkeypatch):
    """The driver may cut a title that the system gives whole."""
    title = "A page with a very long title that says what it is about"
    assert await told(monkeypatch, Browser(OTHER, f'Window 0: "{title[:40]}…" (current, reports input); window=0'), title) == ([("cmd+=", 0)], 0)
