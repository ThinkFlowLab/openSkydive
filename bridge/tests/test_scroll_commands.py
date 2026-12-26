"""Scrolling by command: the page moves and the control that has the keyboard keeps its value (issue 787)."""

import contextlib
import io
import struct
from collections.abc import Callable
from types import SimpleNamespace

import pytest

from openskydive_bridge import driver_patches, session as session_mod
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.instant import ABORT_PREFIX, BINDING_PREFIX, MARKER_PRESSED, MARKER_SENT, InstantStep, Target, build_step, match
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.scope import EveryApp, OneApp

from .test_instant import FakeDesktop, RecordingPlanner, _chrome_session, _wait_for

CHROME = Target("Google Chrome", window=7, title="Docs - Google Chrome", visible_count=1)
UNSENT = "the fixed Window identity no longer exists: the window was closed or rebuilt.\nEffect: none"
PERHAPS = "lost the window\nEffect: possible"
DOCUMENT, BUTTON, CHECK_BOX, LINK, RADIO = 50030, 50000, 50002, 50005, 50013
SLIDER, PANE, EDIT, SPINNER, LIST_ITEM, COMBO_BOX = 50015, 50033, 50004, 50016, 50007, 50003  # what Windows calls the control that has the keyboard


@pytest.fixture(autouse=True)
def _a_driver_with_real_keys(monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_real_keys", lambda: True)
    monkeypatch.setattr("time.sleep", lambda seconds: None)


class Browser:
    """The driver with one browser window of 1000 by 600. ``errors``: what its next scrolls fail with, "" for none."""

    def __init__(self, *errors: str) -> None:
        self._errors = list(errors)
        self.windows = [SimpleNamespace(app_id=5, window_ref=9, title=CHROME.title, app_is_foreground=True)]
        self.scrolled: list[tuple] = []
        self.pressed: list[str] = []
        self.pictures: list[int] = []
        self.lists = 0

    def list_windows(self, *, app_name: str) -> SimpleNamespace:
        self.lists += 1
        return SimpleNamespace(windows=tuple(self.windows), stop_reasons=())

    def app(self, _: int | str) -> "Browser":
        return self

    def read(self, *, view: str, window: int | None = None) -> SimpleNamespace:
        if view == "image":
            self.pictures.append(window)
        lines = "\n".join(f'Window {row.window_ref}: "{row.title}" (main); window={row.window_ref}' for row in self.windows)
        return SimpleNamespace(text=lines, source_screenshot=b"\x89PNG\r\n\x1a\n" + bytes(8) + struct.pack(">II", 1000, 600))

    def scroll(self, direction: str, *, at: tuple[float, float], pages: float, window: int) -> None:
        self.scrolled.append((direction, at, pages, window))
        if self._errors and (error := self._errors.pop(0)):
            raise RuntimeError(error)

    def press_key(self, keys: str, **_: object) -> None:
        self.pressed.append(keys)


def step_for(words: str, platform: str, cached: tuple[int, int] | None) -> InstantStep:
    step = build_step(match(words), target=CHROME, scope=EveryApp(), platform=platform, cached_binding=cached)
    assert step is not None
    return step


def ran(step: InstantStep, browser: Browser) -> tuple[list[str], str]:
    """(what the script printed, the error it ended with)"""
    said, error = io.StringIO(), ""
    with contextlib.redirect_stdout(said):
        try:
            exec(step.code, {"computer": browser})  # noqa: S102 - our own generated code
        except RuntimeError as raised:
            error = str(raised)
    return said.getvalue().splitlines(), error


@pytest.mark.parametrize("cached", (None, (3, 4)))
@pytest.mark.parametrize("platform, words, direction, pages", (
    ("darwin", "scroll down", "down", 0.65), ("win32", "scroll down", "down", 0.9),
    ("darwin", "向上滚动", "up", 0.65), ("win32", "向上滚动", "up", 0.9),
    ("darwin", "scroll down a little", "down", 0.25), ("win32", "scroll down a little", "down", 0.3),
    ("darwin", "往上一点", "up", 0.25), ("win32", "往上一点", "up", 0.3),
    ("darwin", "scroll to the top", "up", 100), ("darwin", "滚动到底部", "down", 100),
))
def test_the_wheel_turns_at_the_right_edge_of_that_window_and_no_key_is_pressed(platform, words, direction, pages, cached):
    step, browser = step_for(words, platform, cached), Browser()
    said, error = ran(step, browser)
    window = 4 if cached else 9
    assert browser.scrolled == [(direction, (985.0, 360.0), pages, window)]
    assert (browser.pressed, browser.pictures, error) == ([], [window], "")
    assert MARKER_PRESSED in said and MARKER_SENT in said and f"{BINDING_PREFIX}app_id={3 if cached else 5} window_ref={window}" in said
    assert step.real_keys is None and not step.risky and not takes_over_input(step.code) and not keys_to_front(step.code)


@pytest.mark.parametrize("cached", (None, (3, 4)))
def test_a_window_the_driver_lost_is_looked_up_once_more_when_nothing_was_sent(cached):
    browser = Browser(UNSENT)
    said, error = ran(step_for("scroll down", "darwin", cached), browser)
    assert [window for *_, window in browser.scrolled] == [4 if cached else 9, 9] and error == ""
    assert browser.lists == (1 if cached else 2) and said.count(MARKER_SENT) == 1


@pytest.mark.parametrize("cached", (None, (3, 4)))
@pytest.mark.parametrize("errors, turns", (((UNSENT, UNSENT, ""), 2), ((PERHAPS, ""), 1), (("no words about it", ""), 1)))
def test_a_turn_that_may_have_been_sent_is_never_sent_again(errors, turns, cached):
    browser = Browser(*errors)
    said, error = ran(step_for("scroll down", "darwin", cached), browser)
    assert len(browser.scrolled) == turns and error == errors[turns - 1] and MARKER_PRESSED not in said


def test_the_second_look_does_not_guess_between_two_windows():
    browser = Browser(UNSENT)
    browser.windows *= 2
    said, _ = ran(step_for("scroll down", "darwin", (3, 4)), browser)
    assert len(browser.scrolled) == 1 and ABORT_PREFIX + "ambiguous" in said


@pytest.mark.parametrize("titles, window", ((("Docs",), 1), (("Mail", CHROME.title), 2), ((CHROME.title, CHROME.title), None), ((), None)))
def test_private_mode_turns_the_wheel_in_the_shared_app_only(titles, window):
    step = build_step(match("scroll down"), target=CHROME, scope=OneApp("Google Chrome"), platform="darwin")
    browser = Browser()
    browser.windows = [SimpleNamespace(window_ref=ref, title=title) for ref, title in enumerate(titles, 1)]
    said, _ = ran(step, browser)
    assert [turn[-1] for turn in browser.scrolled] == ([] if window is None else [window])
    assert (ABORT_PREFIX + "ambiguous" in said) is (window is None) and browser.lists == 0


async def told(monkeypatch, platform: str, words: str, mode: str, desktop: FakeDesktop, focus: Callable[[], int | None]) -> tuple[Event, RecordingPlanner]:
    monkeypatch.setattr(session_mod, "PLATFORM", platform)
    events: list[Event] = []
    planner = RecordingPlanner()
    session = _chrome_session(planner, desktop, events, instant_focus=focus)
    await session.handle(Command("start", {"task": "t", "text": words, "mode": mode}))
    end = await _wait_for(events, "done", "failed")
    await session.close()
    return end, planner


def never() -> int:
    raise AssertionError("what has the keyboard does not matter here")


@pytest.mark.parametrize("words, mode, said", (
    ("scroll down", "act", "Scroll sent."),
    ("向下滚动", "act", "已发送滚动指令。"),
    ("scroll down a little", "guide", "Turn the mouse wheel or use the trackpad to scroll down a little."),
    ("向下滚动", "guide", "用鼠标滚轮或触控板可向下滚动。"),
    ("scroll up", "dry", "Dry run: Scroll up (nothing clicked or pressed)."),
))
@pytest.mark.parametrize("platform", ("darwin", "win32"))
async def test_what_the_person_reads_of_a_turn_of_the_wheel(monkeypatch, platform, words, mode, said):
    desktop = FakeDesktop()
    done, planner = await told(monkeypatch, platform, words, mode, desktop, never)
    assert (done.type, done.fields["summary"]) == ("done", said)
    assert (desktop.real_keys, planner.queries) == ([None] if mode == "act" else [], [])


async def test_a_turn_that_failed_says_so_in_plain_words(monkeypatch):
    failed, planner = await told(monkeypatch, "darwin", "scroll down", "act", FakeDesktop(is_error=True, error_text=PERHAPS), never)
    assert failed.fields["reason"] == "openSkydive could not finish this command: Scroll down." and planner.queries == []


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
    desktop = FakeDesktop()
    done, planner = await told(monkeypatch, "win32", words, "act", desktop, focus)
    assert done.type == "done"
    assert (desktop.real_keys, len(planner.queries)) == (([key], 0) if pressed else ([], 1))


async def test_without_a_reader_the_model_gets_it(monkeypatch):
    desktop = FakeDesktop()
    _, planner = await told(monkeypatch, "win32", "scroll to the top", "act", desktop, None)
    assert desktop.calls == [] and len(planner.queries) == 1


async def test_other_shortcuts_do_not_ask_what_has_the_keyboard(monkeypatch):
    desktop = FakeDesktop()
    await told(monkeypatch, "win32", "next tab", "act", desktop, never)
    assert desktop.real_keys == ["ctrl+tab"]


async def test_the_look_at_the_keyboard_comes_after_the_bar_let_go_of_it(monkeypatch):
    """Typed in the bar, the command starts while the bar's own field has the keyboard."""
    monkeypatch.setattr(session_mod, "PLATFORM", "win32")
    order: list[str] = []
    looks = iter((True, True))

    def bar_in_front() -> bool:
        in_front = next(looks, False)
        order.append("bar" if in_front else "free")
        return in_front

    def focus() -> int:
        order.append("focus")
        return DOCUMENT

    events: list[Event] = []
    desktop = FakeDesktop()
    session = _chrome_session(RecordingPlanner(), desktop, events, instant_focus=focus, bar_in_front=bar_in_front)
    await session.handle(Command("start", {"task": "t", "text": "scroll to the top", "mode": "act"}))
    await _wait_for(events, "done")
    await session.close()
    assert order[:4] == ["bar", "bar", "free", "focus"] and desktop.real_keys == ["home"]
