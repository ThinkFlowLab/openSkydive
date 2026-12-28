"""Copy, paste, undo, save and a new line in an app that is no browser: where the keys go, and what is left to the model."""

import asyncio
import re
import time
from collections.abc import Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest

import openskydive_bridge.session as session_mod
from openskydive_bridge import aimed_agent, authorizer, code_check, commands, driver_patches, foreground, text_agent
from openskydive_bridge.code_loop import Cut, Worker
from openskydive_bridge.commands.shortcut import Shortcut
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.instant_agent import ENDED_APP
from openskydive_bridge.instant import MARKER_SENT, Target, match, plan
from openskydive_bridge.plan_steps import TooMuch
from openskydive_bridge.runs_commands import UNREAD, Apps, CommandInput, Kind
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.text_agent import takes_keys
from openskydive_bridge.undo_log import Field, UndoLog
from tests.test_instant import RecordingPlanner, _auto_ack_keys, _wait_for
from openskydive_bridge.driver import Driving
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.session import Session

HEAD = 'Window 0: "Letter", App: "TextEdit"; computer.app(\'instance:A:1\').read(window=0).\nTree: full\n0 standard window Letter\n'
AREA = "3 text area (text-input, reports focus) Value: Dear Ann"
SOME = f"{AREA}, Selected text: Ann"
FIELD = "4 text field (text-input, reports focus) Find"
SECRET = "5 secure text field (text-input) Code"
TEXTEDIT = Target("TextEdit", 7, "Letter", visible_count=1)
KNOWN = Apps(others=frozenset({"textedit", "slack"}), editors=frozenset({"textedit"}), front_names=frozenset({"textedit"}))
SIX = {"copy that": "cmd+c", "cut this": "cmd+x", "paste": "cmd+v", "select all": "cmd+a", "undo": "cmd+z", "redo": "cmd+shift+z"}
HANDED = "Planner handled it."


def tree(*lines: str) -> str:
    return HEAD + "".join(f"\t{line}\n" for line in lines)


REAL_TEXTEDIT = """Window 0, App: "TextEdit" (window scope); computer.app('instance:83AA4041:0').read(window=0).
Tree: full
AX: collected; Image: not requested.
Reported AX focus in window 0 at capture: element 2.
0 standard window warm-up.txt, Document: file:///private/var/warm-up.txt, Actions: "AXRaise"
\tRegion: 1 scroll area (focusable) Secondary Actions: "AXScrollDownByPage" ("scroll down by a page"), 2 more actions (details: element 1)
\t\t2 text entry area (text-input, reports focus) Value: one, Actions: "AXShowMenu"
\t5 close button
Selection [2]: [0,0) UTF-16
"""


class Editor:
    """A desktop with one window of an editor. ``then`` changes its lines after so many calls."""

    def __init__(self, *lines: str, then: Mapping[int, tuple[str, ...]] | None = None, refuses: str = "", head_later: str = HEAD) -> None:
        self._lines, self._then, self._refuses, self._head_later = lines or (SOME,), then or {}, refuses, head_later
        self.codes: list[str] = []
        self.pressed: list[tuple[str, str]] = []
        self.allowed: list[Mapping[str, object]] = []

    @asynccontextmanager
    async def turn(self):
        yield

    async def call(self, title: str, code: str, **allowed: object) -> Mapping[str, object]:
        self.codes.append(code)
        self._lines = self._then.get(len(self.codes), self._lines)
        if press := re.search(r"computer\.app\(([^()]+)\)\.press_key\('([^']+)', window=0", code):
            self.allowed.append(allowed)
            if self._refuses:
                return {"content": [{"type": "text", "text": self._refuses}], "isError": True}
            self.pressed.append((press[1], press[2]))
            return {"content": [{"type": "text", "text": MARKER_SENT}], "isError": False}
        shown = tree(*self._lines).replace(HEAD, HEAD if len(self.codes) == 1 else self._head_later)
        return {"content": [{"type": "text", "text": shown}], "isError": False}

    async def reset(self) -> None:
        pass

    async def close(self) -> None:
        pass


@pytest.fixture(autouse=True)
def _on_a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


async def said(words: str, desktop: Editor, *, target: Target = TEXTEDIT, apps: Apps | None = KNOWN, mode: str = "act", allow: bool | None = None,
               confirm: bool = False, typed: Field | None = None, before: str = "") -> tuple[str, list[str], list[str]]:
    """What the bar says at the end, the questions, and what reached the model."""
    events: list[Event] = []
    planner = RecordingPlanner()
    session = Session(planner, lambda _: None, confirm=confirm, driving=Driving(desktop, lambda _: None), scope=EveryApp(),
                      instant=True, instant_target=lambda: target, runs_commands=None if apps is None else lambda: apps)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    if typed is not None:
        session._undo.add(typed)
    if before:
        await session.handle(Command("start", {"task": "first", "text": before, "mode": mode}))
        await _wait_for(events, "done", "failed")
        events.clear()
    await session.handle(Command("start", {"task": "t", "text": words, "mode": mode}))
    if allow is not None:
        question = await _wait_for(events, "confirm")
        assert desktop.pressed == []
        await session.handle(Command("answer", {"id": question.fields["id"], "allow": allow}))
    end = await _wait_for(events, "done", "failed")
    await session.close()
    return (end.fields.get("summary") or end.fields.get("reason"),
            [event.fields["question"] for event in events if event.type == "confirm"], planner.queries)


@pytest.mark.asyncio
@pytest.mark.parametrize("words, chord", SIX.items())
async def test_a_text_command_is_one_shortcut_for_the_window_in_front(words, chord):
    desktop = Editor()
    assert await said(words, desktop) == ("Shortcut sent.", [], [])
    assert desktop.pressed == [("'instance:A:1'", chord)]


@pytest.mark.asyncio
@pytest.mark.parametrize("words, chord, summary", (("复制", "cmd+c", "已发送快捷键。"), ("换行", "Return", "已发送快捷键。")))
async def test_a_request_in_chinese_is_answered_in_chinese(words, chord, summary):
    desktop = Editor()
    assert await said(words, desktop) == (summary, [], [])
    assert desktop.pressed == [("'instance:A:1'", chord)]


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", (False, True))
@pytest.mark.parametrize("allow, summary, pressed", ((True, "Shortcut sent.", ["cmd+s"]), (False, "Skipped: Save this file in TextEdit: “Letter”.", [])))
async def test_saving_asks_first_in_both_modes(confirm, allow, summary, pressed):
    desktop = Editor()
    assert await said("save", desktop, allow=allow, confirm=confirm) == (summary, ["Save this file in TextEdit: “Letter”?"], [])
    assert [chord for _, chord in desktop.pressed] == pressed


@pytest.mark.parametrize("title, words, question", (
    (None, "save", "Save this file in TextEdit"), (None, "保存", "保存此文件（TextEdit）"), ("Letter", "保存", "保存此文件（TextEdit：“Letter”）"),
    ("one\ntwo\u202e three\t\u200b", "save", "Save this file in TextEdit: “one two three”"), ("x" * 3000, "save", f"Save this file in TextEdit: “{'x' * 59}…”"),
    ("y" * 60, "save", f"Save this file in TextEdit: “{'y' * 60}”"), ("\n\u202e", "save", "Save this file in TextEdit"),
))
def test_the_question_before_a_save_names_what_is_known(title, words, question):
    assert plan(words, target=replace(TEXTEDIT, title=title), scope=EveryApp(), platform="darwin").title == question


@pytest.mark.parametrize("words, action", (
    ("save", "save"), ("save it", "save"), ("save the file", "save"), ("please save my changes", "save"), ("保存", "save"), ("保存一下", "save"),
    ("保存文件", "save"), ("保存这个文档", "save"), ("new line", "new_line"), ("start a new line", "new_line"), ("换行", "new_line"), ("另起一行", "new_line"),
    ("save as", None), ("save it as a PDF", None), ("save the file to my desktop", None), ("don't save", None), ("save and close", None),
    ("save?", None), ("不要保存", None), ("保存到桌面", None), ("保存并关闭", None), ("new line item", None), ("换行吗", None), ("new lines", None),
))
def test_only_the_whole_sentence_saves_or_begins_a_line(words, action):
    intent = match(words)
    assert (intent and intent.action) == action


@pytest.mark.parametrize("words", ("save", "new line"))
@pytest.mark.parametrize("platform", ("darwin", "win32", "linux"))
def test_a_browser_saves_no_file_and_may_send_on_enter(words, platform, monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_real_keys", lambda: True)
    monkeypatch.setattr(driver_patches, "offers_app_shortcuts", lambda: True)
    chrome = Target("Google Chrome", 7, "Docs - Google Chrome", visible_count=1, program="chrome")
    assert plan(words, target=chrome, scope=EveryApp(), platform=platform) is None
    assert "press_key" in plan("copy that", target=chrome, scope=EveryApp(), platform=platform).code


@pytest.mark.parametrize("words", (*SIX, "save", "new line"))
@pytest.mark.parametrize("platform", ("darwin", "win32", "linux"))
def test_it_begins_with_a_look_at_that_window(words, platform, monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_app_shortcuts", lambda: True)
    step = plan(words, target=Target("notes", 7, "Letter", program="notes", visible_count=1), scope=EveryApp(), platform=platform)
    assert step is not None and "read(view='tree', window=" in step.code and "press_key" not in step.code
    assert not takes_over_input(step.code) and not keys_to_front(step.code) and code_check.check(step.code) is None
    if platform != "linux":  # how many windows are on screen is known on a Mac only, and only a certain window will do
        assert ("expected_count = 1\n" in step.code) is (platform == "darwin") and "elif expected_count in (len(candidates),):" in step.code


@pytest.mark.parametrize("platform, revision, offered", (("win32", 5, True), ("win32", 4, False), ("darwin", 5, False)))
def test_the_driver_sends_an_approved_shortcut_from_its_fifth_revision_on(platform, revision, offered, monkeypatch):
    monkeypatch.setattr(driver_patches.sys, "platform", platform)
    monkeypatch.setattr(driver_patches, "_offers", lambda marker, wanted: marker == "session/real_keys.py" and wanted <= revision)
    assert driver_patches.offers_app_shortcuts() is offered


@pytest.mark.asyncio
@pytest.mark.parametrize("paused, seen", ((True, "Letter"), (False, "")))
async def test_a_look_is_repeated_after_a_pause_and_not_when_it_took_too_long(paused, seen, monkeypatch):
    came: list[Cut | dict[str, object]] = [Cut("cut"), {"content": [{"type": "text", "text": "Letter"}]}]
    allowed = SimpleNamespace(holds=0, held=lambda: False, may_look=lambda code: asyncio.sleep(0))

    async def limited(*_: object, **__: object) -> Cut | dict[str, object]:
        allowed.holds += paused
        return came.pop(0)

    monkeypatch.setattr(aimed_agent, "limited", limited)
    assert await aimed_agent.look(Editor(), Worker(), allowed, "read") == seen


def test_a_window_without_a_name_on_linux_is_for_the_model():
    assert plan("copy that", target=Target("mousepad", 7, None, program="Mousepad"), scope=EveryApp(), platform="linux") is None


@pytest.mark.parametrize("words, target, scope, starts", (
    ("copy that", TEXTEDIT, EveryApp(), True), ("copy that", TEXTEDIT, OneApp("TextEdit"), False),
    ("copy that", Target("openSkydive", 7, "Settings"), EveryApp(), False), ("copy that", None, EveryApp(), False),
    ("zoom in", TEXTEDIT, EveryApp(), False), ("scroll down", TEXTEDIT, EveryApp(), False),
))
def test_which_windows_take_the_text_commands(words, target, scope, starts):
    assert (plan(words, target=target, scope=scope, platform="darwin") is not None) is starts


@pytest.mark.parametrize("offered, background, starts", ((True, "", True), (False, "", False), (True, "1", False)))
def test_a_windows_program_needs_a_driver_that_sends_it_an_approved_shortcut(offered, background, starts, monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_app_shortcuts", lambda: offered)
    monkeypatch.setenv("OPENSKYDIVE_BACKGROUND_INPUT", background)
    notepad = Target("Notepad", 7, "Letter - Notepad", program="Notepad")
    assert (plan("copy that", target=notepad, scope=EveryApp(), platform="win32") is not None) is starts


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ("copy that", "new line"))
@pytest.mark.parametrize("apps", (
    replace(KNOWN, commands=frozenset({"textedit"})), replace(KNOWN, hosts=frozenset({"textedit"})), replace(KNOWN, launchers=frozenset({"textedit"})),
    replace(KNOWN, files=frozenset({"textedit"})), replace(KNOWN, not_text=frozenset({"textedit"})), replace(KNOWN, front=Kind.COMMANDS),
    replace(KNOWN, front=Kind.HOST), replace(KNOWN, others=frozenset()), UNREAD, None,
))
async def test_a_terminal_and_an_app_that_is_not_known_are_for_the_model(words, apps):
    desktop = Editor()
    summary, asked, model = await said(words, desktop, apps=apps)
    assert (summary, asked, len(model), desktop.pressed) == (HANDED, [], 1, []) and words in model[0]


@pytest.mark.asyncio
async def test_an_app_that_cannot_be_told_in_time_is_for_the_model(monkeypatch):
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.02)
    monkeypatch.setattr(CommandInput, "takes_text", lambda self, *called, begins_lines: time.sleep(0.2) or True)
    desktop = Editor()
    assert (await said("copy that", desktop))[0] == HANDED and desktop.pressed == []


@pytest.mark.asyncio
@pytest.mark.parametrize("unseen", (False, True))
async def test_the_read_after_the_keys_is_left_out_where_the_driver_can(unseen, monkeypatch):
    monkeypatch.setattr(text_agent, "supports_press_key_observe_none", lambda: unseen)
    desktop = Editor()
    assert (await said("copy that", desktop))[0] == "Shortcut sent."
    assert ('observe="none"' in desktop.codes[-1]) is unseen


@pytest.mark.asyncio
async def test_another_title_right_before_the_keys_is_another_text():
    desktop = Editor(then={2: (AREA, "")}, head_later=HEAD.replace('"Letter"', '"Other"'))
    summary, _, model = await said("paste", desktop)
    assert (summary, len(model), desktop.pressed) == (HANDED, 1, [])


@pytest.mark.asyncio
async def test_a_terminal_that_opens_while_the_question_waits_gets_no_key():
    states = [KNOWN, replace(KNOWN, front=Kind.COMMANDS)]
    apps = CommandInput(lambda: states.pop(0) if len(states) > 1 else states[0], str, lambda number: [])
    assert apps.takes_text("TextEdit", begins_lines=False) and not apps.takes_text("TextEdit", begins_lines=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("words, lines", (
    ("copy that", (AREA, SECRET)), ("paste", (SECRET,)), ("new line", (FIELD,)), ("new line", ("3 text area (text-input) Value: x",)),
    ("new line", (AREA, SECRET)),
))
async def test_a_password_and_a_field_of_one_line_are_for_the_model(words, lines):
    desktop = Editor(*lines)
    summary, asked, model = await said(words, desktop)
    assert (summary, asked, len(model), desktop.pressed) == (HANDED, [], 1, [])


@pytest.mark.asyncio
async def test_a_new_line_is_for_known_editors_only():
    desktop = Editor()
    slack, in_front = replace(TEXTEDIT, app="Slack"), replace(KNOWN, front_names=frozenset({"slack"}))
    assert (await said("new line", desktop, target=slack, apps=in_front))[0] == HANDED and desktop.pressed == []
    assert (await said("copy that", desktop, target=slack, apps=in_front))[0] == "Shortcut sent."


@pytest.mark.asyncio
@pytest.mark.parametrize("front, known, runs", (("slack", True, False), ("textedit", True, True), ("slack", False, True)))
async def test_no_key_goes_to_an_app_that_another_reading_does_not_see_in_front(front, known, runs):
    """``known``: with the bar itself in front, nothing tells which app is behind it."""
    desktop = Editor()
    summary, *_ = await said("paste", desktop, apps=replace(KNOWN, front_names=frozenset({front}), front_known=known))
    assert (summary == "Shortcut sent.", bool(desktop.pressed)) == (runs, runs)


@pytest.mark.asyncio
async def test_a_password_field_that_comes_up_before_the_keys_go_stops_them():
    desktop = Editor(AREA, then={2: (AREA, SECRET)})
    summary, _, model = await said("paste", desktop)
    assert (summary, len(model), desktop.pressed) == (HANDED, 1, [])


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, summary", (("dry", "Dry run: Copy the selection (nothing clicked or pressed)."), ("guide", "Press Cmd+C to copy the selection.")))
async def test_dry_run_and_guide_press_nothing(mode, summary):
    desktop = Editor()
    said_, asked, model = await said("copy that", desktop, mode=mode)
    assert (asked, model, desktop.pressed) == ([], [], []) and said_ == summary


@pytest.mark.asyncio
@pytest.mark.parametrize("error, handed_over", (("the shortcut was not sent\nEffect: none", True), ("lost the window\nEffect: possible", False)))
async def test_the_model_gets_it_only_when_nothing_was_sent(error, handed_over):
    desktop = Editor(refuses=error)
    summary, _, model = await said("copy that", desktop)
    assert (len(model), summary == HANDED) == (int(handed_over), handed_over)


NAME = Field("Mail", ("text field To",), None, "", "Ann", (1, 4))


@pytest.mark.asyncio
@pytest.mark.parametrize("first, pressed", (
    (("paste",), ["cmd+v", "cmd+z"]), (("cut that", "undo"), ["cmd+x", "cmd+z", "cmd+z"]), (("new line",), ["Return", "cmd+z"]), ((), []), (("copy that", "select all"), ["cmd+c", "cmd+a"]),
))
async def test_a_text_command_that_changes_a_text_ends_the_undo_of_what_the_agent_typed(first, pressed):
    desktop, events = Editor(), []
    session = Session(RecordingPlanner(), lambda _: None, driving=Driving(desktop, lambda _: None), scope=EveryApp(), instant=True,
                      instant_target=lambda: TEXTEDIT, runs_commands=lambda: KNOWN)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    session._undo.add(NAME)
    for number, words in enumerate((*first, "undo")):
        events.clear()
        await session.handle(Command("follow_up" if number else "start", {"task": "t", "text": words, "mode": "act"}))
        ended = await _wait_for(events, "done", "failed")
    await session.close()
    assert [chord for _, chord in desktop.pressed] == pressed
    assert (ended.fields.get("summary") == "Shortcut sent.") is (pressed[-1:] == ["cmd+z"])


@pytest.mark.asyncio
@pytest.mark.parametrize("target, summary, pressed", ((TEXTEDIT, "Shortcut sent.", ["cmd+z"]), (None, "There is nothing more to put back.", [])))
async def test_an_undo_with_nothing_left_is_for_the_app_in_front(target, summary, pressed):
    desktop, events = Editor(), []
    session = Session(RecordingPlanner(), lambda _: None, driving=Driving(desktop, lambda _: None), scope=EveryApp(), instant=True,
                      instant_target=lambda: target, runs_commands=lambda: KNOWN)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    session._undo.answered()
    await session.handle(Command("follow_up", {"task": "t", "text": "undo", "mode": "act"}))
    assert (await _wait_for(events, "done", "failed")).fields["summary"] == summary
    await session.close()
    assert [chord for _, chord in desktop.pressed] == pressed


@pytest.mark.parametrize("fields, unkept, undone, spent", (((), (), True, True), ((NAME,), (), True, False), ((), ("a field",), True, False), ((), (), False, False)))
def test_an_undo_is_spent_when_it_ran_and_left_nothing_to_try_again(fields, unkept, undone, spent):
    log = UndoLog()
    log.fields, log.not_kept, log.undone = list(fields), list(unkept), undone
    assert log.spent is spent
    log.unfound = frozenset({NAME.key})  # and so is one whose fields are gone
    assert log.spent is (undone and not unkept)


@pytest.mark.asyncio
async def test_what_the_agent_typed_is_put_back_before_the_apps_own_undo():
    desktop = Editor()
    typed = Field("TextEdit", ("text area",), "Letter", "Dear Bob", "Dear Ann", (0, 3))
    summary, _, model = await said("undo", desktop, typed=typed)
    assert desktop.pressed == [] and summary not in ("Shortcut sent.", HANDED) and model == []


LIST = "3 list (focusable, reports focus) letter.txt"
MOUSEPAD = tree("2 scroll area (focusable)", "\t3 text field (text-input, reports focus) Value: one")
EDITS = ("cut", "paste", "undo", "redo", "save", "new_line")


@pytest.mark.parametrize("shown, runs", (
    (tree(AREA), {*EDITS, "select_all"}), (tree(AREA + ", Selected text: Ann"), {*EDITS, "select_all", "copy"}),
    (tree(AREA + ', Selected text: ""'), {*EDITS, "select_all"}), (REAL_TEXTEDIT, {*EDITS, "select_all"}),
    (REAL_TEXTEDIT.replace("[0,0)", "[0,3)"), {*EDITS, "select_all", "copy"}), (REAL_TEXTEDIT.replace("[2]: [0,0)", "[21]: [0,3)"), {*EDITS, "select_all"}),
    (MOUSEPAD, {*EDITS, "select_all"}), (MOUSEPAD + "Text selection [3] (complete; 0 ranges): none\n", {*EDITS, "select_all"}),
    (MOUSEPAD + "Text selection [3] (complete): [0, 3) provider; not collapsed; range text not reported\n", {*EDITS, "select_all", "copy"}),
    (tree("3 document (text-input, reports focus) Text Editor") + "Text selection [3] (complete; 1/1 ranges): position unknown; UTF-16; not collapsed; \n",
     {*EDITS, "select_all", "copy"}),
    (tree("3 文本输入区 (text-input, reports focus)"), {*EDITS, "select_all"}),
    (tree("3 document (read-only, reports focus) Report"), {"select_all"}),  # it can be read, and not changed
    (tree("3 document (reports focus) Report, Selected text: a line"), {"select_all", "copy"}),
    (tree(FIELD), {"cut", "paste", "undo", "redo", "save", "select_all"}),  # one line: Enter would confirm
    (tree("2 container", "\t3 text field (text-input, reports focus) Value: one"), {"cut", "paste", "undo", "redo", "save", "select_all"}),
    (HEAD.replace("0 standard window Letter", "0 text field (text-input, reports focus) Value: one"), {"cut", "paste", "undo", "redo", "save", "select_all"}),
    (tree(AREA).replace("0 standard window", "0 dialog"), {"cut", "paste", "undo", "redo", "save", "select_all"}),
    *((tree(f"3 {role} (text-input, reports focus) Dear Ann, Selected text: Ann"), {"copy"}) for role in ("cell", "image", "slider", "custom")),
    (tree("3 terminal (text-input, reports focus) $ ls, Selected text: ls"), set()),
    (tree(LIST), set()), (tree("3 button (focusable, reports focus) OK"), set()), (tree("3 cell (selectable, reports focus) 12", AREA.replace(", reports focus", "")), set()),
    (tree("3 text area (text-input) Dear Ann"), set()), (tree("3 text area (text-input) Dear Ann, Selected text: Ann"), set()),  # nothing says that it has the keyboard
    (tree(AREA, SECRET), set()), (tree(AREA).replace("Tree: full", "Tree: partial"), set()), (tree("3 custom", AREA.replace("3 text", "4 text")), {*EDITS, "select_all"}),
    (tree(AREA).replace("Tree: full", 'Window 1: "" (current, reports input, modal, parent=0); window=1\nTree: full'), set()),
    (tree(AREA).replace("Tree: full", 'Window 1: "Other (modal)" (not expanded); window=1\nTree: full'), {*EDITS, "select_all"}),
    (tree("2 menu File", "\tChildren: 0/19 read; partial: \"observed children partly collected\"", AREA), {*EDITS, "select_all"}),
))
def test_the_keys_go_only_to_what_is_known_as_a_text(shown, runs):
    text = [name for name, command in commands.ALL.items() if isinstance(command, Shortcut) and command.place != "browsers"]
    assert {name for name in text if takes_keys(shown, commands.ALL[name])} == runs


def test_a_window_with_too_many_elements_to_tell_gets_no_new_line(monkeypatch):
    def too_many(tree: str) -> dict[int, str]:
        raise TooMuch

    monkeypatch.setattr(text_agent, "tree_words", too_many)
    assert not any(takes_keys(tree(AREA), commands.ALL[name]) for name in EDITS)


NOTEPAD = Target("Notepad", 33, "Letter - Notepad", program="Notepad")
ON_WINDOWS = Apps(others=frozenset({"notepad"}), editors=frozenset({"notepad"}), front_names=frozenset({"notepad"}))


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "win32")
    monkeypatch.setattr(authorizer.sys, "platform", "win32")
    monkeypatch.setattr(driver_patches, "offers_app_shortcuts", lambda: True)
    front = ["17:33"]
    monkeypatch.setattr(foreground, "shortcut_window", lambda: ("Notepad", front[-1]))
    return front


@pytest.mark.asyncio
@pytest.mark.parametrize("words, step, keys", (("copy that", "Copy the selection", "Ctrl+C"), ("save", "Save this file", "Ctrl+S")))
async def test_windows_asks_once_and_lets_one_shortcut_through_to_that_window(windows, words, step, keys):
    desktop = Editor()
    summary, asked, model = await said(words, desktop, target=NOTEPAD, apps=ON_WINDOWS, allow=True)
    assert (summary, len(asked), model) == ("Shortcut sent.", 1, []) and all(part in asked[0] for part in ("Notepad", keys, step))
    assert [allowed["front_keys"] for allowed in desktop.allowed] == [{"chord": keys.casefold(), "window": "17:33"}]


@pytest.mark.asyncio
async def test_windows_sends_nothing_after_a_no(windows):
    desktop = Editor()
    summary, asked, model = await said("copy that", desktop, target=NOTEPAD, apps=ON_WINDOWS, allow=False)
    assert (summary, len(asked), model, desktop.pressed) == ("Skipped: Copy the selection.", 1, [], [])


@pytest.mark.asyncio
async def test_a_new_line_on_windows_needs_no_keyboard_permission(windows):
    desktop = Editor("3 document (text-input, reports focus) Text editor")
    assert await said("new line", desktop, target=NOTEPAD, apps=ON_WINDOWS) == ("Shortcut sent.", [], [])
    assert desktop.pressed == [("'instance:A:1'", "Return")] and not isinstance(desktop.allowed[0].get("front_keys"), dict)


def test_the_commands_name_the_places_they_run_in():
    assert {name: command.place for name, command in commands.ALL.items() if command.place != "browsers"} == {
        **dict.fromkeys(("copy", "cut", "paste", "select_all", "undo", "redo"), "anywhere"), "save": "apps", "new_line": "apps"}


@pytest.mark.asyncio
@pytest.mark.parametrize("ended_for, summary, missed", ((1, "Shortcut sent.", 1), (9, HANDED, 2)))
async def test_an_app_that_was_closed_and_opened_again_is_found(ended_for, summary, missed):
    """The Linux driver keeps the process it first found under a name. A new worker looks for it anew."""
    desktop = Reopened(ended_for)
    assert (await said("copy that", desktop))[0] == summary
    assert desktop.missed == missed and len(desktop.pressed) == (summary != HANDED)


@pytest.mark.asyncio
async def test_a_look_that_fails_for_another_reason_is_not_repeated():
    desktop = Reopened(9, "the window is gone")
    assert (await said("copy that", desktop))[0] == HANDED and desktop.missed == 1


class Reopened(Editor):
    def __init__(self, ended_for: int, error: str = ENDED_APP) -> None:
        super().__init__()
        self._error = error
        self._ended_for, self.resets, self.missed = ended_for, 0, 0

    async def call(self, title: str, code: str, **allowed: object) -> Mapping[str, object]:
        if self._ended_for > self.resets:
            self.missed += 1
            return {"content": [{"type": "text", "text": f"ComputerUseError: inspect [application:3]: {self._error}\nEffect: none"}], "isError": True}
        return await super().call(title, code, **allowed)

    async def reset(self) -> None:
        self.resets += 1


@pytest.mark.asyncio
async def test_a_browser_that_was_closed_and_opened_again_works_from_the_next_command(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    desktop = Reopened(1)
    chrome = Target("chrome", 7, "Docs", program="Google-chrome")
    summary, _, model = await said("zoom out", desktop, target=chrome, before="zoom in")
    assert (len(model), desktop.missed, summary == HANDED) == (1, 1, False)
