"""Every instant command, whatever its module: its words are its own, it can run on each system, and its texts exist."""

import contextlib
import io
import json
import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from openskydive_bridge import code_check, commands, driver_patches, session as session_mod
from openskydive_bridge.commands.shortcut import Shortcut, chord_of, ctrl_or_cmd, everywhere, sentence
from openskydive_bridge.driver import Driving
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.instant import ABORT_PREFIX, MARKER_PRESSED, VERIFIED_PLATFORMS, Intent, Target, build_step, match, plan
from openskydive_bridge.chords import unreadable_chord
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.session import Session
from tests.test_instant import FakeDesktop, RecordingPlanner, _auto_ack_keys, _wait_for

MESSAGES = json.loads(Path(commands.__file__).parents[1].joinpath("messages.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _a_system_that_runs_them(monkeypatch):
    """The targets here are windows of macOS and Windows; test_instant_linux.py has those of Linux."""
    if session_mod.PLATFORM == "linux":
        monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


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
    expected = VERIFIED_PLATFORMS - {"linux"} if command in commands.scroll.COMMANDS else VERIFIED_PLATFORMS
    assert set(command.keys) == expected
    ways = [*command.keys.values(), *(way for keys in command.keys_in.values() for way in keys.values())]
    assert not [chord for way in ways if (chord := chord_of(way)) is not None and unreadable_chord(chord)]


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
    assert downloads.way("Google Chrome", "darwin") == "cmd+shift+j" and downloads.way("Safari", "darwin") is None
    assert commands.ALL["go_back"].way("Safari", "darwin") == "cmd+["


@pytest.mark.parametrize("app, words, mac, others", (
    *((app, *keys) for app in ("Opera", "opera", "Opera GX", "Vivaldi") for keys in (
        ("next tab", "cmd+alt+right", "ctrl+page_down"), ("上一个标签页", "cmd+alt+left", "ctrl+page_up"), ("tab 2", "cmd+2", "ctrl+2"))),
    ("Opera", "the last tab", None, None), ("Vivaldi", "the last tab", "cmd+9", "ctrl+9"),
    ("Opera", "find on this page", None, "ctrl+f"), ("Vivaldi", "find on this page", "cmd+f", "ctrl+f"),
))
def test_a_browser_gets_its_own_keys(app, words, mac, others):
    front = replace(CHROME, app=app)
    windows = plan(words, target=front, scope=EveryApp(), platform="win32")
    assert (windows.real_keys if windows else None) == others
    step = plan(words, target=front, scope=EveryApp(), platform="darwin")
    assert step is None if mac is None else f'press_key("{mac}"' in step.code


def test_chrome_keeps_its_keys_for_tabs():
    pressed = {words: plan(words, target=CHROME, scope=EveryApp(), platform="win32").real_keys for words in ("next tab", "上一个标签页", "the last tab")}
    assert pressed == {"next tab": "ctrl+tab", "上一个标签页": "ctrl+shift+tab", "the last tab": "ctrl+9"}


@pytest.mark.parametrize("scope, offers, background, runs", (
    (EveryApp(), True, False, True), (EveryApp(), False, False, False), (EveryApp(), True, True, False), (OneApp("Google Chrome"), True, False, False)))
def test_windows_presses_only_where_the_real_keyboard_is_free(monkeypatch, scope, offers, background, runs):
    monkeypatch.setattr(driver_patches, "offers_real_keys", lambda: offers)
    monkeypatch.setattr("openskydive_bridge.instant.background_input", lambda *, system: background)
    assert (plan("next tab", target=CHROME, scope=scope, platform="win32") is not None) is runs


def test_guide_names_the_keys_of_the_browser_in_front():
    step = plan("next tab", target=replace(CHROME, app="Opera"), scope=EveryApp(), platform="win32")
    assert step.guide_summary == "Press Ctrl+PgDn to switch to next tab."


@pytest.mark.parametrize("words, action", (
    ("go back", "go_back"), ("back", "go_back"), ("后退", "go_back"), ("返回上一页", "go_back"),
    ("go forward", "go_forward"), ("前进", "go_forward"), ("forward", None),
    ("refresh the page", "reload"), ("reload", "reload"), ("刷新", "reload"), ("刷新页面", "reload"),
    ("go to the browser's home page", "home_page"), ("浏览器主页", "home_page"), ("go to the home page", None), ("主页", None),
    ("go to the address bar", "address_bar"), ("地址栏", "address_bar"),
    ("find on this page", "find_on_page"), ("页内查找", "find_on_page"),
    ("bookmark this page", "bookmark"), ("收藏这个网页", "bookmark"), ("收藏", None), ("添加书签", "bookmark"),
    ("show the browser's downloads", "downloads"), ("open the downloads page", "downloads"), ("打开浏览器下载内容", "downloads"),
    ("show my downloads", None), ("打开下载内容", None),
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
def test_it_becomes_a_step_that_sends_its_keys_to_that_window_only(command, platform, cached, monkeypatch):
    monkeypatch.setattr("openskydive_bridge.instant._mac_layout", lambda: "com.apple.keylayout.US")
    step = build_step(Intent(command), target=CHROME, scope=EveryApp(), platform=platform, cached_binding=cached)
    if platform == "linux" and command in commands.scroll.COMMANDS:
        assert step is None
        return
    assert step is not None
    sent = [line.strip() for line in step.code.splitlines() if ".press_key(" in line]
    chord = chord_of(command.keys[platform])
    assert len(sent) == (chord is not None)  # a wheel presses nothing (test_scroll_commands.py)
    assert all(json.dumps(chord) in line and "window=" in line for line in sent)
    assert not takes_over_input(step.code) and not keys_to_front(step.code) and code_check.check(step.code) is None


def test_only_closing_a_tab_asks_first():
    asks = {action for action, command in commands.ALL.items() for platform in VERIFIED_PLATFORMS
            if (step := build_step(Intent(command), target=CHROME, scope=EveryApp(), platform=platform)) and step.risky}
    assert asks == {"close_tab"}


def test_a_browser_with_other_keys_for_it_gets_the_model():
    assert plan("show the downloads page", target=Target("Safari", window=7), scope=EveryApp(), platform="darwin") is None
    assert plan("show the downloads page", target=CHROME, scope=EveryApp(), platform="darwin") is not None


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
    assert step.bound_app == 3
    computer = SimpleNamespace(app={3: window}.__getitem__, list_windows=lambda app_name: SimpleNamespace(windows=(), stop_reasons=()))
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
    (listed("Window", "One", "Other"), 2, None),
    (listed("Window", "Popup", front=False), 1, None),
    (listed("Window", "One"), 1, None),
    (listed("Window", "One"), 2, 1),  # a page with that title
    (listed("Window", "One"), 3, None),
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
        assert step.real_keys == "ctrl+tab" and step.code.count(".press_key(") == 1 and "except Exception" not in step.code


@pytest.mark.parametrize("lists, sent, looks", (
    ((listed("One"),), [1], 1),
    ((listed(), listed("One")), [1], 2),
    ((SimpleNamespace(stop_reasons=("a window changed",), windows=()), listed("One")), [1], 2),
    ((listed(), listed()), [], 2),
))
def test_a_window_that_is_not_listed_is_looked_for_once_more(lists, sent, looks):
    step = plan("zoom in", target=Target("Google Chrome", 7, title=None, visible_count=1), scope=EveryApp(), platform="darwin")
    pressed, left, said = [], list(lists), io.StringIO()
    app = SimpleNamespace(press_key=lambda keys, *, window, **_: pressed.append(window))
    with contextlib.redirect_stdout(said):
        exec(step.code, {"computer": SimpleNamespace(app=lambda ref: app, list_windows=lambda app_name: left.pop(0))})  # noqa: S102
    assert (pressed, len(lists) - len(left)) == (sent, looks)
    assert (ABORT_PREFIX in said.getvalue()) is (not sent)


def test_which_commands_are_proven_by_a_new_window_title():
    proven = {action for action, command in commands.ALL.items() if command.retitles}
    assert proven == {"next_tab", "prev_tab", "last_tab", "new_tab", "close_tab", "reopen_tab", "go_back", "go_forward", "home_page",
                      "downloads", "history", *(f"tab_{number}" for number in range(1, 9))}


@pytest.mark.asyncio
@pytest.mark.parametrize("before, words, at_once", (
    ("write the summary", "copy that", False), ("write the summary", "undo that", False), ("write the summary", "undo", False),
    ("write the summary", "bookmark it", False), ("write the summary", "zoom in", True),
    ("select all", "copy that", True), ("zoom in", "undo", True),
))
async def test_words_that_can_mean_the_models_answer_go_to_it_right_after_its_turn(before, words, at_once):
    events: list[Event] = []
    planner, desktop = RecordingPlanner(), FakeDesktop()
    session = Session(planner, lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(), instant=True,
                      instant_target=lambda: CHROME)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t", "text": before, "mode": "act"}))
    await _wait_for(events, "done")
    keys, asked = len(desktop.calls), len(planner.queries)
    events.clear()
    await session.handle(Command("follow_up", {"task": "t", "text": words, "mode": "act"}))
    await _wait_for(events, "done")
    await session.close()
    assert (len(desktop.calls) - keys, len(planner.queries) - asked) == ((1, 0) if at_once else (0, 1))


@pytest.mark.asyncio
async def test_after_the_model_took_over_a_command_the_turn_is_the_models():
    """The driver refused "zoom in", so the model did it: "undo" can mean what it did."""
    events: list[Event] = []
    planner, desktop = RecordingPlanner(), FakeDesktop(is_error=True, error_text=UNSENT)
    session = Session(planner, lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(), instant=True,
                      instant_target=lambda: CHROME)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    for kind, words in (("start", "zoom in"), ("follow_up", "undo")):
        events.clear()
        await session.handle(Command(kind, {"task": "t", "text": words, "mode": "act"}))
        await _wait_for(events, "done")
    await session.close()
    assert len(desktop.calls) == 1 and len(planner.queries) == 2


@pytest.mark.parametrize("titles,count", [
    ((None, "One", "Other"), 3), ((None, "One"), 2), (("Window", "One", None), 3),
    (("Window", "Popup"), 1), (("Window", "One", "Other"), 2),
])
def test_closing_a_tab_does_not_go_to_a_window_that_is_only_the_likely_one(titles, count):
    windows = listed(*titles)
    step = plan("close this tab", target=Target("Google Chrome", 7, title=None, visible_count=count), scope=EveryApp(), platform="darwin")
    said, computer = io.StringIO(), SimpleNamespace(list_windows=lambda app_name: windows)
    with contextlib.redirect_stdout(said):
        exec(step.code, {"computer": computer})  # noqa: S102 - our own generated code
    assert ABORT_PREFIX + "ambiguous" in said.getvalue().splitlines()


@pytest.mark.parametrize("words, titles, order, wanted", [
    ("tab 2", (None, "Window", "One", "Other"), (True, False, True, True), [3]),
    ("find on this page", (None, "Panel", "Window", "Other"), (True, False, True, True), [3]),
    ("tab 1", ("Window", "Panel", "One"), (True, False, True), [1]),
    ("tab 2", (None, "Window", "Other"), (True, False, True, True), []),
    ("close this tab", ("Window",), (True, False, True, True), []),
    ("close this tab", (None, "Window", "One", "Other"), (True, False, True, True), []),
])
def test_mac_browser_navigation_observes_the_system_window_order(words, titles, order, wanted):
    target = Target("Google Chrome", 7, visible_count=sum(order), mac_rows=order)
    assert sent_windows(words, target, titles) == wanted


def sent_windows(words: str, target: Target, titles: tuple[str | None, ...]) -> list[int]:
    step = plan(words, target=target, scope=EveryApp(), platform="darwin")
    sent = []
    app = SimpleNamespace(press_key=lambda keys, *, window, **_: sent.append(window))
    computer = SimpleNamespace(app=lambda ref: app, list_windows=lambda app_name: listed(*titles))
    exec(step.code, {"computer": computer})  # noqa: S102
    return sent


@pytest.mark.parametrize("first", ["zoom in", "tab 2"])
@pytest.mark.parametrize("hide", (True, False))
async def test_window_order_stays_safe_between_commands(first: str, hide: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")
    sent, events = [], []
    app = SimpleNamespace(press_key=lambda keys, *, window, **_: sent.append(window))
    catalogue = listed(None, "Window", "One", "Other")
    computer = SimpleNamespace(app=lambda ref: app, list_windows=lambda app_name: catalogue)

    class Desktop(FakeDesktop):
        async def call(self, title: str, code: str, **options: object) -> dict:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                exec(code, {"computer": computer})  # noqa: S102
            return {"content": [{"type": "text", "text": output.getvalue()}], "isError": False}

    target = Target("Google Chrome", 7, visible_count=3, mac_rows=(True, False, True, True))
    session = Session(RecordingPlanner(), events.append, confirm=False, driving=Driving(Desktop(), events.append),
                      scope=EveryApp(), instant=True, instant_target=lambda: target)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    try:
        for index, words in enumerate((first, "tab 2", "zoom in", "close this tab")):
            if index == 2 and hide:
                target = Target("Google Chrome", 7, visible_count=3)
                catalogue = listed("One", "Other", "Window")
            if index == 3:
                target = Target("Google Chrome", 7, visible_count=3, mac_rows=(True, False, True, True))
                catalogue = listed(None, "Window", "One", "Other")
            events.clear()
            await session.handle(Command("start", {"task": str(index), "text": words, "mode": "act"}))
            await _wait_for(events, "done")
        assert sent == [3, 3, 1 if hide else 3]
    finally:
        await session.close()


@pytest.mark.parametrize("platform, words, order, reuse", [
    ("darwin", "close this tab", (), False), ("darwin", "zoom in", (False, True, True), False),
    ("darwin", "zoom in", (), True), ("win32", "close this tab", (), True),
])
def test_window_order_controls_reuse(platform, words, order, reuse) -> None:
    target = Target("Google Chrome", 7, visible_count=2, mac_rows=order)
    step = build_step(match(words), target=target, scope=EveryApp(), platform=platform, cached_binding=(3, 7))
    assert step.used_window_cache is reuse


@pytest.mark.parametrize("words", ["close this tab", "tab 2"])
@pytest.mark.parametrize("titles, name, wanted", [
    (("Window", "One", "Other"), "Window", []), (("Window",), "Window", []),
    (("Window", "One", "Other"), "One", [2]), (("Window", "Window", "Other"), "Window", [2]),
])
def test_window_order_filters_named_accessories(words, titles, name, wanted):
    target = Target("Google Chrome", 7, title=name, visible_count=2, mac_rows=(False, True, True))
    assert sent_windows(words, target, titles) == wanted


@pytest.mark.parametrize("title,expected,window", [
    ("Docs", "Docs - Google Chrome", 3), ("Other", "Docs - Google Chrome", None),
    ("Notes", "Notes", 3), ("文档", "文档", 3), ("Docs", None, 3),
    ("Docs and more", "Docs", None), ("Notes", "Note", None),
])
@pytest.mark.parametrize("word,keys", [("next tab", "ctrl+tab"), ("zoom in", "cmd+=")])
def test_private_shortcut_reads_the_single_window_root(title, expected, window, word, keys):
    tree = ('Window 3, App: "Google Chrome"; computer.app(\'instance:id\').read(window=3).\n'
            'Reported input window: unknown\nTree: full\nAX: collected; Image: not requested.\n'
            f'69 standard window {title}, Document: https://example.com/, Actions: "AXRaise"\n70 text Docs')
    target = Target("Google Chrome", 7, title=expected, visible_count=1)
    assert private_keys(tree, target, word) == ([(keys, window)] if window is not None else [])


def private_keys(tree: str, target: Target, words: str) -> list[tuple[str, int]]:
    sent = []
    app = SimpleNamespace(read=lambda view: SimpleNamespace(text=tree),
                          press_key=lambda keys, **target: sent.append((keys, target.get("window"))))
    step = plan(words, target=target, scope=OneApp(target.app), platform="darwin")
    assert step is not None
    exec(step.code, {"computer": SimpleNamespace(app={target.app: app}.__getitem__)})
    return sent


@pytest.mark.parametrize("header,window", [
    ('Window 2: "Docs"; window=2', 2),
    ('Window 2: "Mail"; window=2\nWindow 3: "Docs"; window=3', 3),
    ('Window 2: "Docs"; window=2\nWindow 3: "Docs"; window=3', None),
    ('Window 2: "Docs"; window=2\nWindow 2: "Other"; window=2', None),
    ('Window 2: "Docs"; window=2\nReported input window: 4', None),
    ('Window 2: "Docs"; window=2\nDirectory partial: timeout', None),
    ('Window 2: "Docs"; window=2\nWindow 0: (current); window=0', None),
    ('Window 2: "Docs"; window=2\nWindow 0: "Other" (current); window=0', None),
    ('Window 2: "Docs"; window=2\nWindow 0: "Other" (reports input); window=0', None),
    ('Window 2: "Doc"; window=2', None),
    ('Window 2, App: "Chrome"\nTree: full\n0 button Docs', None),
    ('Window 2, App: "Chrome"\nTree: full\n0 standard window Other\n1 standard window Docs', None),
    ('Window 2, App: "Chrome"\nTree: full\n0 standard window Docs\nReported input window: 1', None),
    ("", None),
])
def test_private_close_checks_all_window_headers(header, window):
    assert private_keys(header, CHROME, "close this tab") == ([("cmd+w", window)] if window is not None else [])


def test_private_shortcut_without_title_needs_one_visible_window():
    tree = 'Window 2: "Docs"; window=2'
    for count in (None, 0, 2):
        assert private_keys(tree, Target("Google Chrome", 7, visible_count=count), "zoom in") == []
    target = Target("Google Chrome", 7, visible_count=1)
    assert private_keys(tree, target, "zoom in") == [("cmd+=", 2)]
    assert private_keys(tree + '\nWindow 3: "Other"; window=3', target, "zoom in") == []


def test_private_shortcut_matches_the_driver_unicode_heading():
    target = Target("Google Chrome", 7, title="文档 - Google Chrome", visible_count=1)
    assert private_keys('Window 4: "文档"; window=4', target, "zoom in") == [("cmd+=", 4)]


def test_private_shortcut_reads_the_window_around_the_focused_field():
    fixture = Path(__file__).with_name("fixtures") / "driver-8f79c0b" / "chrome_form.txt"
    tree = fixture.read_text(encoding="utf-8")
    target = Target("Google Chrome", 7, title="Planner test page", visible_count=1)
    direct = 'Window 0, App: "Google Chrome"\nTree: full\n' + tree[tree.index("AX: collected;"):]
    quoted = direct.replace('Window 0, App:', 'Window 0: "Planner test page", App:')
    indexed = tree.replace("0 standard window", "Index is 0-based.\n0 standard window")
    table = direct.replace("0 standard window", "Index is 0-based. Row/Column are 1-based.\n0 standard window")
    for observed in (tree, direct, quoted, indexed, table):
        assert private_keys(observed, target, "zoom in") == [("cmd+=", 0)]
        wrong = observed.replace("focus in window 0", "focus in window 1")
        assert private_keys(wrong, target, "zoom in") == []


@pytest.mark.parametrize("extra", ['Window 3: "Directory partial: Test"; window=3', "1 text Directory partial: test"])
@pytest.mark.parametrize("words,keys", [("zoom in", "cmd+="), ("close this tab", "cmd+w")])
def test_private_window_diagnostics_are_separate_from_page_content(extra, words, keys):
    tree = 'Window 2: "Docs"; window=2\n' + extra
    assert private_keys(tree, CHROME, words) == [(keys, 2)]
    assert private_keys(tree + "\nDirectory partial: timeout", CHROME, words) == []


@pytest.mark.parametrize("heading", ["Menu source 3", "Popup source 3", "Application content source 3", "Interface source 3",
                                     "Menu for window=2", "Popup for window=2", "Content for window=2"])
@pytest.mark.parametrize("flag", ["current", "reports input"])
def test_private_shortcut_rejects_an_active_supplement(heading, flag):
    tree = f'Window 2: "Docs" (main, not expanded); window=2\n{heading}: "Other" ({flag}, not expanded)'
    assert private_keys(tree, CHROME, "close this tab") == []
    passive = tree.replace(f'"Other" ({flag},', f'"{flag}" (parent=2,')
    assert private_keys(passive, CHROME, "zoom in") == [("cmd+=", 2)]


@pytest.mark.parametrize("title", ["News | Wiki", "First, Last", "Work: Open", "Topic, Document: notes", 'He said "yes"', "A, Actions: B"])
def test_private_window_root_compares_the_rendered_title(title):
    encoded = json.dumps(title, ensure_ascii=False)
    tree = f'Window 3, App: "Google Chrome"\nTree: full\n0 standard window {encoded}, Document: https://example.com/'
    expected = Target("Google Chrome", 7, title=title, visible_count=1)
    other = Target("Google Chrome", 7, title=encoded, visible_count=1)
    assert private_keys(tree, other, "close this tab") == []
    assert private_keys(tree, expected, "zoom in") == [("cmd+=", 3)]
    assert private_keys(tree.replace(encoded, encoded + " and more"), expected, "zoom in") == []


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\x85"])
def test_private_window_heading_uses_newlines_only(separator):
    title = "Release" + separator + "Notes"
    tree = f'Window 3: "{title}"; window=3'
    target = Target("Google Chrome", 7, title=title, visible_count=1)
    assert private_keys(tree, target, "zoom in") == [("cmd+=", 3)]


@pytest.mark.parametrize("extra", [", Document: https://example.com/", ', Actions: "AXRaise"', ", Description: ABC"])
def test_private_shortcut_never_reads_driver_attributes_as_part_of_a_title(extra):
    tree = f'Window 3, App: "Google Chrome"\nTree: full\n0 standard window Docs{extra}, Actions: "AXRaise"'
    target = Target("Google Chrome", 7, title="Docs" + extra, visible_count=1)
    assert private_keys(tree, target, "close this tab") == []


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\x7f", "\x85", "\x9f"])
def test_private_shortcut_recognizes_escaped_accessibility_titles(separator):
    title = "Release" + separator + "Notes"
    tree = f'Window 3, App: "Google Chrome"\nTree: full\n0 standard window {json.dumps(title)}, Actions: "AXRaise"'
    target = Target("Google Chrome", 7, title=title, visible_count=1)
    assert private_keys(tree, target, "zoom in") == [("cmd+=", 3)]
    literal = Target("Google Chrome", 7, title=json.dumps(title)[1:-1], visible_count=1)
    assert private_keys(tree, literal, "close this tab") == []


@pytest.mark.parametrize("app, keys", (("Safari", None), ("Safari浏览器", None), ("Safari Technology Preview", None), ("Firefox", "cmd+d"), ("Google Chrome", "cmd+d")))
def test_a_bookmark_that_only_opens_a_dialog_is_for_the_model(app, keys):
    """Safari asks where to put it, and has no bookmark until someone presses Add."""
    step = plan("bookmark this page", target=replace(CHROME, app=app), scope=EveryApp(), platform="darwin")
    assert step is None if keys is None else f'press_key("{keys}"' in step.code
