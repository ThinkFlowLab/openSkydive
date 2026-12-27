"""Scrolling by command: the page moves and the control that has the keyboard keeps its value (issue 787)."""

from collections.abc import Callable

import pytest

from openskydive_bridge import driver_patches, session as session_mod
from openskydive_bridge.instant import Target, _only_to_the_app
from openskydive_bridge.page_focus import PageFocus
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.scope import EveryApp, OneApp

from .test_instant import FakeDesktop, RecordingPlanner, _chrome_session, _wait_for

CHROME = Target("Google Chrome", window=7, title="Docs - Google Chrome", visible_count=1)
DOCUMENT, BUTTON, CHECK_BOX, LINK, RADIO = 50030, 50000, 50002, 50005, 50013  # what Windows calls the control that has the keyboard
SLIDER, PANE, EDIT, SPINNER, LIST_ITEM, COMBO_BOX = 50015, 50033, 50004, 50016, 50007, 50003


@pytest.fixture(autouse=True)
def _a_driver_with_real_keys(monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_real_keys", lambda: True)
    monkeypatch.setattr("time.sleep", lambda seconds: None)


class Conversation:
    """One session with a browser in front, to which one command after another is said."""

    def __init__(self, monkeypatch, platform: str, desktop: FakeDesktop, **given: object) -> None:
        monkeypatch.setattr(session_mod, "PLATFORM", platform)
        self.events: list[Event] = []
        self.planner = RecordingPlanner()
        self.desktop = desktop
        self.session = _chrome_session(self.planner, desktop, self.events, **{"instant_target": lambda: CHROME, "instant_focus": PageFocus(never) if platform == "win32" else None, **given})
        self._kind = "start"

    async def say(self, words: str, mode: str = "act") -> Event:
        self.events.clear()
        await self.session.handle(Command("set_mode", {"mode": mode}))
        await self.session.handle(Command(self._kind, {"task": "t", "text": words, "mode": mode}))
        self._kind = "follow_up"
        return await _wait_for(self.events, "done", "failed")

def never() -> int:
    raise AssertionError("what has the keyboard does not matter here")


def focus_of(*kinds: int | None) -> Callable[[], int | None]:
    """One answer for each look; the last one stays."""
    left = list(kinds)
    return lambda: left.pop(0) if len(left) > 1 else left[0]


def broken() -> int:
    raise OSError("no answer")


@pytest.mark.parametrize("words, key", (("scroll to the top", "home"), ("滚动到底部", "end")))
@pytest.mark.parametrize("focus, pressed", (
    (focus_of(DOCUMENT), True),
    (focus_of(PANE, None, DOCUMENT), True),  # a browser answers with its window until it has built the page's tree
    *((focus_of(kind), True) for kind in (BUTTON, CHECK_BOX, LINK, RADIO)),
    *((focus_of(kind), False) for kind in (SLIDER, EDIT, SPINNER, LIST_ITEM, COMBO_BOX, PANE, None)), (broken, False),
), ids=("page", "page, late", "button", "check box", "link", "radio", "slider", "text", "number", "list", "closed list", "window", "unknown", "broken"))
async def test_windows_presses_home_and_end_only_when_they_scroll_the_page(monkeypatch, words, key, focus, pressed):
    monkeypatch.setattr("openskydive_bridge.page_focus.LOOKS_FOR_S", 0.2)
    monkeypatch.setattr("openskydive_bridge.page_focus.LOOKS_EVERY_S", 0.001)
    said = Conversation(monkeypatch, "win32", FakeDesktop(), instant_focus=PageFocus(focus))
    done = await said.say(words)
    assert done.type == "done"
    assert (said.desktop.real_keys, len(said.planner.queries)) == (([key], 0) if pressed else ([], 1))
    await said.session.close()


async def test_a_window_that_changed_while_the_keyboard_was_looked_at_gets_no_key(monkeypatch):
    fronts = [CHROME, CHROME]

    def focus() -> int:
        fronts[:] = [Target("Google Chrome", window=8, title="Mail", visible_count=1)]
        return DOCUMENT

    said = Conversation(monkeypatch, "win32", FakeDesktop(), instant_focus=PageFocus(focus), instant_target=lambda: fronts[0])
    done = await said.say("scroll to the top")
    assert (said.desktop.calls, done.fields["summary"].code) == ([], "done.windowChanged")
    await said.session.close()



async def test_other_shortcuts_do_not_ask_what_has_the_keyboard(monkeypatch):
    said = Conversation(monkeypatch, "win32", FakeDesktop())
    await said.say("next tab")
    assert said.desktop.real_keys == ["ctrl+tab"]
    await said.session.close()


async def test_the_look_at_the_keyboard_comes_after_the_bar_let_go_of_it(monkeypatch):
    """Typed in the bar, the command starts while the bar's own field has the keyboard."""
    order: list[str] = []
    looks = iter((True, True))

    def bar_in_front() -> bool:
        in_front = next(looks, False)
        order.append("bar" if in_front else "free")
        return in_front

    def focus() -> int:
        order.append("focus")
        return DOCUMENT

    said = Conversation(monkeypatch, "win32", FakeDesktop(), instant_focus=PageFocus(focus), bar_in_front=bar_in_front)
    await said.say("scroll to the top")
    assert order[:4] == ["bar", "bar", "free", "focus"] and said.desktop.real_keys == ["home"]
    await said.session.close()


@pytest.mark.parametrize("code, scope, kept", (
    ('computer.app("Mail").scroll("up", at=(1, 2), window=3)', EveryApp(), True),
    ('computer.app("Mail").scroll("up", at=(1, 2), window=3)', OneApp("Mail"), True),
    ('computer.app("Mail").scroll("up", at=(1, 2), window=3)', OneApp("Notes"), False),
    ('computer.scroll("up", at=(1, 2))', EveryApp(), False),
    ('computer.press_key("home")', EveryApp(), False),
    ("import os", EveryApp(), False),
))
def test_a_script_reaches_only_its_app(code, scope, kept):
    assert _only_to_the_app(code, scope) is kept
