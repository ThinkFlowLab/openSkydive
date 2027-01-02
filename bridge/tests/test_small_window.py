"""Chrome's small windows on Windows, such as the one of a new bookmark: whose are they, and where does the next command go?"""

import asyncio
import ctypes
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from openskydive_bridge import driver_patches, instant
from openskydive_bridge import session as session_mod
from openskydive_bridge.driver import Driving
from openskydive_bridge.foreground import WindowsShow, browser_window
from openskydive_bridge.instant import Target
from openskydive_bridge.instant_agent import InstantAgent, LeftToTheAgent
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import EveryApp

from .test_instant import FailIfCalledPlanner, FakeDesktop, RecordingPlanner, _chrome_session, _said
from .test_show_app import DIALOG as ASKING
from .test_show_app import MAIN, SECOND, Dialogs, shows

BROWSER, SMALL, OTHER = 10, 20, 30
CHROME, EDGE, DIALOG = "Chrome_WidgetWin_1", "Chrome_WidgetWin_2", "#32770"


class Desktop32:
    """user32 for a browser window and a small window of its own in front of it."""

    def __init__(self, **small):
        browser = SimpleNamespace(owner=None, name=CHROME, style=0x200100, thread=1, enabled=True, title="Docs - Google Chrome")
        self.windows = {BROWSER: browser, SMALL: SimpleNamespace(**{**vars(browser), "owner": BROWSER, "style": 0x200080,
                                                                   "title": "Bookmark added", **small})}
        self.front = SMALL

    def GetForegroundWindow(self):  # noqa: N802 - user32's own names
        return self.front

    def GetWindow(self, window, which):  # noqa: N802
        assert which == 4  # GW_OWNER
        return self.windows[window].owner

    def GetWindowLongW(self, window, which):  # noqa: N802
        assert which == -20  # GWL_EXSTYLE
        return self.windows[window].style

    def GetClassNameW(self, window, text, size):  # noqa: N802
        text.value = self.windows[window].name[:size - 1]

    def GetWindowThreadProcessId(self, window, pid):  # noqa: N802
        return self.windows[window].thread

    def IsWindowEnabled(self, window):  # noqa: N802
        return self.windows[window].enabled

    def IsIconic(self, window):  # noqa: N802
        return False

    def GetWindowTextLengthW(self, window):  # noqa: N802
        return len(self.windows[window].title)

    def GetWindowTextW(self, window, text, size):  # noqa: N802
        text.value = self.windows[window].title


@pytest.mark.parametrize("small, browser, found", (
    ({}, {}, BROWSER),  # a new bookmark, the search among the tabs, a page's question for the location
    ({"name": EDGE}, {}, BROWSER),
    ({"owner": None}, {}, SMALL),
    ({"style": 0x200101}, {"enabled": False}, None),  # "Leave site?"
    ({"style": 0x200101}, {}, None),
    ({"style": 0x200181}, {}, None),
    ({}, {"enabled": False}, None),
    ({"name": DIALOG, "style": 0x10101, "thread": 2}, {"enabled": False}, None),  # the choice of a file
    ({"name": DIALOG}, {}, None),
    ({}, {"name": "MozillaWindowClass"}, None),
    ({"thread": 2}, {}, None),
    ({}, {"owner": OTHER}, None),
))
def test_only_a_small_window_that_asks_nothing_stands_for_its_browser(small, browser, found):
    user32 = Desktop32(**small)
    vars(user32.windows[BROWSER]).update(browser)
    assert browser_window(user32, SMALL) == found


@pytest.fixture
def reads(monkeypatch):
    def reader(user32, front="chrome"):
        monkeypatch.setattr(instant, "_user32", lambda: user32)
        monkeypatch.setattr(instant, "_kernel32", lambda: SimpleNamespace())
        monkeypatch.setattr(instant, "_declare_show", lambda user32, kernel32: None)
        monkeypatch.setattr(WindowsShow, "_program", lambda self, window: front)
        monkeypatch.setattr(instant, "is_cloaked", lambda window: False)
        monkeypatch.setattr(ctypes, "windll", SimpleNamespace(), raising=False)
        return instant._win_target_reader()()  # noqa: SLF001

    return reader


TARGET = Target("Google Chrome", window=BROWSER, title="Docs - Google Chrome", program="chrome")


def test_the_reader_names_the_browser_window_and_the_small_one_in_front(reads):
    user32 = Desktop32()
    assert reads(user32) == replace(TARGET, small_window=SMALL)
    user32.front = BROWSER
    assert reads(user32) == TARGET


def test_a_dialog_of_the_browser_is_no_target(reads):
    assert reads(Desktop32(style=0x200101)) is None


@pytest.mark.parametrize("enabled, found", ((True, TARGET), (False, None)))
def test_a_dialog_behind_the_bar_leaves_the_command_to_the_model(reads, monkeypatch, enabled, found):
    """The bar is in front while the person types. The list of windows has the browser's own, which waits for the dialog."""
    user32 = Desktop32(title="openSkydive", owner=None)
    user32.windows[BROWSER].enabled = enabled
    monkeypatch.setattr(WindowsShow, "_listed", lambda self: [(SMALL, "openSkydive", instant.OWN_PROGRAM), (BROWSER, TARGET.title, "chrome")])
    assert reads(user32, front="openskydive") == found


class Show:
    """Brings the browser window to the front, or not."""

    def __init__(self, works: bool) -> None:
        self.works, self.asked = works, []

    def __call__(self, name: str, titles: tuple[str, ...], wanted) -> bool:
        raise AssertionError("an instant command shows no app")

    def bring(self, window: int, wanted) -> bool:
        self.asked.append(window)
        return self.works


@pytest.fixture(autouse=True)
def _on_windows(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "win32")
    monkeypatch.setattr(driver_patches, "offers_real_keys", lambda: True)


def _session(planner, desktop, events, show, *seen, **given):
    """``seen``: what each look at the front finds, the last one again and again."""
    looks = list(seen)
    return _chrome_session(planner, desktop, events, driving=Driving(desktop, lambda _: None), show=show,
                           instant_target=lambda: looks.pop(0) if len(looks) > 1 else looks[0], **given)


COVERED = replace(TARGET, small_window=SMALL)


async def test_the_next_command_goes_to_the_browser_window_once_it_is_in_front():
    desktop, events, show = FakeDesktop(), [], Show(works=True)
    session = _session(FailIfCalledPlanner(), desktop, events, show, COVERED)
    await _said(session, events, "start", "tab 3")
    assert show.asked == [BROWSER] and desktop.real_keys == ["ctrl+3"]
    await session.close()


async def test_a_window_already_in_front_is_left_alone():
    desktop, events, show = FakeDesktop(), [], Show(works=True)
    session = _session(FailIfCalledPlanner(), desktop, events, show, COVERED, TARGET)
    await _said(session, events, "start", "tab 3")
    assert show.asked == [] and desktop.real_keys == ["ctrl+3"]
    await session.close()


async def test_a_dialog_that_came_after_the_last_look_gets_no_shortcut_of_the_browser_s():
    user32 = Dialogs()  # MAIN is the browser's window, disabled, with its dialog in front
    user32.front = ASKING
    planner, desktop, events = RecordingPlanner(), FakeDesktop(), []
    session = _session(planner, desktop, events, shows(user32, refused=True)[0],
                       replace(TARGET, window=MAIN, small_window=SECOND))
    await _said(session, events, "start", "tab 3")
    assert desktop.real_keys == [] and planner.queries
    await session.close()


@pytest.mark.parametrize("show", (Show(works=False), None))
async def test_nothing_is_sent_when_the_browser_window_does_not_come_to_the_front(show):
    desktop, events, planner = FakeDesktop(), [], RecordingPlanner()
    session = _session(planner, desktop, events, show, COVERED)
    await _said(session, events, "start", "tab 3")
    assert desktop.calls == [] and len(planner.queries) == 1
    await session.close()


@pytest.mark.parametrize("command", ("pause", "stop"))
async def test_a_window_still_being_brought_forward_is_not_wanted_after_a_pause_or_stop(command):
    class Slow(Show):
        def bring(self, window: int, wanted) -> bool:
            self.asked.append(window)
            until = time.monotonic() + 5
            while (still := wanted()) and time.monotonic() < until:
                time.sleep(0.01)
            self.ended.append(still)
            return False

    desktop, events, show = FakeDesktop(), [], Slow(works=False)
    show.ended = []
    session = _session(RecordingPlanner(), desktop, events, show, COVERED)
    await session.handle(Command("start", {"task": "t1", "text": "tab 3", "mode": "act"}))
    await _until(lambda: show.asked)
    assert show.ended == []
    await session.handle(Command(command, {"task": "t1"}))
    await _until(lambda: show.ended)
    assert show.ended == [False] and desktop.calls == []
    await session.close()


async def _until(seen) -> None:
    async with asyncio.timeout(3):
        while not seen():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("mode", ("dry", "guide"))
async def test_other_modes_bring_nothing_forward(mode):
    desktop, events, show = FakeDesktop(), [], Show(works=True)
    session = _session(FailIfCalledPlanner(), desktop, events, show, COVERED)
    await _said(session, events, "start", "tab 3", mode=mode)
    assert show.asked == [] and desktop.calls == []
    await session.close()


@pytest.mark.parametrize("words", ("select all", "copy that", "cut that", "paste", "undo", "redo"))
@pytest.mark.parametrize("seen", ((COVERED,), (TARGET, COVERED)))
async def test_what_may_mean_the_small_window_s_own_field_goes_to_the_model(words, seen):
    """Also when that window is seen only at the last look, as Edge's search field under openSkydive's bar."""
    desktop, events, planner, show = FakeDesktop(), [], RecordingPlanner(), Show(works=True)
    session = _session(planner, desktop, events, show, *seen)
    await _said(session, events, "start", words)
    assert desktop.calls == [] and show.asked == [] and len(planner.queries) == 1
    await session.close()


async def test_the_same_words_reach_a_page_with_no_small_window_over_it():
    desktop, events = FakeDesktop(), []
    session = _session(FailIfCalledPlanner(), desktop, events, Show(works=True), TARGET)
    await _said(session, events, "start", "select all")
    assert desktop.real_keys == ["ctrl+a"]
    await session.close()


@pytest.mark.parametrize("words, said", (("tab 3", "nothing was sent"), ("切换到第三个标签页", "已停止发送快捷键")))
async def test_without_an_agent_the_person_reads_that_nothing_was_sent(words, said):
    intent = instant.match(words)
    step = instant.build_step(intent, target=TARGET, scope=EveryApp(), platform="win32")
    desktop = FakeDesktop()
    agent = InstantAgent(step, desktop, recheck_target=lambda: LeftToTheAgent("done.notInFront"))

    async def authorize(title, code, **given):
        return None

    authorize.real_keys_next = AsyncMock()
    assert said in await agent.run(words, "c", lambda *event: None, authorize)
    assert desktop.calls == []
