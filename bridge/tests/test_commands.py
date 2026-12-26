"""Every instant command, whatever its module: its words are its own, it can run on each system, and its texts exist."""

import contextlib
import io
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from openskydive_bridge import code_check, commands, driver_patches
from openskydive_bridge.commands.shortcut import Shortcut, ctrl_or_cmd, everywhere, sentence
from openskydive_bridge.driver import Driving
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.instant import (
    ABORT_PREFIX, MARKER_PRESSED, MARKER_SENT, MARKER_VERIFIED, VERIFIED_PLATFORMS, Intent, Target, build_step, match, plan,
)
from openskydive_bridge.plan_steps import unreadable_chord
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.session import Session
from tests.test_instant import FakeDesktop, RecordingPlanner, _auto_ack_keys, _wait_for

MESSAGES = json.loads(Path(commands.__file__).parents[1].joinpath("messages.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _driver_with_real_keys(monkeypatch):
    """These tests build Windows steps on every system, also beside a driver that has no patch 0063."""
    monkeypatch.setattr(driver_patches, "offers_real_keys", lambda: True)


@pytest.fixture(params=commands.ALL.values(), ids=lambda command: command.action)
def command(request) -> Shortcut:
    return request.param


def test_no_two_commands_have_the_same_name():
    assert len(commands.ALL) == sum(len(group.COMMANDS) for group in commands.GROUPS)


def test_it_has_keys_that_can_be_read_on_every_system(command):
    assert set(command.keys) >= VERIFIED_PLATFORMS
    assert not [keys for keys in command.keys.values() if unreadable_chord(keys)]


def test_its_texts_are_in_the_catalogue(command):
    assert command.step in MESSAGES["step"] and command.done in MESSAGES["done"]
    assert command.step_zh and command.done_zh


def test_only_the_whole_sentence_is_a_command():
    assert commands.asked("next tab") is commands.ALL["next_tab"]
    for words in ("", "tab", "next tab please", "the next table", "zoom in and out", "放大图片"):
        assert commands.asked(words) is None


def test_words_that_fit_two_commands_are_for_the_model(monkeypatch):
    twin = commands.ALL["zoom_in"]
    monkeypatch.setitem(commands.ALL, "twin", twin)
    assert commands.asked("zoom in") is None
    assert commands.asked("zoom out") is commands.ALL["zoom_out"]


def test_a_sentence_matches_as_a_whole_in_any_of_its_ways():
    either = sentence("a|b", "c")
    assert [bool(re.fullmatch(either, words)) for words in ("a", "b", "c", "ab", "a|b", "")] == [True] * 3 + [False] * 3


def test_keys_by_system():
    assert ctrl_or_cmd("r") == {"darwin": "cmd+r", "win32": "ctrl+r", "linux": "ctrl+r"}
    assert everywhere("end") == {"darwin": "end", "win32": "end", "linux": "end"}


def test_a_command_for_some_browsers_is_none_in_the_others():
    downloads = commands.ALL["downloads"]
    assert downloads.runs_in("Google Chrome") and not downloads.runs_in("Safari")
    assert commands.ALL["go_back"].runs_in("Safari")


@pytest.mark.parametrize("words, action", (
    ("go back", "go_back"), ("back", "go_back"), ("后退", "go_back"), ("返回上一页", "go_back"),
    ("go forward", "go_forward"), ("前进", "go_forward"),
    ("refresh the page", "reload"), ("reload", "reload"), ("刷新", "reload"), ("刷新页面", "reload"),
    ("go to the home page", "home_page"), ("主页", "home_page"),
    ("go to the address bar", "address_bar"), ("地址栏", "address_bar"),
    ("find on this page", "find_on_page"), ("页内查找", "find_on_page"),
    ("bookmark this page", "bookmark"), ("收藏这个网页", "bookmark"),
    ("show my downloads", "downloads"), ("打开下载内容", "downloads"),
    ("open the history", "history"), ("打开历史记录", "history"),
    ("open a new tab", "new_tab"), ("新建标签页", "new_tab"), ("打开一个新的标签页", "new_tab"),
    ("close this tab", "close_tab"), ("关闭当前标签页", "close_tab"), ("关掉这个标签页", "close_tab"),
    ("reopen the last closed tab", "reopen_tab"), ("恢复刚才关闭的标签页", "reopen_tab"),
    ("switch to the last tab", "last_tab"), ("最后一个标签页", "last_tab"),
    ("tab 3", "tab_3"), ("go to tab three", "tab_3"), ("the third tab", "tab_3"), ("切换到第三个标签页", "tab_3"), ("第3个标签页", "tab_3"),
    ("tab 9", None), ("tab 33", None),
    ("scroll down", "scroll_down"), ("scroll", "scroll_down"), ("向下滚动", "scroll_down"), ("往下翻一页", "scroll_down"),
    ("scroll up", "scroll_up"), ("向上滚动", "scroll_up"),
    ("scroll down a little", "scroll_down_little"), ("往下一点", "scroll_down_little"), ("向下滚动一点儿", "scroll_down_little"),
    ("scroll up a bit", "scroll_up_little"), ("向上一点", "scroll_up_little"),
    ("scroll to the top", "scroll_top"), ("back to top", "scroll_top"), ("回到顶部", "scroll_top"), ("滚动到顶部", "scroll_top"),
    ("scroll all the way down", "scroll_bottom"), ("滚动到底部", "scroll_bottom"),
    ("copy that", "copy"), ("复制", "copy"), ("paste it here", "paste"), ("粘贴", "paste"), ("cut", None), ("剪切", "cut"),
    ("select everything", "select_all"), ("全选", "select_all"), ("undo", "undo"), ("撤销", "undo"), ("redo that", "redo"), ("重做", "redo"),
    ("next page", None), ("下一页", None), ("back to the first tab", None), ("close all tabs", None),
    ("copy the file to my desktop", None), ("undo everything since yesterday", None), ("search the page for cats", None),
))
def test_what_each_sentence_asks_for(words, action):
    found = commands.asked(words)
    assert (found and found.action) == action


@pytest.mark.parametrize("words", (
    "don't scroll down", "do not close this tab", "never reload", "why go back?", "close this tab?", "should I reload",
    "不要关闭标签页", "别刷新", "请不要后退", "刷新吗", "怎么撤销", "scroll down and reload", "go back then copy",
    "close this tab, then the next tab", "后退然后刷新", "复制并且粘贴", "reload until it works",
))
def test_a_negation_a_question_or_a_second_wish_is_for_the_model(words):
    assert match(words) is None


CHROME = Target("Google Chrome", window=7, title="Docs - Google Chrome", visible_count=1, program="chrome")


@pytest.mark.parametrize("cached", (None, (3, 4)))
@pytest.mark.parametrize("platform", sorted(VERIFIED_PLATFORMS))
def test_it_becomes_a_step_that_sends_its_keys_to_that_window_only(command, platform, cached):
    step = build_step(Intent(command), target=CHROME, scope=EveryApp(), platform=platform, cached_binding=cached)
    assert step is not None
    sent = [line.strip() for line in step.code.splitlines() if ".press_key(" in line]
    assert len(sent) == command.times and len(set(sent)) == 1  # the first of them may be tried twice (_presses)
    assert json.dumps(command.keys[platform]) in sent[0] and "window=" in sent[0]
    assert not takes_over_input(step.code) and not keys_to_front(step.code) and code_check.check(step.code) is None


def test_private_mode_sends_the_keys_as_often():
    step = plan("scroll down a little", target=CHROME, scope=OneApp("Google Chrome"), platform="darwin")
    assert step is not None and step.code.count('app.press_key("down")') == 4


def test_only_closing_a_tab_asks_first():
    asks = {action for action, command in commands.ALL.items() for platform in VERIFIED_PLATFORMS
            if (step := build_step(Intent(command), target=CHROME, scope=EveryApp(), platform=platform)) and step.risky}
    assert asks == {"close_tab"}


def test_a_browser_with_other_keys_for_it_gets_the_model():
    assert plan("show the downloads", target=Target("Safari", window=7), scope=EveryApp(), platform="darwin") is None
    assert plan("show the downloads", target=CHROME, scope=EveryApp(), platform="darwin") is not None


class LinuxApp:
    """An app as the Linux driver gives it: a read names its windows, and a key may change a title."""

    def __init__(self, titles: list[str], after: list[str]):
        self._titles, self._after, self.sent = titles, after, []

    def read(self, *, view: str, full: bool) -> SimpleNamespace:
        lines = [f'Window {ref}: {json.dumps(title, ensure_ascii=False)} (not expanded); window={ref}' for ref, title in enumerate(self._titles)]
        return SimpleNamespace(text="\n".join(['App: "Google-chrome".', *lines, "Tree: not expanded."]))

    def press_key(self, keys: str, *, window: int) -> None:
        self.sent.append((keys, window))
        self._titles = self._after


def run_on_linux(words: str, titles: list[str], after: list[str]) -> tuple[list[tuple[str, int]], str]:
    chrome = Target("chrome", window=9, title='Say "hi" - Google Chrome', program="Google-chrome")
    step = plan(words, target=chrome, scope=EveryApp(), platform="linux")
    assert step is not None
    app, said = LinuxApp(titles, after), io.StringIO()
    asked: list[str] = []
    computer = SimpleNamespace(app=lambda name: asked.append(name) or app)
    with contextlib.redirect_stdout(said):
        exec(step.code, {"computer": computer})  # noqa: S102 - our own generated code
    assert asked[0] == "Google-chrome" and set(asked[1:]) <= {"Google chrome"}
    return app.sent, said.getvalue()


HI, OTHER = 'Say "hi" - Google Chrome', "Other - Google Chrome"


@pytest.mark.parametrize("words, titles, after, sent, said", (
    ("next tab", [OTHER, HI], [OTHER, "New - Google Chrome"], [("ctrl+tab", 1)], MARKER_VERIFIED),
    ("next tab", [OTHER, HI], [OTHER, HI], [("ctrl+tab", 1)], MARKER_SENT),
    ("next tab", [HI, OTHER], [OTHER], [("ctrl+tab", 0)], MARKER_VERIFIED),
    ("zoom in", [HI], ["New"], [("ctrl+=", 0)], MARKER_SENT),
    ("scroll down a little", [OTHER, HI], [OTHER, HI], [("down", 1)] * 4, MARKER_SENT),
    ("next tab", [OTHER], [], [], ABORT_PREFIX + "missing"),
    ("next tab", [HI, HI], [], [], ABORT_PREFIX + "ambiguous"),
    ("next tab", ["More: " + HI], [], [], ABORT_PREFIX + "missing"),
))
def test_linux_sends_the_keys_to_the_window_with_that_title_or_nowhere(words, titles, after, sent, said):
    keys, printed = run_on_linux(words, titles, after)
    assert keys == sent
    assert said in printed.splitlines()


OPEN = """Window 1, App: "Google Chrome" (window scope); computer.app('application:6').read(window=1).
Window 0: "Other - Google Chrome" (outside read scope); window=0
Tree: full
0 window (reports focus) Say "hi" - Google Chrome, Actions: "x"
\t1 button Say "hi" - Google Chrome
"""


@pytest.mark.parametrize("change, said", (
    (("", ""), MARKER_SENT),
    (("window (reports focus) Say", 'frame Say'), MARKER_SENT),
    (("Window 1, App: \"Google Chrome\" (window scope); computer.app('application:6').read(window=1).", "Window 1: (current); window=1"), MARKER_SENT),
    (("window (reports focus) Say", "window (reports focus) More: Say"), ABORT_PREFIX + "missing"),
    (('Chrome, Actions: "x"', "Chrome and more"), ABORT_PREFIX + "missing"),
))
def test_on_linux_the_window_whose_tree_is_shown_has_its_title_there_and_the_app_the_name_it_gives_itself(change, said):
    step = plan("zoom in", target=Target("chrome", 9, HI, program="Google-chrome"), scope=EveryApp(), platform="linux")
    sent, out = [], io.StringIO()

    def read(**_: object) -> SimpleNamespace:
        return SimpleNamespace(text=OPEN.replace(*change))

    def unknown(**_: object) -> None:
        raise RuntimeError("Application selector has no unique match: Google-chrome")

    apps = {"Google-chrome": SimpleNamespace(read=unknown),
            "Google chrome": SimpleNamespace(read=read, press_key=lambda keys, window: sent.append((keys, window)))}
    with contextlib.redirect_stdout(out):
        exec(step.code, {"computer": SimpleNamespace(app=apps.__getitem__)})  # noqa: S102 - our own generated code
    assert said in out.getvalue().splitlines()
    assert sent == ([("ctrl+=", 1)] if said == MARKER_SENT else [])


def test_an_app_the_linux_driver_cannot_read_gets_no_key():
    step = plan("next tab", target=Target("chrome", 9, HI, program="Google-chrome"), scope=EveryApp(), platform="linux")

    def unreadable(**_: str) -> None:
        raise RuntimeError("Application selector has no unique match")

    said, app = io.StringIO(), SimpleNamespace(read=unreadable)
    with contextlib.redirect_stdout(said):
        exec(step.code, {"computer": SimpleNamespace(app=lambda name: app)})  # noqa: S102 - our own generated code
    assert ABORT_PREFIX + "missing" in said.getvalue().splitlines()


@pytest.mark.parametrize("target, scope", (
    (Target("chrome", 9, HI), EveryApp()),
    (Target("chrome", 9, None, program="Google-chrome"), EveryApp()),
    (Target("chrome", 9, HI, program="Google-chrome"), OneApp("chrome")),
))
def test_linux_needs_the_class_and_the_title_and_has_no_private_mode(target, scope):
    assert plan("next tab", target=target, scope=scope, platform="linux") is None


class Refusing:
    """A browser window whose driver refuses the first presses, saying each time whether anything was sent."""

    def __init__(self, *errors: str) -> None:
        self._errors, self.sent, self.tried = list(errors), 0, 0

    def press_key(self, keys: str, **_: object) -> None:
        self.tried += 1
        if self._errors and (error := self._errors.pop(0)):
            raise RuntimeError(error)
        self.sent += 1


UNSENT, PERHAPS = "context is not ready\nEffect: none", "lost the window\nEffect: possible"


def pressed(words: str, *errors: str) -> tuple[Refusing, str, str]:
    """(the window, what the script printed, its error)"""
    step = build_step(match(words), target=CHROME, scope=EveryApp(), platform="darwin", cached_binding=(3, 4))
    window, said, error = Refusing(*errors), io.StringIO(), ""
    computer = SimpleNamespace(app=lambda ref: window, list_windows=lambda app_name: SimpleNamespace(windows=(), stop_reasons=()))
    with contextlib.redirect_stdout(said):
        try:
            exec(step.code, {"computer": computer})  # noqa: S102 - our own generated code
        except RuntimeError as raised:
            error = str(raised)
    return window, said.getvalue(), error


@pytest.fixture(autouse=True)
def no_waits(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)


def test_a_first_press_that_sent_nothing_is_tried_once_more():
    window, said, error = pressed("zoom in", UNSENT)
    assert (window.sent, error) == (1, "") and MARKER_PRESSED in said.splitlines()


@pytest.mark.parametrize("words, errors, tried", (
    ("zoom in", (UNSENT, UNSENT), 2),
    ("zoom in", (PERHAPS,), 1),
    ("scroll down a little", ("", UNSENT), 2),
))
def test_a_press_that_may_have_been_sent_is_never_sent_again(words, errors, tried):
    window, _, error = pressed(words, *errors)
    assert (window.tried, error) == (tried, errors[-1])


@pytest.mark.parametrize("told, handed_over", ((UNSENT, True), ("driver exited", False)))
@pytest.mark.asyncio
async def test_the_agent_gets_the_request_only_when_nothing_was_sent(told, handed_over):
    events: list[Event] = []
    planner = RecordingPlanner()
    session = Session(planner, lambda _: None, confirm=True, driving=Driving(FakeDesktop(is_error=True, error_text=told), lambda _: None),
                      scope=EveryApp(), instant=True, instant_target=lambda: CHROME)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t", "text": "zoom in", "mode": "act"}))
    await _wait_for(events, "done" if handed_over else "failed")
    await session.close()
    assert len(planner.queries) == int(handed_over)


def listed(*titles: str | None, front: bool = True) -> SimpleNamespace:
    return SimpleNamespace(stop_reasons=(), windows=tuple(
        SimpleNamespace(app_id=5, window_ref=ref, title=title, app_is_foreground=front) for ref, title in enumerate(titles, 1)))


@pytest.mark.parametrize("catalogue, count, sent_to", (
    (listed("One", "Other"), 2, 1),
    (listed(None, "One", "Other"), 3, 2),  # the address bar's own window lies over its browser window
    (listed("One", "Other"), 3, None),  # a window on screen that the driver does not list
    (listed(None, "One", "Other"), 4, None),
    (listed(None, "One", "Other"), None, None),
    (listed(None, "One", "Other", front=False), 3, None),
))
def test_a_mac_window_whose_title_is_not_known_is_the_first_one_with_a_title(catalogue, count, sent_to):
    step = plan("tab 2", target=Target("Google Chrome", 7, title=None, visible_count=count), scope=EveryApp(), platform="darwin")
    sent, said = [], io.StringIO()
    app = SimpleNamespace(press_key=lambda keys, *, window, **_: sent.append(window))
    with contextlib.redirect_stdout(said):
        exec(step.code, {"computer": SimpleNamespace(app=lambda ref: app, list_windows=lambda app_name: catalogue)})  # noqa: S102 - our own code
    assert sent == ([] if sent_to is None else [sent_to])
    assert (ABORT_PREFIX in said.getvalue()) is (sent_to is None)


def test_windows_never_tries_a_press_again():
    """The permission for the real keyboard ends with the first try; the driver's messages would press the key without Ctrl."""
    for cached in (None, (3, 4)):
        step = build_step(match("next tab"), target=CHROME, scope=EveryApp(), platform="win32", cached_binding=cached)
        assert step.real_keys == "ctrl+tab" and step.code.count(".press_key(") == 1 and "for last in" not in step.code
