"""Pressing a control by the name that was said: which words ask for it, which control it is, and that nothing else is pressed."""

import asyncio
import json
import re
import threading
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from types import SimpleNamespace
from pathlib import Path

import pytest
from tests.test_instant_linux import tree_of
from tests.test_commands import UNSENT, Refusing, listed
from tests.test_instant import RecordingPlanner, _auto_ack_keys, _wait_for

import openskydive_bridge.session as session_mod
from openskydive_bridge import aimed_agent, authorizer, code_check, commands, driver_options
from openskydive_bridge.controls import Control, controls
from openskydive_bridge.driver import Driving
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.instant import MARKER_SENT, VERIFIED_PLATFORMS, Intent, Target, build_step, match, plan
from openskydive_bridge.openjiuwen_shapes import AgentFailed
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.real_agent import NOT_INSTALLED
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
    "press Meta+q", "press Opt+F4", "press Super+W", "press PageDown", "press PageUp", "press Ctrl-S", "press Ctrl++",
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
    expected = "Press “Save”" if mode == "guide" else "Dry run: Press “Save” (nothing clicked or pressed)."
    assert await said("click save", desktop, mode=mode) == (expected, [], [])
    assert desktop.pressed == []


@pytest.mark.asyncio
@pytest.mark.parametrize("now", (("5 button Pay now",), ("5 button (disabled) Delete draft",), ("4 button Save",)))
async def test_a_button_that_changed_while_the_question_was_open_is_not_pressed(now):
    desktop = Shop(*SAVE, then={2: now})
    summary, _, model = await said("click delete draft", desktop, allow=True)
    assert summary == "Not run: “Delete draft” changed before it was pressed." and desktop.pressed == [] and model == []


@pytest.mark.asyncio
@pytest.mark.parametrize("name, before, after", (
    ("Delete draft", ("5 button Delete draft", "6 button (disabled) Delete draft"), ("5 button Delete draft", "6 button Delete draft")),
    ("Gift", ("4 button Gift",), ("4 button Gift, Control value: $30",)),
    ("Book", ("4 button Book, Control value: $20",), ("4 button Book, Control value: $50",)),
))
async def test_approval_requires_the_same_unique_control_and_words(name, before, after):
    desktop = Shop(*before, then={2: after})
    summary, _, model = await said(f"click {name}", desktop, allow=True if name != "Gift" else None)
    assert summary == f"Not run: “{name}” changed before it was pressed." and desktop.pressed == [] and model == []


@pytest.mark.asyncio
async def test_a_replacement_app_with_the_same_button_gets_no_click():
    desktop = Shop(*SAVE)
    answer = desktop._answer
    desktop._answer = lambda code: answer(code).replace("instance:A:1", "instance:B:2") if len(desktop.codes) == 2 else answer(code)
    assert (await said("click save", desktop))[0] == "Not run: “Save” changed before it was pressed."
    assert desktop.pressed == []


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
    assert list(controls(tree("3 [x] checkbox (collapsed) A, Actions: B"))) [-1] == Control(3, "checkbox", "A", True, True, False, False, False)


@pytest.mark.asyncio
async def test_a_step_that_only_an_agent_can_put_another_way_goes_to_it(monkeypatch):
    async def unread(self, code, asked=False):
        return None, authorizer.APPS_NOT_READ

    monkeypatch.setattr(authorizer.Authorizer, "_runs_command", unread)
    monkeypatch.setattr(authorizer.Authorizer, "_not_run", lambda self, title, reading, why: self._undone.append(
        authorizer._Undone(title, frozenset(), 0, frozenset(), False)) or why)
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
    assert desktop.codes[1:] == [desktop.codes[0],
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
    desktop = Shop(*SAVE)
    header = """Window 0, App: "Google Chrome" (window scope); computer.app('application:1').read(window=0)."""
    original = desktop._answer
    reply = f"INSTANT_APP Google chrome window=0\n{header}\nReported input window: unknown\nTree: full\n0 window Shop - Google Chrome\n4 button Save"
    desktop._answer = lambda code: reply if code == desktop.codes[0] else original(code)
    front = Target("chrome", 7, "Shop - Google Chrome", program="Google-chrome")
    assert (await said("click save", desktop, front=lambda: front))[0] == "Pressed “Save”."
    assert desktop.codes[1] == 'computer.app("Google chrome").element(4).read()' and desktop.codes[2] == desktop.codes[0]
    assert all(code.startswith('computer.app("Google chrome").element(4).') for code in desktop.codes[3:]) and desktop.pressed == [4]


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


@pytest.mark.parametrize("platform, target, asked, count", (
    ("darwin", Target("Notes", 7, "A", visible_count=2), "Notes", "2"), ("win32", Target("Notes", 7, "A", visible_count=2, program="notepad"), "notepad", "None"),
))
def test_the_window_is_looked_for_as_each_system_lists_it(platform, target, asked, count):
    code = plan("click save", target=target, scope=EveryApp(), platform=platform).code
    assert f'computer.list_windows(app_name="{asked}")' in code and f"expected_count = {count}\n" in code


@pytest.mark.parametrize("target", (Target("chrome", 9, None, program="Google-chrome"), Target("chrome", 9, "A"), Target("chrome", 9, " ", program="Google-chrome")))
def test_linux_needs_the_class_and_the_title_of_the_window_to_look_at(target):
    assert plan("click save", target=target, scope=EveryApp(), platform="linux") is None


@pytest.mark.asyncio
async def test_failed_window_read_does_not_claim_a_possible_click():
    desktop = Shop(*SAVE)

    async def broken_read(title: str, code: str) -> Mapping[str, object]:
        raise ConnectionError("desktop disconnected")

    desktop.call = broken_read
    summary, _, model = await said("click save", desktop)
    assert not desktop.pressed and not model and "could not finish" in summary


@pytest.mark.asyncio
@pytest.mark.parametrize("line", ["4 link Save, Secondary Actions: open", "4 link (selected) Save, Secondary Actions: jump"])
async def test_changed_link_action_or_selection_stops_the_click(line: str):
    desktop = Shop("4 link Save, Secondary Actions: jump", then={2: (line,)})
    summary, _, model = await said("click save", desktop)
    assert not desktop.pressed and not model and "changed" in summary


@pytest.mark.parametrize("target", [Target("Shop", 7, "X", small_window=9), Target("Shop", 7, "X", small_window=0)])
def test_dialog_in_front_of_the_selected_window_requires_a_new_plan(target):
    assert plan("click save", target=target, scope=EveryApp(), platform="darwin") is None


@pytest.mark.parametrize("titles,expected", [(("Shop",), [1]), (("Other", "Shop"), [2]), (("Shop", "Shop"), [])])
@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_lookup_reads_just_the_tree_of_the_named_window(titles, expected, platform):
    reads, lists = [], []

    def catalogue(app_name):
        lists.append(app_name)
        return listed(*titles)

    app = SimpleNamespace(read=lambda **kwargs: reads.append(kwargs))
    computer = SimpleNamespace(app=lambda number: app, list_windows=catalogue)
    target = Target("Shop", 7, "Shop", visible_count=len(titles))
    exec(plan("click save", target=target, scope=EveryApp(), platform=platform).code, {"computer": computer})
    assert reads == [dict(view="tree", window=ref, full=True) for ref in expected]
    assert lists == ["Shop"]


def test_private_dialog_and_untitled_window_are_not_guessed():
    app = SimpleNamespace(read=lambda **kwargs: pytest.fail("unidentified window"))
    computer = SimpleNamespace(app=lambda number: app, list_windows=lambda app_name: listed(None, "Shop"))
    target = Target("Shop", 7, visible_count=1)
    exec(plan("click save", target=target, scope=EveryApp(), platform="darwin").code, {"computer": computer})


def test_named_command_requires_a_parsed_name():
    request = Intent(commands.AIMED["press"])
    assert build_step(request, target=FRONT, scope=EveryApp(), platform="darwin") is None


@pytest.mark.parametrize("target", [Target("  ", 7), Target("Shop", "")])
def test_named_read_needs_the_app_and_window(target):
    assert plan("click save", target=target, scope=EveryApp(), platform="darwin") is None


@pytest.mark.asyncio
async def test_named_click_cannot_supply_a_cached_window():
    class BindingInPage(Shop):
        def _answer(self, code: str) -> str:
            result = super()._answer(code)
            if result == MARKER_SENT:
                return result + "\nINSTANT_BINDING app_id=5 window_ref=4"
            return result

    desktop = BindingInPage(*SAVE)
    assert await said("click save", desktop) == ("Pressed “Save”.", [], [])
    assert desktop.pressed == [4]


@pytest.mark.parametrize("platform, attempts", [("darwin", 2), ("win32", 1)])
def test_fresh_window_keeps_the_platforms_retry_limit(platform, attempts, monkeypatch):
    monkeypatch.setattr("openskydive_bridge.driver_patches.offers_real_keys", lambda: True)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    window = Refusing(UNSENT)
    target = Target("Google Chrome", 7, "Shop", visible_count=1)
    computer = SimpleNamespace(app=lambda number: window, list_windows=lambda app_name: listed("Shop"))
    step = plan("zoom in", target=target, scope=EveryApp(), platform=platform)
    if attempts == 1:
        with pytest.raises(RuntimeError, match="Effect: none"):
            exec(step.code, {"computer": computer})
    else:
        exec(step.code, {"computer": computer})
    assert (window.tried, window.sent) == (attempts, attempts - 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("role,short,whole", [("link", "Star", "Starlink"), ("tab", "New", "Newtab"), ("button", "Push", "Pushbutton")])
async def test_kind_suffix_cannot_shorten_a_word(role, short, whole):
    desktop = Shop(f"4 {role} {short}")
    summary, _, model = await said("click " + whole, desktop)
    assert not desktop.pressed and model and summary == "Planner handled it."
    correct = Shop(f"4 {role} {whole}")
    await said("click " + whole, correct)
    assert correct.pressed == [4]


@pytest.mark.asyncio
async def test_switch_during_reread_prevents_input():
    desktop = Shop(*SAVE)
    front = lambda: FRONT if len(desktop.codes) < 2 else Target("Shop", 8, "Shop", visible_count=1)
    summary, _, model = await said("click save", desktop, front=front)
    assert summary.startswith("Not run: the target window changed") and not desktop.pressed and not model


@pytest.mark.asyncio
async def test_private_mode_during_control_read_stops_the_click():
    events: list[Event] = []
    desktop = Shop(*SAVE)
    session = Session(RecordingPlanner(), lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(),
                      instant=True, instant_target=lambda: FRONT)
    call = desktop.call

    async def turn_private(title: str, code: str) -> Mapping[str, object]:
        if len(desktop.codes) == 1 and code == desktop.codes[0]:
            await session.handle(Command("private_mode", {"on": True}))
        return await call(title, code)

    desktop.call = turn_private
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t", "text": "click save", "mode": "act"}))
    end = await _wait_for(events, "done", "failed")
    await session.close()
    assert not desktop.pressed and "Private mode" in end.fields["summary"]


@pytest.mark.asyncio
async def test_terminal_opened_while_confirming_stops_the_click():
    desktop = Shop(*SAVE)

    def read() -> Apps:
        if len(desktop.codes) < 2:
            return Apps(others=frozenset({"shop"}))
        return Apps(front=Kind.COMMANDS, commands=frozenset({"shop"}), open=True)

    summary, _, model = await said("click delete draft", desktop, allow=True, reader=read)
    assert not desktop.pressed and not model and summary.startswith("Not run")


@pytest.mark.parametrize("platform", sorted(VERIFIED_PLATFORMS))
def test_a_refused_control_lookup_stays_with_the_planner(platform: str) -> None:
    class Blocked(EveryApp):
        def refusal(self, code: str) -> str:
            return "window access suspended"

    assert plan("click save", target=CHROME, scope=Blocked(), platform=platform) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["darwin", "win32"])
@pytest.mark.parametrize("words, row", [
    ("press Shift Tab", "4 tab Shift"), ("press Shift Tab", "4 button Shift Tab"),
    ("tap ctrl tab", "4 tab item Ctrl"), ("press Ctrl Shift Tab", "4 tab Ctrl Shift"),
    ("press Option Tab", "4 tab Option"), ("press Meta Tab", "4 tab Meta"),
])
async def test_tab_key_chords_never_click_a_control(monkeypatch, platform: str, words: str, row: str) -> None:
    monkeypatch.setattr(session_mod, "PLATFORM", platform)
    desktop = Shop(row)
    summary, _, model = await said(words, desktop)
    assert desktop.pressed == [] and summary == "Planner handled it." and len(model) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("words, row", [
    ("click Shift Tab", "4 tab Shift"), ("press Shift Tab button", "4 button Shift Tab"),
    ("press settings tab", "4 tab Settings"), ("单击Shift标签页", "4 tab Shift"),
])
async def test_explicit_control_names_still_click(words: str, row: str) -> None:
    desktop = Shop(row)
    await said(words, desktop)
    assert desktop.pressed == [4]


@pytest.mark.asyncio
@pytest.mark.parametrize("verb", ["press", "tap"])
@pytest.mark.parametrize("chord", [
    "Ctrl+ArrowLeft", "Ctrl+ArrowRight", "Shift+ArrowUp", "Shift+ArrowDown",
    "Shift+PgUp", "Ctrl+PgDn", "Ctrl+PgDown", "Ctrl+Page_Up", "Ctrl+Page_Down",
    "Ctrl+Ins", "Apps", "ContextMenu", "Ctrl+Minus", "Ctrl+Plus", "Ctrl+Equal", "Ctrl+Equals",
])
async def test_key_alias_never_clicks_a_matching_button(monkeypatch, verb: str, chord: str) -> None:
    monkeypatch.setattr(session_mod, "PLATFORM", "win32")
    desktop = Shop(f"4 button {chord}")
    _, _, model = await said(f"{verb} {chord}", desktop)
    assert not desktop.pressed and len(model) == 1
    await said(f"click {chord}", desktop)
    assert desktop.pressed == [4]


@pytest.mark.asyncio
async def test_startup_error_reaches_the_person_before_control_lookup(caplog: pytest.LogCaptureFixture) -> None:
    class Offline(Shop):
        @asynccontextmanager
        async def turn(self) -> AsyncIterator[None]:
            if not self.codes:
                raise AgentFailed(NOT_INSTALLED)
            yield

    desktop = Offline(*SAVE)
    reason, questions, model = await said("click Save", desktop)
    assert reason == NOT_INSTALLED
    assert "Agent failed: AgentFailed" in caplog.messages
    assert not questions and not model and not desktop.codes


@pytest.mark.asyncio
@pytest.mark.parametrize("target, swap, pressed", [("Save", False, [4]), ("Publish", False, []), ("Other", False, []), ("Save", True, [])])
async def test_linux_names_come_from_the_scoped_read(monkeypatch: pytest.MonkeyPatch, target: str, swap: bool, pressed: list[int]) -> None:
    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    note = "Window 1 tree partial: Only the parent of the requested node was not read."
    intro = f"Tree: full\nWindow 1: (current); window=1\n3 button Other\n{note}\nINSTANT_APP Google Chrome window=1\n"
    header = """Window 1, App: "Google Chrome" (window scope); computer.app('application:1').read(window=1)."""
    desktop = Shop("3 button Other", "4 button Save", before="")
    original = desktop._answer
    reply = f"{intro}{header}\nReported input window: unknown\nTree: full\n0 window Shop - Google Chrome\n4 button Save\n{note}"

    def answer(code: str) -> str:
        if code != desktop.codes[0]:
            return original(code)
        if swap and desktop.codes.count(code) == 2:
            return reply.replace("application:1", "application:2")
        return reply

    desktop._answer = answer
    front = Target("chrome", 7, "Shop - Google Chrome", program="Google-chrome")
    await said("click " + target, desktop, front=lambda: front)
    assert desktop.pressed == pressed

@pytest.mark.asyncio
@pytest.mark.parametrize("directory, ref, title, focus, expect", [
    ("Other", 0, "Shop", "0", []),
    ("Shop", 1, "Shop", "unknown", []),
    ("Shop", 0, "Other", "0", []),
    ("Shop", 0, "Shop", "1", []),
    ("Shop", 0, "Shop", "outside this observation", []),
    ("Shop", 0, "Shop", "0", [4]),
    ("Shop", 0, "Shop", "unknown", [4]),
])
async def test_linux_displayed_directory_never_supplies_the_click(monkeypatch, directory, ref, title, focus, expect):
    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    desktop = Shop(*SAVE)
    front = Target("chrome", 7, "Shop", program="Google-chrome")
    original = desktop._answer

    def answer(code: str) -> str:
        if code != desktop.codes[0]:
            return original(code)
        printed = []

        def read(**options: object) -> SimpleNamespace:
            if "window" not in options:
                observation = tree_of([directory]) + "\nTree: full\n0 window " + directory + "\n3 button Save"
            else:
                heading = f"""Window {ref}, App: "Google-chrome" (window scope); computer.app('application:1').read(window={ref})."""
                observation = f"{heading}\nReported input window: {focus}\nTree: full\n0 window {title}\n4 button Save"
            printed.append(observation)
            return SimpleNamespace(text=observation)

        computer = SimpleNamespace(app=lambda _: SimpleNamespace(read=read))
        exec(code, {"computer": computer, "print": printed.append})
        return "\n".join(printed)

    desktop._answer = answer
    await said("click save", desktop, front=lambda: front)
    assert desktop.pressed == expect


@pytest.mark.asyncio
@pytest.mark.parametrize("verb", ["click", "tap", "press"])
async def test_an_article_can_be_part_of_a_button_label(verb: str) -> None:
    words = f"{verb} the guardian button"
    ambiguous = Shop("3 button Guardian", "4 button The Guardian")
    assert (await said(words, ambiguous))[2] and not ambiguous.pressed
    literal = Shop("4 button The Guardian")
    assert not (await said(words, literal))[2] and literal.pressed == [4]


NOTE = "Window 1 tree partial: Only the parent of the requested node was not read."
ROW = "4 button Count up | 5 button Save"


class LinuxShop(Shop):
    """A Linux window as its driver tells it: whole, and with a note that what is above the window was not read."""

    def __init__(self, alone: str) -> None:
        super().__init__(ROW)
        self._alone = alone

    def _answer(self, code: str) -> str:
        if "list_apps" in code or ".element(" in code and ".read()" not in code:
            return super()._answer(code)
        if code.endswith(".element(5).read()"):
            return f"Element 5:\nTree: full\n{self._alone}"
        header = """Window 1, App: "Google Chrome" (window scope); computer.app('application:1').read(window=1)."""
        return (f"INSTANT_APP Google Chrome window=1\n{header}\nReported input window: unknown\nTree: full\n"
                f"0 window Shop - Google Chrome\n{ROW}\n{NOTE}")


async def said_on_linux(monkeypatch: pytest.MonkeyPatch, desktop: Shop, step: str, allow: bool | None = None) -> tuple[str, list[str], list[str], list[str]]:
    """As ``said``, with a model that is asked whether a step may delete for good or pay, and what it was asked."""
    asked: list[str] = []

    async def judge(self: RecordingPlanner, question: str) -> str:
        asked.append(question)
        return "might" if question.startswith("An assistant works on") else json.dumps({"step": step})

    monkeypatch.setattr(RecordingPlanner, "judge", judge, raising=False)
    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    front = Target("chrome", 7, "Shop - Google Chrome", program="Google-chrome")
    return *await said("click save", desktop, front=lambda: front, allow=allow), asked[1:]


@pytest.mark.asyncio
async def test_on_linux_a_control_that_is_not_first_on_its_row_needs_no_question(monkeypatch: pytest.MonkeyPatch) -> None:
    desktop = LinuxShop("5 button Save")
    summary, questions, planned, judged = await said_on_linux(monkeypatch, desktop, "no")
    assert (summary, questions, planned, desktop.pressed) == ("Pressed “Save”.", [], [], [5])
    assert len(judged) == 1 and "element 5: button Save" in judged[0]


@pytest.mark.asyncio
async def test_on_linux_a_control_that_may_delete_is_still_asked_about(monkeypatch: pytest.MonkeyPatch) -> None:
    desktop = LinuxShop("5 button Save")
    summary, questions, _, _ = await said_on_linux(monkeypatch, desktop, "deletes_for_good", allow=False)
    assert (summary, questions, desktop.pressed) == ("Skipped: Press “Save”.", ["Press “Save”?"], [])


@pytest.mark.asyncio
@pytest.mark.parametrize("alone", ("5 button Send", "5 link Save", "ComputerUseError: stale_target"))
async def test_on_linux_a_control_that_reads_otherwise_alone_is_for_the_model(monkeypatch: pytest.MonkeyPatch, alone: str) -> None:
    desktop = LinuxShop(alone)
    _, questions, planned, judged = await said_on_linux(monkeypatch, desktop, "no")
    assert (questions, desktop.pressed, judged) == ([], [], []) and len(planned) == 1


@pytest.mark.asyncio
async def test_a_preview_on_linux_reads_no_element_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    desktop = LinuxShop("5 button Save")
    front = Target("chrome", 7, "Shop - Google Chrome", program="Google-chrome")
    await said("click save", desktop, mode="dry", front=lambda: front)
    assert not [code for code in desktop.codes if ".element(" in code]
