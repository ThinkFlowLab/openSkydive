import asyncio
import base64
import contextlib
import io
from collections.abc import Callable
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PIL import Image

from openskydive_bridge import driver_patches, session as session_mod
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.instant import Target, _only_to_the_app, build_step, match, plan
from openskydive_bridge.page_focus import PageFocus
from openskydive_bridge.page_wheel import page_moved, picture_in
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.scope import EveryApp, OneApp

from .test_instant import FakeDesktop, RecordingPlanner, _chrome_session, _wait_for

CHROME = Target("Google Chrome", window=7, title="Docs - Google Chrome", visible_count=1)
GONE = "the fixed Window identity no longer exists: the window was closed or rebuilt.\nEffect: none"
PERHAPS = "lost the window\nEffect: possible"
DOCUMENT, BUTTON, CHECK_BOX, LINK, RADIO = 50030, 50000, 50002, 50005, 50013  # what Windows calls the control that has the keyboard
SLIDER, PANE, EDIT, SPINNER, LIST_ITEM, COMBO_BOX = 50015, 50033, 50004, 50016, 50007, 50003


@pytest.fixture(autouse=True)
def _a_driver_with_real_keys(monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_real_keys", lambda: True)
    monkeypatch.setattr("time.sleep", lambda seconds: None)


EDGE, MIDDLE = (985.0, 360.0), (500.0, 360.0)
FOCUSED = "Tree: full\nReported AX focus in window 9 at capture: element 302.\n\t302 {} Value: 50\nNative notes:\n\t302 {}: Secondary Actions: {}"
IN_THE_PAGE, IN_A_NUMBER = FOCUSED.format("HTML content", "x", '"AXShowMenu"'), FOCUSED.format("stepper", "stepper", '"AXIncrement", "AXDecrement"')


class Browser:
    def __init__(self, *errors: str, moves_at: tuple = (EDGE, MIDDLE), tree: str | None = IN_THE_PAGE) -> None:
        self._errors = iter(errors)
        self.windows = [SimpleNamespace(app_id=5, window_ref=9, title=CHROME.title, app_is_foreground=True)]
        self.scrolled: list[tuple] = []
        self.pressed: list[str] = []
        self.apps: list[int | str] = []
        self.lists, self.pictures, self.at = 0, 0, 0.0
        self._moves_at, self._tree = moves_at, tree
        self._taken: set[int] = set()
        self.delivered: set[int] = set()

    def list_windows(self, *, app_name: str) -> SimpleNamespace:
        self.lists += 1
        return SimpleNamespace(windows=tuple(self.windows), stop_reasons=())

    def app(self, app: int | str) -> "Browser":
        self.apps.append(app)
        return self

    def read(self, *, view: str, window: int | None = None, full: bool = False) -> SimpleNamespace:
        if full and window is not None:
            assert window == 9
            return SimpleNamespace(text=self._tree)
        if view == "image":
            self.pictures += 1
            self._taken.add(window)
        return SimpleNamespace(text="\n".join(f'Window {row.window_ref}: "{row.title}" (main); window={row.window_ref}' for row in self.windows))

    def scroll(self, direction: str, *, at: tuple[float, float], pages: float, window: int) -> SimpleNamespace:
        if window not in self.delivered:
            raise RuntimeError("this UI has no current image mapping\nEffect: none")
        self.scrolled.append((direction, at, pages, window))
        if error := next(self._errors, ""):
            raise RuntimeError(error)
        self.at += pages if at in self._moves_at else 0
        if self._tree is not None:
            return SimpleNamespace(observation=SimpleNamespace(text=self._tree, screenshot=None))
        self._taken.add(window)
        return SimpleNamespace(observation=SimpleNamespace(text="Tree: not requested", screenshot=b"PNG"))

    def press_key(self, keys: str, **_: object) -> None:
        self.pressed.append(keys)

    def picture(self) -> bytes:
        shown, out = Image.new("RGB", (1064, 638), "white"), io.BytesIO()
        top = 200 + round(min(self.at, 1) * 370)
        shown.paste("black", (100, top, 400, top + 12))
        shown.save(out, "PNG")
        return out.getvalue()

    def give_out(self) -> list[dict]:
        given, self._taken = self._taken, set()
        self.delivered |= given
        return [{"type": "image", "mimeType": "image/png", "data": base64.b64encode(self.picture()).decode()}] * bool(given)


class Desktop(FakeDesktop):
    def __init__(self, browser: Browser) -> None:
        super().__init__()
        self.browser = browser

    async def call(self, title: str, code: str, *, real_keys: str | None = None, front_keys: bool = False) -> dict:
        await super().call(title, code, real_keys=real_keys, front_keys=front_keys)
        said, error = io.StringIO(), ""
        with contextlib.redirect_stdout(said):
            try:
                exec(code, {"computer": self.browser})  # noqa: S102 - our own generated code
            except RuntimeError as raised:
                error = str(raised)
        return {"content": [{"type": "text", "text": said.getvalue() + error}, *self.browser.give_out()], "isError": bool(error)}


class Conversation:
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


@pytest.mark.parametrize("platform, words, direction, pages", (
    ("darwin", "scroll down", "down", 0.65), ("win32", "scroll down", "down", 0.9),
    ("darwin", "向上滚动", "up", 0.65), ("win32", "向上滚动", "up", 0.9),
    ("darwin", "scroll down a little", "down", 0.25), ("win32", "scroll down a little", "down", 0.3),
    ("darwin", "往上一点", "up", 0.25), ("win32", "往上一点", "up", 0.3),
    ("darwin", "scroll to the top", "up", 10_000), ("darwin", "滚动到底部", "down", 10_000),
))
async def test_the_wheel_turns_at_the_right_edge_of_that_window_and_no_key_is_pressed(monkeypatch, platform, words, direction, pages):
    browser = Browser(tree=IN_THE_PAGE if platform == "darwin" else None)
    said = Conversation(monkeypatch, platform, Desktop(browser))
    done = await said.say(words)
    assert browser.scrolled == [(direction, EDGE, pages, 9)] and set(browser.apps) == {5}
    assert (done.type, browser.pressed, browser.pictures, said.planner.queries) == ("done", [], 2 if platform == "darwin" else 1, [])
    assert said.desktop.real_keys == [None, None] and "confirm" not in [event.type for event in said.events]
    assert [title.code for title, _ in said.desktop.calls] == ["step.look", done.fields["summary"].code.replace("done.", "step.")]
    for _, code in said.desktop.calls:
        assert not takes_over_input(code) and not keys_to_front(code)
    await said.session.close()


@pytest.mark.parametrize("app, platform, words, pages", (
    ("Firefox", "win32", "scroll down", 1.35), ("Mozilla Firefox", "win32", "往上一点", 0.45), ("firefox", "win32", "keep scrolling", 0.45),
    ("Firefox", "darwin", "scroll down", 0.65), ("Opera", "win32", "scroll down", 0.9),
    ("Firefox", "win32", "scroll right", 1),
))
def test_firefox_on_windows_gets_more_turns(app, platform, words, pages):
    step = plan(words, target=replace(CHROME, app=app), scope=EveryApp(), platform=platform)
    assert step.turn.wheel.pages == pytest.approx(pages)


@pytest.mark.parametrize("app", ("Firefox", "Firefox Developer Edition", "Zen", "Tor Browser"))
@pytest.mark.parametrize("words", ("scroll to the top", "滚动到底部"))
def test_one_turn_of_the_wheel_does_not_reach_the_end_of_a_page_in_firefox_on_a_mac(app, words):
    """It moves by a page at most for one turn, however long the turn is."""
    assert plan(words, target=replace(CHROME, app=app), scope=EveryApp(), platform="darwin") is None
    assert plan(words, target=replace(CHROME, app=app), scope=EveryApp(), platform="win32").real_keys in ("home", "end")
    assert plan("scroll down", target=replace(CHROME, app=app), scope=EveryApp(), platform="darwin") is not None


@pytest.mark.parametrize("words, keys", (("scroll to the bottom", "end"), ("tab 2", "ctrl+2")))
def test_the_keys_in_firefox_are_the_same(words, keys):
    assert plan(words, target=replace(CHROME, app="Firefox"), scope=EveryApp(), platform="win32").real_keys == keys


async def test_each_turn_has_a_picture_of_its_own(monkeypatch):
    browser = Browser()
    said = Conversation(monkeypatch, "darwin", Desktop(browser))
    for number, words in enumerate(("scroll down", "tab 2", "scroll up a little"), 1):
        browser.delivered.clear()
        browser.windows[0].window_ref = number
        await said.say(words)
    assert [window for *_, window in browser.scrolled] == [1, 3] and (browser.pictures, browser.pressed) == (4, ["cmd+2"])
    await said.session.close()


@pytest.mark.parametrize("errors, turns, ended, asked", (
    ((GONE, ""), 2, "done", 0), ((GONE, GONE, ""), 2, "done", 1), ((PERHAPS, ""), 1, "failed", 0), ((GONE, PERHAPS, ""), 2, "failed", 0),
    (("no words about it", ""), 1, "failed", 0),
), ids=("once", "twice", "perhaps", "then perhaps", "unknown"))
async def test_only_a_turn_that_was_surely_not_sent_is_made_again_and_only_once(monkeypatch, errors, turns, ended, asked):
    browser = Browser(*errors)
    said = Conversation(monkeypatch, "darwin", Desktop(browser))
    end = await said.say("scroll down")
    assert (len(browser.scrolled), browser.lists, end.type, len(said.planner.queries)) == (turns, turns, ended, asked)
    if ended == "failed":
        assert end.fields["reason"] == "openSkydive could not finish this command: Scroll down."
    await said.session.close()


@pytest.mark.parametrize("change, said_so, asked", (
    (lambda browser: browser.windows.append(browser.windows[0]), "done.ambiguous", 0),
    (lambda browser: browser.windows.clear(), None, 1),
    (lambda browser: setattr(browser, "give_out", lambda: []), None, 1),
), ids=("two windows", "no window", "no picture"))
async def test_without_one_window_and_its_picture_no_wheel_turns(monkeypatch, change, said_so, asked):
    browser = Browser()
    change(browser)
    said = Conversation(monkeypatch, "darwin", Desktop(browser))
    done = await said.say("scroll down")
    assert (browser.scrolled, len(said.planner.queries)) == ([], asked)
    assert said_so is None or done.fields["summary"].code == said_so
    await said.session.close()


@pytest.mark.parametrize("headers, window", [
    ('Window 3, App: "Google Chrome"\nTree: full\nAX: collected; Image: not requested.\n0 standard window Docs, Document: https://example.com/', 3),
    ('Tree: full\nWindow 2: (main, current); window=2\nAX: collected; Image: collected.\nReported AX focus in window 2 at capture: element 8.\n0 standard window Docs', 2),
    ('Window 3, App: "Google Chrome"\nTree: full\n0 standard window Mail, Actions: AXRaise', None),
    ('Window 1: "Docs" (not expanded); window=1\nWindow 0: (main); window=0', None),
    ('Window 1: "Docs"; window=1\nWindow 1: "Other"; window=1', None),
    ('Window 1: "Docs"; window=1\nReported input window: 0', None),
    ('Window 1: "Docs"; window=1\nWindow 0: "reports input"; window=0', 1),
    ('Window 1: "文档"; window=1', 1), ('Window 2: "文档 - Google Chrome"; window=2', 2),
    ('Window 1: "Docs", App: "Chrome"; computer.app("Chrome").read(window=1).', 1),
    ('Window 1: "Mail"; window=1\nWindow 2: "Docs - Google Chrome"; window=2', 2),
    ('Window 1: "Docs - Google Chrome"; window=1\nWindow 2: "Docs - Google Chrome"; window=2', None),
    ('Window 1: "Docs" (not expanded); window=1\nWindow 0: (current, reports input); window=0', None),
    ('Window 1: "Docs - Google Chrome" (not expanded); window=1\nWindow 0: (current, reports input); window=0', None),
    ('Window 1: "Docs - Google Chrome"; window=1\nWindow 0, App: "Chrome"; window=0', None),
    ('Window 1: "Mail" (current); window=1', None), ('0 text Docs - Google Chrome window=3', None), ("", None),
])
@pytest.mark.parametrize("words, code", (("scroll down", "done.scrollDown"), ("scroll left", "done.scrollLeft")))
async def test_private_mode_turns_the_wheel_in_the_shared_app_only(monkeypatch, headers, window, words, code):
    class Shared(Browser):
        def read(self, *, view, window=None):
            return SimpleNamespace(text=headers) if view == "tree" else super().read(view=view, window=window)
    browser = Shared()
    target = replace(CHROME, title="文档 - Google Chrome") if "文档" in headers else CHROME
    for other in ("close this tab", "zoom in", "next tab"):
        step = build_step(match(other), target=target, scope=OneApp(CHROME.app), platform="darwin")
        await Desktop(browser).call(other, step.code)
    assert browser.pressed == (["cmd+w", "cmd+=", "ctrl+tab"] if window is not None else [])
    said = Conversation(monkeypatch, "darwin", Desktop(browser), scope=OneApp("Google Chrome"), instant_target=lambda: target)
    for _ in range(2):
        done = await said.say(words)
    assert [turn[-1] for turn in browser.scrolled] == ([] if window is None else [window] * 2)
    assert done.fields["summary"].code == ("done.ambiguous" if window is None else code)
    assert set(browser.apps) == {"Google Chrome"} and browser.lists == 0
    await said.session.close()


@pytest.mark.parametrize("words", ("scroll down", "scroll left"))
async def test_a_stop_between_the_look_and_the_turn_leaves_the_page_alone(monkeypatch, words):
    class Stopping(Desktop):
        async def call(self, title: str, code: str, *, real_keys: str | None = None) -> dict:
            result = await super().call(title, code, real_keys=real_keys)
            await said.session.handle(Command("stop", {"task": "t"}))
            return result

    browser = Browser()
    said = Conversation(monkeypatch, "darwin", Stopping(browser))
    await said.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    await _wait_for(said.events, "stopped")
    assert browser.scrolled == [] and browser.pictures == 1
    await said.session.close()


def never() -> int:
    raise AssertionError("what has the keyboard does not matter here")


async def test_where_the_edge_does_not_scroll_the_wheel_turns_in_the_middle(monkeypatch):
    browser = Browser(moves_at=(MIDDLE,))
    said = Conversation(monkeypatch, "darwin", Desktop(browser))
    done = await said.say("scroll down")
    assert [at for _, at, *_ in browser.scrolled] == [EDGE, MIDDLE] and browser.at == 0.65
    assert browser.apps == [5, 5, 5]
    assert (done.fields["summary"], browser.lists, said.planner.queries) == ("Scrolled down.", 1, [])
    await said.session.close()


NUMBER_ON_WINDOWS, PAGE_ON_WINDOWS = PageFocus(lambda: SPINNER), PageFocus(lambda: DOCUMENT)


@pytest.mark.parametrize("platform, tree, focus, turns", (
    ("darwin", 'Window 9: "at capture: element 2."\n' + IN_A_NUMBER, None, 1),
    ("darwin", IN_THE_PAGE.replace("window 9", "window 8"), None, 1),
    ("darwin", IN_THE_PAGE.split(".")[0] + ".", None, 1),
    ("darwin", IN_THE_PAGE.replace("Tree: full", "Tree: diff"), None, 1),
    ("darwin", IN_THE_PAGE + "\nReported AX focus in window 9 at capture: element 42.", None, 1),
    ("darwin", IN_THE_PAGE.replace("302 HTML", "Region: 302 HTML"), None, 2),
    ("darwin", IN_THE_PAGE, None, 2), ("darwin", IN_A_NUMBER, None, 1), ("darwin", "no word about it", None, 1),
    ("win32", None, PAGE_ON_WINDOWS, 2), ("win32", None, NUMBER_ON_WINDOWS, 1),
))
async def test_a_page_that_stands_still_says_so_and_no_number_field_gets_the_wheel(monkeypatch, platform, tree, focus, turns):
    browser = Browser(moves_at=(), tree=tree)
    said = Conversation(monkeypatch, platform, Desktop(browser), instant_focus=focus)
    done = await said.say("scroll down")
    assert [at for _, at, *_ in browser.scrolled] == [EDGE, MIDDLE][:turns]
    assert (done.fields["summary"], said.planner.queries) == ("Scroll sent. Movement unconfirmed.", [])
    await said.session.close()


async def test_a_refused_second_turn_does_not_go_to_the_agent(monkeypatch):
    browser = Browser("", GONE, moves_at=(MIDDLE,))
    said = Conversation(monkeypatch, "darwin", Desktop(browser))
    done = await said.say("scroll down")
    assert len(browser.scrolled) == 2 and (done.fields["summary"].code, said.planner.queries) == ("done.notMoved", [])
    await said.session.close()


async def test_a_turn_without_a_picture_after_it_is_told_as_unsure(monkeypatch):
    class Blind(Browser):
        def give_out(self) -> list[dict]:
            given = super().give_out()
            return [] if self.scrolled else given

    said = Conversation(monkeypatch, "darwin", Desktop(Blind()))
    failed = await said.say("scroll down")
    assert (failed.type, failed.fields["reason"].code, said.planner.queries) == ("failed", "failed.instantUnsure", [])
    await said.session.close()


async def test_a_turn_whose_answer_is_an_error_is_told_as_a_turn_and_its_missing_picture_is_not_looked_for(monkeypatch):
    class Unpublished(Desktop):
        async def call(self, title: str, code: str, *, real_keys: str | None = None, front_keys: bool = False) -> dict:
            answer = await super().call(title, code, real_keys=real_keys, front_keys=front_keys)
            if not self.browser.scrolled:
                return answer
            return {"content": [*answer["content"][:1], {"type": "text", "text": "the picture could not be given"}], "isError": True}

    browser = Browser()
    said = Conversation(monkeypatch, "darwin", Unpublished(browser))
    done = await said.say("scroll down")
    assert (done.type, done.fields["summary"].code, len(browser.scrolled), said.planner.queries) == ("done", "done.notMoved", 1, [])
    await said.session.close()


@pytest.mark.parametrize("words", ("scroll down", "scroll left"))
async def test_a_pause_between_the_look_and_the_turn_waits_with_the_turn(monkeypatch, words):
    class Pausing(Desktop):
        async def call(self, title: str, code: str, *, real_keys: str | None = None) -> dict:
            result = await super().call(title, code, real_keys=real_keys)
            if len(self.calls) == 1:
                await said.session.handle(Command("pause", {"task": "t"}))
            return result

    browser = Browser()
    said = Conversation(monkeypatch, "darwin", Pausing(browser))
    await said.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    await _wait_for(said.events, "paused")
    await asyncio.sleep(0.05)
    assert browser.scrolled == []
    await said.session.handle(Command("resume", {"task": "t"}))
    done = await _wait_for(said.events, "done", "failed")
    assert (done.type, len(browser.scrolled), said.planner.queries) == ("done", 1, [])
    await said.session.close()


@pytest.mark.parametrize("words, mode, told", (
    ("scroll down", "act", "Scrolled down."),
    ("向下滚动", "act", "已向下滚动。"),
    ("scroll down a little", "guide", "Turn the mouse wheel or use the trackpad to scroll down a little."),
    ("向下滚动", "guide", "用鼠标滚轮或触控板可向下滚动。"),
    ("scroll up", "dry", "Dry run: Scroll up (nothing clicked or pressed)."),
    ("scroll left", "dry", "Dry run: Scroll left (nothing clicked or pressed)."),
))
@pytest.mark.parametrize("platform", ("darwin", "win32"))
async def test_what_the_person_reads_of_a_turn_of_the_wheel(monkeypatch, platform, words, mode, told):
    browser = Browser(tree=IN_THE_PAGE if platform == "darwin" else None)
    said = Conversation(monkeypatch, platform, Desktop(browser))
    done = await said.say(words, mode)
    assert (done.type, done.fields["summary"], said.planner.queries) == ("done", told, [])
    assert len(browser.scrolled) == (mode == "act")
    await said.session.close()


@pytest.mark.parametrize("mode, shown", (("dry", "step"), ("guide", "guide")))
async def test_outside_act_the_driver_is_not_asked_and_the_turn_is_only_shown(monkeypatch, mode, shown):
    browser = Browser()
    browser.windows.clear()
    said = Conversation(monkeypatch, "darwin", Desktop(browser))
    await said.say("scroll down", mode)
    steps = [event for event in said.events if event.type in ("step", "guide")]
    assert said.desktop.calls == [] and said.planner.queries == []
    assert [(step.type, step.fields["title"].code) for step in steps] == [(shown, "step.scrollDown")]
    assert steps[0].fields.get("dry", mode == "guide") is True
    await said.session.close()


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


@pytest.mark.usefixtures("no_front_keys")
async def test_the_look_at_the_keyboard_comes_after_the_bar_let_go_of_it(monkeypatch):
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


def window_with(*boxes: tuple[int, int, int, int], size: tuple[int, int] = (1064, 638)) -> str:
    shown, out = Image.new("RGB", size, "white"), io.BytesIO()
    for box in boxes:
        shown.paste("black", box)
    shown.save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


LINE = (100, 300, 400, 312)


@pytest.mark.parametrize("before, after, moved", (
    ((LINE,), (LINE,), False),
    ((LINE,), ((100, 200, 400, 212),), True),
    ((LINE, (700, 150, 900, 215)), (LINE,), False),  # Chrome's small window with the zoom is gone
    ((LINE,), (LINE, (50, 300, 52, 320)), False),  # a caret
    ((LINE,), (LINE, (0, 0, 900, 140)), False),  # the browser's bars
    ((LINE,), (LINE, (1001, 0, 1064, 638)), False),  # the driver's rulers
    ((LINE,), (LINE, (0, 602, 900, 638)), False),
    ((), ((0, 200, 1, 500),), True),
    ((), ((100, 300, 400, 390),), False),
    ((), ((100, 300, 400, 391),), True),
), ids=("nothing", "a line of the page", "a small window", "a caret", "the bars", "the ruler", "the ruler below", "the left edge", "too short", "enough"))
def test_only_a_change_over_enough_of_the_page_counts_as_moving(before, after, moved):
    assert page_moved(window_with(*before), window_with(*after), False) is moved


def test_a_window_of_another_size_cannot_be_compared():
    assert page_moved(window_with(LINE), window_with(LINE, size=(900, 638)), False) is None


def test_the_picture_of_the_window_is_not_the_one_of_a_small_window_over_it():
    window, small = window_with(LINE), window_with(size=(332, 102))
    for pictures in ((window, small), (small, window)):
        assert picture_in([{"type": "text", "text": "Image 1"}, *({"type": "image", "data": data} for data in pictures)]) == window


@pytest.mark.parametrize("content", ([], [{"type": "text", "text": "x"}], [{"type": "image", "data": "bm8gcGljdHVyZQ=="}]))
def test_an_answer_without_a_picture_has_none(content):
    assert picture_in(content) is None


def test_a_scroll_reads_its_window_even_when_a_binding_is_cached() -> None:
    step = build_step(match("scroll down"), target=CHROME, scope=EveryApp(), platform="darwin",
                      cached_binding=(5, 9), skip_postwrite_observe=True)
    assert step is not None and not step.used_window_cache and not step.skip_postwrite_observe


async def test_target_change_after_a_wheel_turn_reports_that_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    targets = iter([CHROME] * 3)
    browser = Browser(moves_at=())
    said = Conversation(monkeypatch, "darwin", Desktop(browser), instant_target=lambda: next(targets, replace(CHROME, window=8)))
    result = await said.say("scroll down")
    assert len(browser.scrolled) == 1 and not said.planner.queries
    assert result.fields["summary"].code == "done.notMoved"
    await said.session.close()


@pytest.mark.parametrize("rows", [(False, True), (True, False, False)])
@pytest.mark.parametrize("change", ["badge", "title", "window", "count", "reference", "again"])
async def test_mac_capture_rechecks_the_same_page_before_turning(monkeypatch, rows, change):
    browser = Browser()
    original = browser.windows[0]
    extra = SimpleNamespace(app_id=5, window_ref=42, title="Sharing", app_is_foreground=True)

    def target():
        if not browser.pictures:
            return CHROME
        if change == "again" and browser.pictures > 1:
            return CHROME
        main = replace(CHROME, mac_rows=rows)
        original.window_ref = 17 if change == "reference" else 9
        browser.windows = [original if page else extra for page in rows]
        return {
            "title": replace(main, title="Other"),
            "window": replace(main, window=8),
            "count": replace(main, visible_count=2),
        }.get(change, main)

    said = Conversation(monkeypatch, "darwin", Desktop(browser), instant_target=target)
    try:
        await said.say("scroll down")
        assert [ref for *_, ref in browser.scrolled] == ([9] if change == "badge" else [])
        assert browser.lists == (2 if change in {"badge", "reference", "again"} else 1)
        assert not said.planner.queries
    finally:
        await said.session.close()


async def test_mac_window_list_changes_before_capture_stop_the_read(monkeypatch: pytest.MonkeyPatch) -> None:
    browser = Browser()
    changes = iter([CHROME, replace(CHROME, mac_rows=(False, True))])
    said = Conversation(monkeypatch, "darwin", Desktop(browser), instant_target=lambda: next(changes))
    try:
        done = await said.say("scroll down")
        assert done.fields["summary"].code == "done.windowsChanged"
        assert not browser.lists and not browser.scrolled and not said.planner.queries
    finally:
        await said.session.close()

@pytest.mark.parametrize("platform", ("darwin", "win32"))
async def test_a_number_focused_during_approval_stops_the_second_turn(monkeypatch, platform):
    browser = Browser(moves_at=())
    focus = PageFocus(lambda: SPINNER if browser._tree == IN_A_NUMBER else DOCUMENT) if platform == "win32" else None
    said = Conversation(monkeypatch, platform, Desktop(browser), instant_focus=focus, confirm_all=True)
    await said.session.handle(Command("start", {"task": "t", "text": "scroll down", "mode": "act"}))
    for tree in (IN_THE_PAGE, IN_A_NUMBER):
        question = await _wait_for(said.events, "confirm")
        said.events.clear()
        browser._tree = tree
        await said.session.handle(Command("answer", {"id": question.fields["id"], "allow": True}))
    done = await _wait_for(said.events, "done")
    assert len(browser.scrolled) == 1 and done.fields["summary"].code == "done.notMoved"
    await said.session.close()


@pytest.mark.parametrize("words, direction", [("scroll left", "left"), ("向左滚动", "left"), ("scroll right", "right"), ("往右滚", "right")])
@pytest.mark.parametrize("platform, pages", [("darwin", 0.25), ("win32", 1)])
@pytest.mark.parametrize("moves", [True, False])
async def test_horizontal_wheel_turns_once_even_at_boundary(monkeypatch, words, direction, platform, pages, moves):
    browser = Browser(tree=IN_THE_PAGE if platform == "darwin" else None, moves_at=(EDGE,) if moves else (MIDDLE,))
    said = Conversation(monkeypatch, platform, Desktop(browser))
    done = await said.say(words)
    assert browser.scrolled == [(direction, EDGE, pages, 9)]
    assert done.type == "done" and not browser.pressed and not said.planner.queries
    assert said.desktop.real_keys == [None, None]
    await said.session.close()


@pytest.mark.parametrize("words", ["go left", "scroll left then right", "scroll right to find an email", "向左滚动然后点击"])
async def test_sideways_requires_a_whole_scroll_request(monkeypatch, words):
    browser = Browser()
    said = Conversation(monkeypatch, "win32", Desktop(browser))
    await said.say(words)
    assert not browser.scrolled and not browser.pressed and len(said.planner.queries) == 1
    await said.session.close()


def test_a_windows_focus_border_is_not_a_scroll():
    border = ((0, 0, 1000, 1), (0, 599, 1000, 600), (0, 1, 1, 599), (999, 1, 1000, 599))
    assert page_moved(window_with(LINE), window_with(LINE, *border), False) is False
    assert page_moved(window_with(LINE), window_with((100, 200, 400, 212), *border), False) is True
