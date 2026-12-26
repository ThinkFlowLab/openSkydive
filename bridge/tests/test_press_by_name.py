"""Pressing a control by the name that was said: which words ask for it, which control it is, and that nothing else is pressed."""

import asyncio
import json
import re
import threading
from collections.abc import Mapping
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from tests.test_instant import RecordingPlanner, _auto_ack_keys, _wait_for

import openskydive_bridge.session as session_mod
from openskydive_bridge import aimed_agent, authorizer, code_check, commands, driver_options
from openskydive_bridge.controls import Control, controls, is_whole, named, plain, titled
from openskydive_bridge.driver import Driving
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.instant import MARKER_SENT, VERIFIED_PLATFORMS, Target, match, plan
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.runs_commands import UNREAD, Apps, CommandInput, Kind, Reader
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.session import Session

TREES = {path.stem: path.read_text(encoding="utf-8") for path in (Path(__file__).parent / "fixtures" / "controls").glob("*.txt")}
MESSAGES = json.loads(Path(commands.__file__).parents[1].joinpath("messages.json").read_text(encoding="utf-8"))
HEAD = 'Window 0: "Shop", App: "Shop"; computer.app(\'instance:A:1\').read(window=0).\nTree: full\n0 standard window Shop\n'


def tree(*lines: str) -> str:
    return HEAD + "".join(f"\t{line}\n" for line in lines)


@pytest.fixture(params=sorted(TREES))
def recorded(request) -> str:
    return TREES[request.param]


@pytest.mark.parametrize("words, name, kind", (
    ("click Save", "save", None), ("Press the Save button", "save", "button"), ("tap on sign up", "sign up", None),
    ("please click on “Save as…”.", "“save as...”", None), ("click the More news link", "more news", "link"),
    ("press the rush order checkbox", "rush order", "checkbox"), ("click the settings tab", "settings", "tab"),
    ("点击保存", "保存", None), ("点击“保存”按钮", "“保存”", "button"), ("请点一下登录", "登录", None), ("按确定", "确定", None),
    ("press the delete button", "delete", "button"), ("click delete", "delete", None), ("click page up", "page up", None),
))
def test_what_is_heard_as_a_control_to_press(words, name, kind):
    intent = match(words)
    assert intent is not None and intent.action == "press"
    assert (intent.heard["name"], intent.command.kind(intent.heard)) == (name, kind)


@pytest.mark.parametrize("words", (
    "click", "click here", "click it", "click this", "点击这里", "press enter", "press escape", "press the enter key", "press ctrl+s",
    "press command k", "press delete", "press page up", "按回车", "按回车键", "按下空格键", "press a", "click save?", "点击保存？",
    "don't click save", "do not press ok", "click the second button", "click the last link", "别点击保存", "where do I click save",
    "double click save", "right click save", "clicking save", "click save\nand quit", "press space",
))
def test_what_names_no_control_is_for_the_model(words):
    assert match(words) is None


@pytest.mark.parametrize("words, action", (("click the next tab", "press"), ("next tab", "next_tab"), ("press reload", "press"), ("reload", "reload")))
def test_a_command_with_words_of_its_own_comes_first(words, action):
    assert match(words).action == action


@pytest.mark.parametrize("one, other, same", (
    ("Save as…", "save as", True), ("Sign-up", "sign up", True), ("“Ｓave”", "SAVE", True), ("Log in", "login", True), ("Don’t save", "dont save", True),
    ("保存 。", "保存", True), ("C#", "C", False), ("C++", "C", False), ("Zoom -", "Zoom", False), ("+¥30", "30", False),
    ("Save", "Saved", False), ("Send", "Sent", False), ("A/B", "AB", False),
))
def test_names_are_the_same_but_for_case_spaces_and_punctuation(one, other, same):
    assert (plain(one) == plain(other)) is same


def test_the_controls_of_a_real_window(recorded):
    assert is_whole(recorded)
    shown = {control.name: (control.kind, control.enabled, control.on) for control in controls(recorded)}
    assert shown["Count up"] == ("button", True, None)
    assert shown["Locked"] == ("button", False, None)
    assert shown["Rush order"] == ("checkbox", True, False) and shown["Gift wrap"] == ("checkbox", True, True)
    tabs = [(control.name[:3], control.selected) for control in controls(recorded) if control.kind == "tab"]
    assert ("Two", True) in tabs and ("One", False) in tabs


@pytest.mark.parametrize("name, kind, found", (
    ("count up", None, "Count up"), ("COUNT-UP", "button", "Count up"), ("delete draft", None, "Delete draft"), ("more news", None, "More news"),
    ("more news", "link", "More news"), ("more news", "button", None), ("gift wrap", "checkbox", "Gift wrap"), ("reload", None, "Reload"),
    ("twin", None, None), ("locked", None, None), ("count", None, None), ("count up now", None, None), ("coutn up", None, None),
    ("secret code", None, None), ("address and search bar", None, None), ("close", None, None), ("home", None, None), ("29", None, None), ("…", None, None),
))
def test_only_the_one_control_with_that_name_is_found(recorded, name, kind, found):
    control = named(recorded, name, kind)
    assert (control and control.name) == found


@pytest.mark.parametrize("lines, found", (
    (("1 button Save", "2 text Save", "3 group Save"), 1),
    (("1 button Save", "2 button (disabled) Save"), 1),
    (("1 button (reported disabled) Save",), None),
    (("1 button Save", "2 link Save"), None),
    (("1 button Save", "2 text field (text-input) Save, Value: \"x\""), None),
    (("1 button Save", "2 menu item Save"), None),
    (("1 button Save", "2 fancy thing (clickable) Save, Actions: Press"), None),
    (("1 secure text field Save",), None),
    (("1 button \"Save\", Actions: AXShowMenu",), 1),
    (("1 button Save, Description: Keeps the file",), 1),
    (("Elements [button]: 1 Save | 2 Send",), 1),
    (("Elements [button Save]: 1, 2",), None),
    (("Toolbar [top]: 1 button Save",), 1),
    (("1 button Save", "2 [x] checkbox Save"), None),
    (("1 button \"Save, then close\"",), None),
    (("1 button Value: Save",), None),
    (("1 button Save", '2 button "C:\\q" Save'), 1),
    (("1 button Save", "2 button (hidden) Save"), 1),
))
def test_what_makes_a_name_unclear(lines, found):
    control = named(tree(*lines), "save", None)
    assert (control and control.number) == found


def test_a_name_that_ends_in_its_kind_is_found_too():
    shown = tree("1 link Download button", "2 link Radio")
    assert named(shown, "download", "button").number == 1
    assert named(shown, "radio", "button") is None
    assert named(tree("1 link Download button", "2 button Download"), "download", "button") is None


@pytest.mark.parametrize("before, after", (
    ("Tree: full", "Tree: diff"), ("Tree: full", "Tree: partial (presentation budget exhausted)"),
    ("Tree: full", "Tree: full\nNative tree collection incomplete: time"),
))
def test_a_part_of_a_window_does_not_say_that_a_name_is_the_only_one(before, after):
    assert named(tree("1 button Save"), "save", None) is not None
    assert named(tree("1 button Save").replace(before, after), "save", None) is None


def test_words_of_the_app_do_not_make_a_window_a_part():
    assert is_whole(tree("1 button Save", "2 text Payment incomplete"))


def test_linux_calls_every_window_partial_and_only_a_large_one_may_be():
    note = "Window 1 tree partial: Related objects remain unread within this node/depth/time budget.\n"
    many = tuple(f"{number} text x" for number in range(2, 1000))
    assert named(tree("1 button Save") + note, "save", None).number == 1
    assert named(tree("1 button Save", *many) + note, "save", None) is None
    assert named(tree("1 button Save") + note.replace("budget.", "budget. Native collection time budget exhausted."), "save", None) is None


def test_a_button_that_the_system_knows_no_place_of_is_not_there():
    shown = tree("1 button Home", "2 button Save", "9 button More")
    placed = "Window bounds of element 0 (reported geometry): outside: 2; unknown: 1, 5–12, …\n"
    assert [named(shown + placed, name, None) for name in ("home", "more")] == [None, None]
    assert named(shown + placed, "save", None).number == 2
    assert named(shown, "home", None).number == 1


@pytest.mark.parametrize("command", commands.AIMED.values(), ids=lambda command: command.action)
def test_its_texts_are_in_the_catalogue(command):
    assert "{name}" in MESSAGES["step"][command.step] and "{name}" in command.step_zh
    assert "{name}" in MESSAGES["done"][command.done] and "{name}" in command.done_zh


CHROME = Target("Google Chrome", window=7, title="Shop - Google Chrome", visible_count=1, program="chrome")


@pytest.mark.parametrize("platform", sorted(VERIFIED_PLATFORMS))
def test_it_begins_with_a_look_at_that_window(platform):
    step = plan("click save", target=CHROME, scope=EveryApp(), platform=platform)
    assert step is not None and "window=" in step.code and ".click(" not in step.code and "press_key" not in step.code
    assert not takes_over_input(step.code) and not keys_to_front(step.code) and code_check.check(step.code) is None


@pytest.mark.parametrize("target, scope, starts", (
    (Target("Notes", 7, "Shopping"), EveryApp(), True),
    (Target("Notes", 7, "Shopping"), OneApp("Notes"), False),
    (Target("openSkydive", 7, "Settings"), EveryApp(), False),
    (None, EveryApp(), False),
))
def test_it_is_for_any_app_but_openskydive_and_not_in_private_mode(target, scope, starts):
    assert (plan("click save", target=target, scope=scope, platform="darwin") is not None) is starts


class Shop:
    """A desktop with one window, as the driver shows it. ``then`` changes its lines after so many calls."""

    def __init__(self, *lines: str, then: Mapping[int, tuple[str, ...]] | None = None, found: bool = True,
                 before: str = "INSTANT_BINDING app_id=3 window_ref=0\n") -> None:
        self._lines, self._then, self._found, self._before = lines, then or {}, found, before
        self.codes: list[str] = []
        self.pressed: list[int] = []
        self.resets = 0

    @asynccontextmanager
    async def turn(self):
        yield

    async def call(self, title: str, code: str) -> Mapping[str, object]:
        self.codes.append(code)
        self._lines = self._then.get(len(self.codes), self._lines)
        return {"content": [{"type": "text", "text": self._answer(code)}], "isError": False}

    def _answer(self, code: str) -> str:
        if code == "computer.list_apps()" or "list_apps" in code:
            return "app=3 'Shop' (running)"
        if click := re.search(r"\.element\((\d+)\)\.(?:click|perform_action)\(", code):
            self.pressed.append(int(click[1]))
            return MARKER_SENT
        if read := re.search(r"\.element\((\d+)\)\.read\(\)", code):
            line = next((line for line in self._lines if line.startswith(f"{read[1]} ")), None)
            return f"Element {read[1]}:\nTree: full\n{line}" if line else "ComputerUseError: stale_target"
        return self._before + tree(*self._lines) if self._found else "INSTANT_ABORT:missing"

    async def reset(self) -> None:
        self.resets += 1

    async def close(self) -> None:
        pass


FRONT = Target("Shop", 7, "Shop", visible_count=1)


async def said(words: str, desktop: Shop, *, allow: bool | None = None, mode: str = "act", front=lambda: FRONT, apps: Apps | None = None,
               confirm_all: bool = False, reader: Reader | None = None) -> tuple[str, list[str], list[str]]:
    """What the bar says at the end, the questions the person was asked, and what reached the model."""
    events: list[Event] = []
    planner = RecordingPlanner()
    session = Session(planner, lambda _: None, confirm=True, confirm_all=confirm_all, driving=Driving(desktop, lambda _: None), scope=EveryApp(),
                      instant=True, instant_target=front, runs_commands=reader if apps is None else lambda: apps)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t", "text": words, "mode": mode}))
    if allow is not None:
        question = await _wait_for(events, "confirm")
        assert desktop.pressed == []
        await session.handle(Command("answer", {"id": question.fields["id"], "allow": allow}))
    end = await _wait_for(events, "done", "failed")
    await session.close()
    return (end.fields.get("summary") or end.fields.get("reason"),
            [event.fields["question"] for event in events if event.type == "confirm"], planner.queries)


@pytest.fixture(autouse=True)
def _on_a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


SAVE = ("4 button Save", "5 button Delete draft", "6 button Twin", "7 button Twin")


@pytest.mark.asyncio
async def test_the_button_is_pressed_without_a_model_or_a_question():
    desktop = Shop(*SAVE)
    assert await said("click save", desktop) == ("Pressed “Save”.", [], [])
    assert desktop.pressed == [4]


@pytest.mark.asyncio
async def test_a_request_in_chinese_is_answered_in_chinese():
    assert (await said("点击“保存”", Shop("4 button 保存")))[0] == "已按下“保存”。"


@pytest.mark.asyncio
@pytest.mark.parametrize("allow, summary, pressed", ((True, "Pressed “Delete draft”.", [5]), (False, "Skipped: Press “Delete draft”.", [])))
async def test_the_person_is_asked_about_a_risky_button_by_its_name(allow, summary, pressed):
    desktop = Shop(*SAVE)
    assert await said("click delete draft", desktop, allow=allow) == (summary, ["Press “Delete draft”?"], [])
    assert desktop.pressed == pressed


@pytest.mark.asyncio
async def test_what_the_app_writes_is_judged_and_not_only_what_was_said():
    desktop = Shop("4 link Go", "5 button Gift ¥30")  # a price, which is no word of a risky step
    assert await said("click gift ¥30", desktop, allow=False) == ("Skipped: Press “Gift ¥30”.", ["Press “Gift ¥30”?"], [])


@pytest.mark.asyncio
@pytest.mark.parametrize("words, desktop", (
    ("click twin", Shop(*SAVE)), ("click sav", Shop(*SAVE)), ("click the save link", Shop(*SAVE)), ("click save", Shop(found=False)),
))
async def test_none_or_several_go_to_the_agent_and_nothing_is_pressed(words, desktop):
    summary, asked, model = await said(words, desktop)
    assert (summary, asked, desktop.pressed) == ("Planner handled it.", [], []) and len(model) == 1 and words in model[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ("dry", "guide"))
async def test_only_act_mode_presses(mode):
    desktop = Shop(*SAVE)
    assert await said("click save", desktop, mode=mode) == ("Dry run: Press “Save” (nothing clicked or pressed).", [], [])
    assert desktop.pressed == []


@pytest.mark.asyncio
@pytest.mark.parametrize("now", (("5 button Pay now",), ("5 button (disabled) Delete draft",), ("4 button Save",)))
async def test_a_button_that_changed_while_the_question_was_open_is_not_pressed(now):
    desktop = Shop(*SAVE, then={2: now})
    summary, _, model = await said("click delete draft", desktop, allow=True)
    assert summary == "Not run: “Delete draft” changed before it was pressed." and desktop.pressed == [] and model == []


@pytest.mark.asyncio
async def test_a_window_that_is_no_longer_in_front_gets_no_press():
    desktop, looks = Shop(*SAVE), iter([FRONT, Target("Shop", 8, "Shop", visible_count=1)])
    summary, _, _ = await said("click save", desktop, front=lambda: next(looks))
    assert summary.startswith("Not run: the target window changed") and desktop.pressed == []


@pytest.mark.asyncio
@pytest.mark.parametrize("apps", (Apps(commands=frozenset({"shop"}), open=True),))
async def test_a_terminal_is_for_the_agent(apps):
    desktop = Shop(*SAVE)
    assert (await said("click save", desktop, apps=apps))[0] == "Planner handled it."
    assert desktop.codes == []


@pytest.mark.asyncio
async def test_a_terminal_that_is_open_beside_it_does_not_matter():
    desktop = Shop(*SAVE)
    apps = Apps(commands=frozenset({"terminal"}), others=frozenset({"shop"}), open=True)
    assert (await said("click save", desktop, apps=apps))[0] == "Pressed “Save”." and desktop.pressed == [4]


@pytest.mark.asyncio
async def test_every_press_is_asked_about_where_the_person_wants_that():
    assert (await said("click save", Shop(*SAVE), confirm_all=True, allow=True))[1] == ["Press “Save”?"]


def test_control_is_what_the_tree_says():
    assert list(controls(tree("3 [x] checkbox (collapsed) A, Actions: B"))) [-1] == Control(3, "checkbox", "A", True, True, False, False)


@pytest.mark.parametrize("words, action, name", (
    ("tick rush order", "tick", "rush order"), ("check the rush order box", "tick", "rush order"), ("tick the gift wrap checkbox", "tick", "gift wrap"),
    ("勾选“加急”", "tick", "“加急”"), ("勾上加急复选框", "tick", "加急"),
    ("untick rush order", "untick", "rush order"), ("uncheck the rush order checkbox", "untick", "rush order"), ("取消勾选加急", "untick", "加急"),
    ("go to the inbox tab", "tab_by_title", "inbox"), ("switch back to the pull requests tab", "tab_by_title", "pull requests"),
    ("切换到收件箱标签页", "tab_by_title", "收件箱"), ("回到新闻的标签页", "tab_by_title", "新闻"),
))
def test_what_is_heard_as_a_box_or_a_tab(words, action, name):
    intent = match(words)
    assert intent is not None and (intent.action, intent.heard["name"]) == (action, name)


@pytest.mark.parametrize("words, action", (
    ("go to the next tab", "next_tab"), ("switch to the last tab", "last_tab"), ("go to tab 3", "tab_3"), ("切换到下一个标签页", "next_tab"),
    ("go to the other tab", None), ("go to the current tab", None), ("go to the right tab", None), ("go to the 12 tab", None),
    ("tick it", None), ("check", None), ("don't tick rush order", None), ("go to the inbox", None), ("is rush order ticked", None),
))
def test_what_is_no_name_of_a_box_or_a_tab(words, action):
    found = match(words)
    assert (found and found.action) == action


@pytest.mark.parametrize("words, number, boxes, summary, pressed", (
    ("tick rush", 4, ("[ ]", "[x]"), "“Rush” is ticked.", [4]),
    ("untick rush", 4, ("[x]", "[ ]"), "“Rush” is not ticked any more.", [4]),
    ("tick rush", 4, ("[x]", "[x]"), "“Rush” is already ticked. Nothing was pressed.", []),
    ("untick rush", 4, ("[ ]", "[ ]"), "“Rush” is not ticked. Nothing was pressed.", []),
    ("tick rush", 4, ("[ ]", "[ ]"), "Pressed “Rush”, but openSkydive could not see that it changed.", [4]),
))
@pytest.mark.asyncio
async def test_a_box_is_pressed_only_when_it_is_in_the_other_state(words, number, boxes, summary, pressed):
    before, after = (f"{number} {box} checkbox Rush" for box in boxes)
    desktop = Shop(before, then={4: (after,)})  # a look, a second one just before the click, the click, a look
    assert (await said(words, desktop)) == (summary, [], [])
    assert desktop.pressed == pressed


@pytest.mark.asyncio
@pytest.mark.parametrize("lines", (("4 [-] checkbox Rush",), ("4 button Rush",), ("4 checkbox Rush",), ("4 [ ] checkbox Rush", "5 [ ] checkbox Rush")))
async def test_a_box_that_is_not_sure_is_for_the_agent(lines):
    desktop = Shop(*lines)
    assert (await said("tick rush", desktop))[0] == "Planner handled it." and desktop.pressed == []


@pytest.mark.asyncio
async def test_a_box_whose_state_changed_while_the_question_was_open_is_not_pressed():
    desktop = Shop("4 [ ] checkbox Delete all", then={2: ("4 [x] checkbox Delete all",)})
    assert (await said("tick delete all", desktop, allow=True))[0].startswith("Not run: “Delete all” changed") and desktop.pressed == []


CHROME_FRONT = Target("Google Chrome", 7, "Mail", visible_count=1)
TABS = ("4 (*) tab (selected) Inbox (3) - Mail", "5 ( ) tab Pull requests - Memory usage - 23.6 MB", "6 ( ) tab News - Memory usage - 1.6 GB", "7 ( ) tab News of today")


@pytest.mark.asyncio
@pytest.mark.parametrize("words, summary, pressed", (
    ("go to the pull requests tab", "Switched to the tab “Pull requests”.", [5]),
    ("go to the today tab", "Switched to the tab “News of today”.", [7]),
    ("go to the mail tab", "The tab “Inbox (3) - Mail” is already showing.", []),
    ("go to the news tab", "Planner handled it.", []), ("go to the pull tab", "Switched to the tab “Pull requests”.", [5]),
    ("go to the pul tab", "Planner handled it.", []), ("go to the memory tab", "Planner handled it.", []),
))
async def test_a_browser_tab_is_found_by_words_of_its_title(words, summary, pressed):
    after = tuple(line.replace("( ) tab", "(*) tab (selected)") for line in TABS)
    desktop = Shop(*TABS, then={4: after})
    assert (await said(words, desktop, front=lambda: CHROME_FRONT))[0] == summary and desktop.pressed == pressed


@pytest.mark.asyncio
async def test_a_tab_by_its_title_is_only_for_browsers():
    desktop = Shop("4 ( ) tab General")
    assert (await said("go to the general tab", desktop))[0] == "Planner handled it." and desktop.codes == []


@pytest.mark.parametrize("name, found", (("two", "Two"), ("three", "Three"), ("thre", None), ("one", "One")))
def test_the_tabs_of_a_real_window(recorded, name, found):
    tab = titled(recorded, name, None)
    assert (tab and tab.name) == found


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ("勾选“Rush order”", "tick rush order", "tick the rush order checkbox"))
async def test_the_check_of_what_a_model_did_is_not_for_a_box_that_was_ticked_already(words, monkeypatch):
    monkeypatch.setattr(session_mod.sys, "platform", "darwin")
    assert "already ticked" in (await said(words, Shop("4 [x] checkbox Rush order")))[0].replace("本来就已勾选", "already ticked")


@pytest.mark.asyncio
async def test_a_step_that_only_an_agent_can_put_another_way_goes_to_it(monkeypatch):
    async def unread(self, code):
        return None, authorizer.APPS_NOT_READ

    monkeypatch.setattr(authorizer.Authorizer, "_runs_command", unread)
    monkeypatch.setattr(authorizer.Authorizer, "_not_run", lambda self, title, reading, why: self._undone.append(
        authorizer._Undone(title, frozenset(), 0, frozenset())) or why)
    desktop = Shop(*SAVE)
    _, asked, model = await said("click save", desktop)
    assert len(model) == 1 and desktop.pressed == [] and asked == []


class ReadsSome:
    """A reader that tells of the apps one step names, as those of macOS and Windows do."""

    def __init__(self, apps: Apps) -> None:
        self._apps, self.asked = apps, []

    def __call__(self) -> Apps:
        raise AssertionError("it was asked for every app")

    def of(self, called: frozenset[str], front: bool) -> Apps:
        self.asked.append((called, front))
        return self._apps


def broken() -> Apps:
    raise OSError("no such device")


@pytest.mark.parametrize("read, terminal", (
    (lambda: Apps(commands=frozenset({"shop"})), True), (lambda: Apps(commands=frozenset({"terminal"}), others=frozenset({"shop"})), False),
    (lambda: Apps(front=Kind.COMMANDS), True), (lambda: Apps(front=Kind.HOST), False), (lambda: UNREAD, True), (broken, True),
    (ReadsSome(Apps(commands=frozenset({"shop"}))), True), (ReadsSome(Apps(others=frozenset({"shop"}))), False),
))
def test_an_app_is_a_terminal_by_its_name_or_by_what_is_in_front(read, terminal):
    commands_ = CommandInput(read, str, lambda number: [])
    assert commands_.is_command_line("Shop.app", "Shop") is terminal
    assert getattr(read, "asked", [(frozenset({"shop"}), True)]) == [(frozenset({"shop"}), True)]


@pytest.mark.asyncio
async def test_an_app_that_cannot_be_told_in_time_is_for_the_agent(monkeypatch):
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.02)
    desktop, held = Shop(*SAVE), threading.Event()

    def slow() -> Apps:
        held.wait(2)
        return Apps()

    try:
        assert (await said("click save", desktop, reader=slow))[0] == "Planner handled it." and desktop.codes == []
    finally:
        held.set()


@pytest.mark.parametrize("system, takes, option", (
    ("darwin", True, 'observe="none"'), ("darwin", False, ""), ("win32", True, 'observe="none"'), ("linux", True, 'settle="reported"'),
))
def test_a_click_the_bridge_looks_at_itself_waits_for_no_read(monkeypatch, system, takes, option):
    monkeypatch.setattr(driver_options.sys, "platform", system)
    monkeypatch.setattr(driver_options, "element_click_supported", lambda option: takes)
    assert driver_options.unseen_click() == option


@pytest.mark.asyncio
async def test_the_click_goes_to_the_program_that_was_read_and_is_quick_where_the_driver_can(monkeypatch):
    monkeypatch.setattr(aimed_agent, "unseen_click", lambda: 'observe="none"')
    desktop = Shop(*SAVE)
    assert (await said("click save", desktop))[0] == "Pressed “Save”."
    assert desktop.codes[1:] == ['computer.app("instance:A:1").element(4).read()',
                                 'computer.app("instance:A:1").element(4).click(observe="none")\n'
                                 'print("INSTANT_PRESSED")\nprint("INSTANT_SENT")']


@pytest.mark.asyncio
async def test_a_look_that_a_pause_cut_is_made_again_after_it():
    events: list[Event] = []
    desktop, slow = Shop(*SAVE), asyncio.Event()
    call = desktop.call

    async def first_is_slow(title: str, code: str) -> Mapping[str, object]:
        if not slow.is_set():
            slow.set()
            await asyncio.sleep(5)
        return await call(title, code)

    desktop.call = first_is_slow
    session = Session(RecordingPlanner(), lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(),
                      instant=True, instant_target=lambda: FRONT)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t", "text": "click save", "mode": "act"}))
    await asyncio.wait_for(slow.wait(), 2)
    await session.handle(Command("pause", {"task": "t"}))
    await asyncio.sleep(0.05)
    assert desktop.codes == [] and not [event for event in events if event.type in ("done", "failed")]
    await session.handle(Command("resume", {"task": "t"}))
    assert (await _wait_for(events, "done", "failed")).fields.get("summary") == "Pressed “Save”."
    await session.close()
    assert desktop.pressed == [4]


@pytest.mark.asyncio
async def test_on_linux_the_click_goes_to_the_app_by_the_name_it_was_found_with(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    desktop = Shop(*SAVE, before="INSTANT_APP Google chrome\n")
    front = Target("chrome", 7, "Shop - Google Chrome", program="Google-chrome")
    assert (await said("click save", desktop, front=lambda: front))[0] == "Pressed “Save”."
    assert "print(\"INSTANT_APP \" + called)" in desktop.codes[0]
    assert all(code.startswith('computer.app("Google chrome").element(4).') for code in desktop.codes[1:]) and desktop.pressed == [4]


@pytest.mark.asyncio
async def test_a_look_that_does_not_say_its_app_presses_nothing():
    desktop = Shop(*SAVE)
    desktop._answer = lambda code: tree(*SAVE).split("\n", 1)[1]
    assert (await said("click save", desktop))[0] == "Planner handled it." and len(desktop.codes) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("line, press", (
    ("4 link News, Secondary Actions: jump, showContextMenu", 'perform_action("jump")'),
    ("4 link News, Secondary Actions: showContextMenu, jump", 'perform_action("jump")'),
    ("4 link News, Secondary Actions: showContextMenu", "click("), ("4 button News, Secondary Actions: jump", "click("),
))
async def test_a_link_that_has_an_action_of_its_own_is_opened_by_it(line, press):
    desktop = Shop(line)
    assert (await said("click news", desktop))[0] == "Pressed “News”." and f".element(4).{press}" in desktop.codes[-1]


UNSURE = "openSkydive cannot tell whether it pressed “Save”. Look at the app before you try again."


@pytest.mark.asyncio
@pytest.mark.parametrize("error, summary", (
    ("ComputerUseError: click: hit_mismatch.\nEffect: none", "Planner handled it."),
    ("ComputerUseError: click: lost.\nEffect: possible", UNSURE), ("ComputerUseError: lost.\n4 text Effect: none", UNSURE),
    ("INSTANT_PRESSED\nNameError: x\nEffect: none", UNSURE),
))
async def test_a_click_that_the_driver_did_not_send_is_for_the_agent_and_one_it_may_have_sent_is_not(error, summary):
    desktop = Shop(*SAVE)
    call = desktop.call

    async def fails(title: str, code: str) -> Mapping[str, object]:
        if ".click(" in code:
            return {"content": [{"type": "text", "text": error}], "isError": True}
        return await call(title, code)

    desktop.call = fails
    said_, _, model = await said("click save", desktop)
    assert (said_, len(model)) == (summary, 0 if summary == UNSURE else 1)


@pytest.mark.asyncio
async def test_a_box_that_shows_its_new_state_a_little_later_is_ticked():
    desktop = Shop("4 check box (off) Rush", then={6: ("4 check box (on) Rush",)})  # the third look after the click
    assert (await said("tick rush", desktop))[0] == "“Rush” is ticked." and len(desktop.codes) == 6


@pytest.mark.parametrize("platform, target, asked, count", (
    ("darwin", Target("Notes", 7, "A", visible_count=2), "Notes", "2"), ("win32", Target("Notes", 7, "A", visible_count=2, program="notepad"), "notepad", "None"),
))
def test_the_window_is_looked_for_as_each_system_lists_it(platform, target, asked, count):
    code = plan("click save", target=target, scope=EveryApp(), platform=platform).code
    assert f'computer.list_windows(app_name="{asked}")' in code and f"expected_count = {count}\n" in code


@pytest.mark.parametrize("target", (Target("chrome", 9, None, program="Google-chrome"), Target("chrome", 9, "A"), Target("chrome", 9, " ", program="Google-chrome")))
def test_linux_needs_the_class_and_the_title_of_the_window_to_look_at(target):
    assert plan("click save", target=target, scope=EveryApp(), platform="linux") is None
