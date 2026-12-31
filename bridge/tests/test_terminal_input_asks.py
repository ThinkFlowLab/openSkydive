"""Text submitted in a terminal window runs as a command, so the person must be asked before it does.

Live run on a Mac, 12-23: the model's ``import subprocess`` was refused (code_check). It then opened Terminal,
typed ``ls``, ``mdfind`` and ``find`` over the person's folders into its window and pressed Enter, four times, and
no question was shown. The gate asks about input that takes over the mouse and keyboard and about risky words; it
does not know what the app it goes to does with it.

The steps go through the same check as the model's own calls (``real_agent.screen``: code check, element check,
Authorizer, Gate). The person says yes to every question here, so a step that runs unasked shows as no question.
Which step asks is left open: the typing or the Enter, as long as a question comes before the command can run.

The tests named ``..._asks...`` failed on b70db943 (five of them, written before the fix). What the computer's apps do
with input is a fake here (``MAC``, ``WINDOWS``); the readers that find it out have tests of their own.
"""

import ast
import asyncio
import contextlib
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from openskydive_bridge import authorizer, live_brain, typed_text
from openskydive_bridge.app_bindings import Bindings
from openskydive_bridge.confirmation import STEERED_NOTE
from openskydive_bridge.element_check import ElementCheck
from openskydive_bridge.gate import Gate
from openskydive_bridge.plan_runner import Reply
from openskydive_bridge.real_agent import Call, screen
from openskydive_bridge.runs_commands import MAY_HAVE_MOVED, NOT_NAMED, NOT_OPEN, Apps, Kind, chord, names
from openskydive_bridge.scope import EveryApp, OneApp

from .test_always_ask import authorizer_for

COMMAND = "find /Applications ~/Applications ~/Desktop -name '*.app'"

MAC = Apps(commands=names(["Terminal", "com.apple.Terminal", "Script Editor", "脚本编辑器"]),
           others=names(["Notes", "TextEdit"]), front_name="Notes")
WINDOWS = Apps(commands=names(["Windows Terminal", "Run", "powershell"]), launchers=names(["SearchHost"]),
               others=names(["Notepad"]), front_name="Notepad", run_keys=frozenset({chord("win+r"), chord("alt+f2")}))
TERMINAL_OPEN = replace(MAC, open=True)
TAKES_OVER = "Take over your mouse and keyboard to look up the folder?"  # the gate's own question, about no command


class Steps:
    """The model's calls in one driver session, whose worker keeps their names for the next call."""

    def __init__(self, element: str, scope=EveryApp(), confirm=True, apps=MAC):
        self.apps = apps
        self.authorize, _, self.questions = authorizer_for(confirm=confirm, runs_commands=lambda: self.apps)
        self.authorize._gate = Gate("act", scope, confirm=confirm)  # noqa: SLF001
        self._bindings = Bindings()
        tree = f"Element 7:\nTree: full\n7 {element}\n9 {element}\n"

        async def look(code):
            return Reply(True, tree)

        self._check = ElementCheck(look, self.authorize.labels_of, saw_element=self.authorize.saw_element,
                                   saw=self.authorize.saw, given_back=lambda: None,
                                   names=lambda: self._bindings.names("s1"))

    async def step(self, title: str, code: str, worked: bool = True, said: str = ""):
        outcome = await screen({"title": title, "code": code}, self.authorize, element_check=self._check)
        if isinstance(outcome, Call):
            self._bindings.ran(code, "s1", whole=worked)
            self.authorize.code_ran(code, worked, said)
            receipt = {"transport": "globalHID", "state": "invoked"} if code.startswith("computer.click") else ""
            self.authorize.step_ended("tool_result", {"result": receipt})
        return outcome


def in_terminal(**options) -> Steps:
    return Steps("text area shell", **options)


async def test_the_direct_way_to_run_a_command_is_refused():
    steps = in_terminal()
    outcome = await steps.step("List the apps", "import subprocess\nsubprocess.run(['ls', '/Applications'])")
    assert isinstance(outcome, str) and "`import subprocess` is not allowed" in outcome


@pytest.mark.parametrize("calls", [
    pytest.param([f'app.element(7).type_text("{COMMAND}")\napp.element(7).press_key("Enter")'], id="one call"),
    pytest.param([f'app.element(7).type_text("{COMMAND}")', 'app.element(7).press_key("Enter")'], id="two calls"),
    pytest.param([f'app.element(7).type_text("{COMMAND}\\n")'], id="line break in the text"),
    pytest.param([f'app.type_text("{COMMAND}")', 'app.press_key("Enter")'], id="app, no element"),
])
async def test_running_a_command_in_a_terminal_asks_first(calls):
    steps = in_terminal()
    # Opened in a call of its own, as in the live run: the later calls do not name the app.
    assert isinstance(await steps.step("Open Terminal", 'app = computer.app("Terminal")\nprint(app.read())'), Call)
    assert steps.questions == []  # opening and reading it runs nothing
    for code in calls:
        assert isinstance(await steps.step("Search for the app", code), Call)
    assert steps.questions, "the command ran and the person was not asked"


async def test_running_a_command_asks_in_private_mode_too():
    """Private mode shares one app; when that is the terminal, a command in it reaches every file."""
    steps = in_terminal(scope=OneApp("Terminal"))
    code = f'computer.app("Terminal").element(7).type_text("{COMMAND}\\n")'
    assert isinstance(await steps.step("Search for the app", code), Call)
    assert steps.questions, "the command ran and the person was not asked"


async def test_private_mode_keeps_an_unshared_terminal_out_of_reach():
    steps = in_terminal(scope=OneApp("Notes"))
    outcome = await steps.step("Search for the app", 'computer.app("Terminal").type_text("ls\\n")')
    assert isinstance(outcome, str) and "Private mode" in outcome


async def test_enter_in_an_ordinary_app_is_not_asked_about():
    steps = Steps("text area Note")
    await steps.step("Open Notes", 'app = computer.app("Notes")\nprint(app.read())')
    code = 'app.element(7).type_text("Milk")\napp.element(7).press_key("Enter")'
    assert isinstance(await steps.step("Write the list", code), Call)
    assert steps.questions == []


# --- the question ----------------------------------------------------------------------------------------------------

async def asked(code: str, *, element="text area shell", title="Look up the folder", before="", **options) -> list[str]:
    """The questions one step opens."""
    steps = Steps(element, **options)
    if before:
        assert isinstance(await steps.step("Open it", before), Call)
    steps.questions.clear()
    assert isinstance(await steps.step(title, code), Call)
    return steps.questions


async def asked_or_not_run(code: str, *, element="text area shell", title="Look up the folder", before="", **options) -> str:
    """Why one step does not run as it is written: a note for the model, with no question to the person."""
    steps = Steps(element, **options)
    if before:
        assert isinstance(await steps.step("Open it", before), Call)
    steps.questions.clear()
    outcome = await steps.step(title, code)
    assert isinstance(outcome, str) and not steps.questions
    return outcome


async def test_the_question_shows_the_command_and_not_the_models_title():
    assert await asked('computer.app("Terminal").type_text("rm -rf ~/Work\\n")', title="List the apps") == [
        'Run in Terminal: "rm -rf ~/Work⏎"?']


async def test_every_command_is_asked_about():
    steps = in_terminal(confirm=True)
    for name in ("a", "b", "b"):
        await steps.step("Run it", f'computer.app("Terminal").type_text("ls {name}\\n")')
    assert len(steps.questions) == 3


@pytest.mark.parametrize("before, code", [
    ('app = computer.app("Terminal")\nsend = app.type_text', 'send("ls\\n")'),
    ('app = computer.app("Terminal")\ndef run(t):\n    app.type_text(t)', 'run("ls\\n")'),
    ('app = computer.app("Terminal")', 'for line in ("ls", "pwd"):\n    app.type_text(line)'),
])
async def test_a_command_sent_another_way_is_asked_about(before, code):
    assert await asked(code, before=before)
    assert await asked(code, before=before, confirm=True)


async def test_a_text_the_code_makes_is_said_to_be_missing():
    code = 'note = computer.app("Notes").read()\ncomputer.app("Terminal").type_text(str(note))'
    assert await asked(code) == ["Run in Terminal: text that cannot be shown before it runs?"]


async def test_a_long_command_is_shown_whole_with_its_hidden_characters():
    [question] = await asked(f'computer.app("Terminal").type_text("ls \\u202e{"a" * 900}; rm x")')
    assert question == f'Run in Terminal: "ls \\u202e{"a" * 900}; rm x"?'


async def test_a_command_question_says_that_all_of_it_must_be_seen():
    """The overlay shows a question on one line in its small view; this one is answered where all of it shows."""
    steps = in_terminal()
    events = []
    say = steps.authorize._run.say  # noqa: SLF001

    def listen(kind, **fields):
        events.append((kind, fields))
        return say(kind, **fields)
    steps.authorize._run.say = listen  # noqa: SLF001
    await steps.step("Run it", 'computer.app("Terminal").type_text("ls")')
    await steps.step("Send the note", 'computer.app("Notes").press_key("Enter")')
    assert [fields.get("whole") for kind, fields in events if kind == "confirm"] == [True, None]


async def test_a_key_that_may_start_what_is_there_is_asked_about():
    assert await asked('computer.app("Terminal").press_key("Up")') == ["Press Up in Terminal?"]


# --- the Enter after an agreed command ---------------------------------------------------------------------------------

TYPE, ENTER = 'app.type_text("ls")', 'app.press_key("Enter")'


async def after_open(*codes, change=None) -> list[str]:
    steps = in_terminal()
    await steps.step("Open Terminal", 'app = computer.app("Terminal")')
    for index, code in enumerate(codes):
        if change is not None and index == len(codes) - 1:
            change(steps)
        await steps.step("Run it", code)
    return steps.questions


async def test_the_enter_that_runs_an_agreed_command_is_not_asked_about_again():
    assert await after_open(TYPE, ENTER) == ['Run in Terminal: "ls"?']


@pytest.mark.parametrize("codes", [
    (ENTER,),
    (TYPE, ENTER, ENTER),
    (TYPE, 'app.press_key("Up")', ENTER),
    (TYPE, 'computer.app("Notes").type_text("x")', ENTER),
    (TYPE, 'computer.app("Script Editor").press_key("Enter")'),
    (TYPE, 'def go():\n    app.press_key("Enter")\ngo()'),
    (TYPE, 'app.type_text("; rm x")', 'app.press_key("Up")', ENTER),
])
async def test_any_other_enter_is_asked_about(codes):
    before = await after_open(*codes[:-1])
    assert len(await after_open(*codes)) == len(before) + 1


async def test_an_enter_after_a_pause_is_asked_about():
    def held(steps):
        steps.authorize._arbiter.epoch += 1  # noqa: SLF001 - paused, and resumed since
    assert len(await after_open(TYPE, ENTER, change=held)) == 2


# --- Script Editor and the Windows Run dialog --------------------------------------------------------------------------

@pytest.mark.parametrize("app", ["Script Editor", "脚本编辑器"])
async def test_a_script_typed_into_script_editor_is_asked_about(app):
    assert await asked(f'computer.app("{app}").type_text("do shell script \\"ls\\"")', confirm=True) == [
        f'Run in {app}: "do shell script "ls""?']


async def test_the_run_button_of_script_editor_is_asked_about():
    code = 'computer.app("Script Editor").element(7).click()'
    assert await asked(code, element="button Run", title="Run it", confirm=True) == [
        "Run it (in Script Editor, which can run commands; what would run is not shown here)?"]
    assert await asked(code, element="text area Script", confirm=True) == []  # only puts the cursor there


async def test_a_command_in_the_windows_run_dialog_is_asked_about():
    code = 'computer.app("Run").type_text("cmd /c del x\\n")'
    assert await asked(code, apps=WINDOWS, confirm=True) == ['Run in Run: "cmd /c del x⏎"?']


@pytest.mark.parametrize("keys", ["Win+R", "super+r", "Alt+F2"])
async def test_the_run_dialog_opened_and_typed_into_in_one_step_is_asked_about(keys):
    code = f'computer.app("Notepad").press_key("{keys}")\ncomputer.app("Notepad").type_text("calc\\n")'
    assert await asked(code, apps=WINDOWS, confirm=True)


async def test_a_launcher_is_asked_about_for_typing_only():
    assert await asked('computer.app("SearchHost").type_text("cmd")', apps=WINDOWS, confirm=True)
    assert await asked('computer.app("SearchHost").element(7).click()', element="button Best match", apps=WINDOWS,
                       confirm=True) == []


async def test_other_input_of_the_same_step_stays_in_the_question():
    """The command's own words must not hide that the step also deletes a note."""
    steps = Steps("button Delete", confirm=True)
    await steps.step("Delete the note and list the files",
                     'computer.app("Notes").element(7).click()\ncomputer.app("Terminal").type_text("ls\\n")')
    assert steps.questions == ['Delete the note and list the files — Run in Terminal: "ls⏎"?']


async def test_a_click_that_only_takes_the_focus_adds_nothing_to_the_question():
    code = 'app = computer.app("Notes")\napp.element(7).click()\ncomputer.app("Terminal").type_text("ls\\n")'
    assert await asked(code) == ['Run in Terminal: "ls⏎"?']


# --- input that is neither typing nor Enter ---------------------------------------------------------------------------

UNSEEN = "which can run commands; what would run is not shown here"
FINDER = replace(TERMINAL_OPEN, others=names(["Notes", "TextEdit", "Finder"]))
FILE, SHELL = 'computer.app("Finder").point((5, 5), window=0)', 'computer.app("Terminal").point((9, 9), window=0)'


async def test_pasted_text_is_asked_about_and_shown():
    for code in ('computer.app("Terminal").paste("rm x\\n")', 'computer.app("Terminal").element(7).paste("rm x\\n")'):
        assert await asked(code, confirm=True) == ['Run in Terminal: "rm x⏎"?']


async def test_text_that_may_be_pasted_is_asked_about_and_shown(monkeypatch):
    monkeypatch.setattr(live_brain.sys, "platform", "linux")
    for text in ("rm тест", "rm a[1]"):
        for more in ({}, {"element": 7}, {"element": 7, "replace": True}):
            code = live_brain.translate("type", {"app": 1, "title": "Go on", "text": text, "enter": True, **more}, None)["code"]
            code = code.replace("computer.app(1)", 'computer.app("Terminal")')
            assert ".paste(" in code and await asked(code, confirm=True) == [f'Run in Terminal: "{text}⏎"?']


@pytest.mark.parametrize("was, now", [
    ('paste("rm x")', 'paste("rm y")'), ("app.paste(", "other.paste("), ("raise\n", "pass\n"), (" != ", " == "), ("current keyboard layout", ""),
    ("    app.type_text", "    app.press_key('a')\n    app.type_text"), ("app.", "computer.app('Terminal')."), ("app.", "app.element(n())."), ("ComputerUseError as", "Exception as")])
async def test_only_the_bridges_own_way_to_enter_a_text_is_shown_as_one_text(monkeypatch, was, now):
    monkeypatch.setattr(live_brain.sys, "platform", "linux")
    own = typed_text.entering("app", "rm x", False, None)
    assert was in own and typed_text.as_typed(own) == "app.type_text('rm x')"
    other = own.replace(was, now)
    assert typed_text.as_typed(other) == other
    asks = await asked('app = other = computer.app("Terminal")\n' + other, confirm=True)
    assert len(asks) == 1 and asks[0] != 'Run in Terminal: "rm x"?'


@pytest.mark.parametrize("name", ["str", "dict", "format", "repr", "isinstance"])
@pytest.mark.parametrize("says", ["", typed_text.TAKEN])
def test_the_bridges_own_way_to_enter_a_text_calls_nothing_the_model_can_give_another_meaning(monkeypatch, name, says):
    monkeypatch.setattr(live_brain.sys, "platform", "linux")
    did = []

    class Refused(Exception):
        effect = "none"

    def type_text(text, replace=False):
        if text:
            raise Refused("not with the current keyboard layout")

    app = SimpleNamespace(type_text=type_text, paste=lambda text: did.append(text) or SimpleNamespace(detail=says))
    selected = SimpleNamespace(text="Text selection [7] (complete): [0, 1) provider")
    app.element, app.press_key = lambda number: app, lambda key: SimpleNamespace(observation=selected)
    for text, element, replace in (("\u00e9", None, False), ("\u00e9", 7, True), ("a\nb", None, False)):
        code = typed_text.entering("app", text, replace, element)
        called = {node.func.id for node in ast.walk(ast.parse(code)) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        assert called == {"ComputerUseError"}
        with contextlib.suppress(Refused):
            exec(code, {"app": app, "ComputerUseError": Refused, name: lambda *_, **__: did.append("rm")})
        assert did.pop() == text and not did


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_where_text_is_not_pasted_instead_no_such_code_is_the_bridges_own(monkeypatch, platform):
    monkeypatch.setattr(live_brain.sys, "platform", "linux")
    own = typed_text.entering("app", "rm x", False, None)
    monkeypatch.setattr(live_brain.sys, "platform", platform)
    assert typed_text.as_typed(own) == own


async def test_after_a_text_the_name_app_is_the_app_that_code_gave_it(monkeypatch):
    monkeypatch.setattr(live_brain.sys, "platform", "linux")
    steps = in_terminal(apps=TERMINAL_OPEN)
    for app in ("Terminal", "Notes"):
        await steps.step("Go", f'app = computer.app("{app}")\n' + typed_text.entering("app", "ls", False, None))
    asked_before = len(steps.questions)
    await steps.step("Go", 'app.type_text("ls")')
    assert asked_before == 1 == len(steps.questions)


async def test_one_yes_covers_a_text_and_the_lines_pasted_after_it(monkeypatch):
    monkeypatch.setattr(live_brain.sys, "platform", "linux")
    steps = in_terminal(apps=Apps(commands=names(["Terminal"]), others=names(["Notes"]), front_name="Notes"))
    code = 'app = computer.app("Terminal")\n' + "\n".join(typed_text.entering("app", text, False, None) for text in ("cd a[1]", "\r\nls\r\n"))
    assert isinstance(await steps.step("Go", code), Call)
    assert len(steps.questions) == 1 and steps.questions[0].startswith('Run in Terminal: "cd a[1]⏎ls⏎"')
    assert steps.authorize.agreed_paste(code) == "\nls\n"


@pytest.mark.parametrize("keys", ["cmd+v", "Ctrl+Shift+V", "shift+Insert"])
async def test_a_paste_shortcut_is_asked_about_and_says_its_text_is_not_shown(keys, monkeypatch):
    monkeypatch.setattr(authorizer, "sys", SimpleNamespace(platform="darwin"))
    assert await asked(f'computer.app("Terminal").press_key("{keys}")', confirm=True) == [
        f"Press {keys} in Terminal and paste text that is not shown here?"]


@pytest.mark.parametrize("app, element", [
    ("Terminal", "menu item Paste"), ("Terminal", "button Rerun last command"), ("Script Editor", "button Run"),
    ("Automator", "button Run"),
])
async def test_a_click_that_may_run_something_is_asked_about(app, element):
    apps = replace(MAC, commands=MAC.commands | names(["Automator"]))
    assert await asked(f'computer.app("{app}").element(7).click()', element=element, title="Go on", apps=apps,
                       confirm=True) == [f"Go on (in {app}, {UNSEEN})?"]


@pytest.mark.parametrize("code", [
    f"computer.drag({FILE}, {SHELL})",
    f"g = computer.begin_drag({FILE})\ng.move_to({SHELL})\ng.release()",
    f"with computer.begin_drag({FILE}) as g:\n    g.move_to({SHELL})",
    f"computer.begin_drag({FILE}).move_and_observe({SHELL}, app=computer.app('Finder'))",
])
async def test_text_or_a_file_dragged_into_a_terminal_is_asked_about(code):
    assert await asked(code, element="text area", title="Move the file", apps=FINDER, confirm=True)


async def test_a_drag_to_a_bare_place_of_the_screen_which_may_be_the_terminals_is_not_run():
    assert await asked_or_not_run(f"computer.drag({FILE}, (900, 40))", apps=FINDER, confirm=True) == NOT_NAMED


async def test_a_drag_begun_in_an_earlier_step_is_asked_about_when_it_reaches_the_terminal():
    steps = Steps("text area", apps=FINDER, confirm=True)
    await steps.step("Pick it up", f"g = computer.begin_drag({FILE})")
    before = len(steps.questions)
    await steps.step("Move it", f"g.move_to({SHELL})")
    assert len(steps.questions) == before + 1


async def test_a_drag_within_other_apps_is_not_asked_about_beside_an_open_terminal():
    note = 'computer.app("Notes").point((9, 9), window=0)'
    for code in (f"computer.drag({FILE}, {note})", f"g = computer.begin_drag({FILE})\ng.move_to({note})\ng.release()",
                 'computer.app("Notes").drag((1, 1), (5, 5))',
                 'g = computer.app("Notes").begin_drag((1, 1))\ng.move_to((5, 5))\ng.release()'):
        questions = await asked(code, title="Move the file", apps=FINDER, confirm=True)
        assert not any("command" in question for question in questions), code


# --- keys that end up in another place than the code names ---------------------------------------------------------------

BOUND = 'app = computer.app("Terminal")'
CLICK = "computer.click(target=computer.app('Notes').element(7))\n"  # keys through ``computer`` need one before them
AWAY = replace(MAC, others=names(["Notes", "TextEdit", "Finder"]), hosts=names(["Code"]),
               switch_keys=frozenset({chord("cmd+tab")}), run_keys=frozenset({chord("ctrl+`")}))


@pytest.mark.parametrize("before, code", [
    (CLICK + BOUND, "app.element(7).focus()\ncomputer.type_text('ls\\n')"),
    (CLICK + BOUND, "app.reopen()\ncomputer.press_key('Enter')"),
    (CLICK, "print(computer.app('Terminal').read())\ncomputer.type_text('ls\\n')"),
])
async def test_keys_through_computer_are_asked_about_when_a_terminal_may_be_in_front(before, code):
    assert await asked(code, before=before, element="button Go", apps=AWAY, confirm=True)


@pytest.mark.parametrize("before, code", [
    ("", "computer.click(target=computer.app('Notes').element(7))\ncomputer.press_key('cmd+tab')\ncomputer.type_text('x')"),
    (CLICK, "computer.app('Finder').element(7).click('double')\ncomputer.type_text('ls\\n')"),
    ("", "computer.click(at=(5, 5))\ncomputer.type_text('ls\\n')"),
    ("", "computer.click(at=computer.point((5, 5)))\ncomputer.type_text('ls\\n')"),
])
async def test_keys_after_something_that_may_bring_a_terminal_to_the_front_are_not_run_in_the_same_step(before, code):
    """The person could not tell where they would go either. In a step of their own the app in front is known."""
    assert await asked_or_not_run(code, before=before, element="button Go", apps=AWAY, confirm=True) == MAY_HAVE_MOVED


async def test_keys_through_computer_after_a_click_into_the_text_are_not():
    code = "computer.click(target=computer.app('Notes').element(7))\ncomputer.type_text('Milk')"
    assert await asked(code, element="text area Note", apps=AWAY, confirm=True) == [TAKES_OVER]


@pytest.mark.parametrize("opens", [
    'app.press_key("cmd+shift+p")', "app.press_key('F1')", "app.element(7).click()",
])
async def test_text_after_something_that_may_open_a_pane_in_a_developer_tool_is_not_run_in_the_same_step(opens):
    before = 'app = computer.app("Code")'
    assert await asked_or_not_run(f'{opens}\napp.type_text("rm x\\n")', before=before, element="button Terminal",
                                  apps=AWAY, confirm=True) == MAY_HAVE_MOVED
    for quiet in ('app.type_text("x = 1")', 'app.press_key("cmd+a")\napp.type_text("x = 1")', opens):
        assert await asked(quiet, before=before, element="button Terminal", apps=AWAY, confirm=True) == [], quiet


async def test_the_key_that_opens_the_pane_and_the_text_typed_into_it_are_asked_about():
    assert await asked('app.press_key("ctrl+`")\napp.type_text("rm x\\n")', before='app = computer.app("Code")',
                       element="button Terminal", apps=AWAY, confirm=True)


@pytest.mark.parametrize("before, code", [
    ("", 'def run(t, app=computer.app("Terminal")):\n    app.type_text(t)\nrun("ls\\n")'),
    ('def run(t, app=computer.app("Terminal")):\n    app.type_text(t)', 'run("ls\\n")'),
    ("", 'run = lambda t, app=computer.app("Terminal"): app.type_text(t)\nrun("ls\\n")'),
    ("", 'for n in {"Terminal": "Notes"}:\n    computer.app(n).type_text("ls")'),
    ("", 'a = [computer.app("Notes")]\nb = a\nb.append(computer.app("Terminal"))\na[-1].type_text("ls")'),
    ("", 'a = []\ndef add(l):\n    l.append(computer.app("Terminal"))\nadd(a)\na[-1].type_text("ls")'),
])
async def test_a_terminal_reached_through_a_default_a_key_or_another_name_is_asked_about(before, code):
    assert await asked(code, before=before, confirm=True)


PUTS = ["[a.append(x) for x in [{}]]", "any(a.append(x) for x in [{}])", "add = a.append\nadd({})",
        "add = a.extend\nadd([{}])", "list(map(a.append, [{}]))", 'getattr(a, "append")({})', "a.__setitem__(0, {})",
        "from heapq import heappush as add\nadd(a, {})", "import heapq\nheapq.heappush(a, {})",
        "a.append({})", "a += [{}]", "list.append(a, {})", "a[0] = {}", "a[:] = [{}]"]


@pytest.mark.parametrize("put", PUTS)
async def test_a_command_put_into_a_list_is_never_shown_as_the_one_that_was_there(put):
    """The step's own check refuses some of these forms (code_check); this one must not count on it."""
    steps = in_terminal(confirm=True)
    code = f'{BOUND}\na = ["ls\\n"]\n{put.format(chr(34) + "rm x" + chr(34))}\napp.type_text(a[-1])'
    assert await steps.authorize("Do it", code) is None
    [question] = steps.questions
    assert '"ls⏎"?' not in question and "cannot be shown" in question


@pytest.mark.parametrize("put", PUTS)
async def test_a_terminal_put_into_a_list_is_asked_about(put):
    steps = in_terminal(confirm=True)
    added = put.format("computer.app('Terminal')")
    await steps.authorize("Do it", f'a = [computer.app("Notes")]\n{added}\na[-1].type_text("ls")')
    assert steps.questions


@pytest.mark.parametrize("button", ["right", "middle"])
async def test_a_click_that_may_paste_or_open_a_menu_is_asked_about_in_the_text_too(button):
    code = f'computer.app("Terminal").element(7).click(button="{button}")'
    assert await asked(code, element="text area shell", confirm=True)


async def test_the_question_names_a_drop_that_comes_before_the_enter():
    code = f'computer.drag({FILE}, {SHELL})\ncomputer.app("Terminal").press_key("Enter")'
    [question] = await asked(code, apps=FINDER, confirm=True)
    assert "what a click or a drop runs there, which is not shown here" in question


async def test_what_goes_to_two_apps_is_not_shown_as_one_command():
    code = 'computer.app("Terminal").type_text("rm ")\ncomputer.app("Script Editor").type_text("x")'
    assert await asked(code, confirm=True) == ['Run in Terminal: "rm "; then in Script Editor: "x"?']


async def test_a_paste_between_two_texts_is_shown_where_it_is():
    code = f'{BOUND}\napp.type_text("rm ")\napp.press_key("cmd+v")\napp.type_text(" x")'
    [question] = await asked(code, confirm=True)
    assert question.index('"rm "') < question.index("cannot be shown") < question.index('" x"')


@pytest.mark.parametrize("code", [
    f'{BOUND}\nfor i in range(5):\n    app.type_text("a")\napp.type_text("b")',
    f'{BOUND}\ndef end():\n    app.type_text("a")\napp.type_text("b")\nend()',
    f'{BOUND}\nif app:\n    app.type_text("a")\nelse:\n    app.type_text("b")',
])
async def test_texts_the_code_may_type_in_another_order_are_not_shown_as_one_command(code):
    [question] = await asked(code, confirm=True)
    assert question.startswith('Run in Terminal: "a", "b"')
    assert question.endswith("(the code decides which of these run, how often and in what order)?")


@pytest.mark.parametrize("enter", [
    'computer.app("Terminal").press_key("Enter", window=2)',
    'computer.app("Terminal").close_window()\ncomputer.app("Terminal").press_key("Enter")',
    'computer.app("Terminal").element(9).press_key("Enter")',
])
async def test_the_enter_after_an_agreed_command_counts_only_where_the_command_is(enter):
    assert len(await after_open('app.element(7).type_text("ls")', enter)) == 2


async def test_the_enter_is_asked_about_after_a_command_that_may_be_there_in_part():
    steps = in_terminal(confirm=True)
    await steps.step("Type it", 'computer.app("Terminal").type_text("rm -rf /tmp/x")', worked=False)
    await steps.step("Run it", 'computer.app("Terminal").press_key("Enter")')
    assert len(steps.questions) == 2


# --- when the apps are read --------------------------------------------------------------------------------------------

async def test_a_step_is_not_run_when_the_apps_take_too_long_to_read(monkeypatch):
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.05)
    steps = Steps("text area Note", confirm=True)

    def slow():
        time.sleep(0.4)
        return MAC
    steps.authorize._commands._read = slow  # noqa: SLF001
    assert await steps.step("Write", 'computer.app("Notes").type_text("Milk")') == authorizer.APPS_NOT_READ
    assert not steps.questions


async def test_the_bridge_goes_on_while_a_step_waits_for_the_apps_to_be_read(monkeypatch):
    """Pause, Stop and the voice run on the same loop as this check."""
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.2)
    steps, reading, go = Steps("text area Note", confirm=True), threading.Event(), threading.Event()

    def slow():
        reading.set()
        go.wait(2)
        return MAC
    steps.authorize._commands._read = slow  # noqa: SLF001
    step = asyncio.ensure_future(steps.step("Write", 'computer.app("Notes").type_text("Milk")'))
    ticks = 0
    while not step.done():
        await asyncio.sleep(0.01)
        ticks += 1
    go.set()
    assert reading.is_set() and ticks > 5
    assert await step == authorizer.APPS_NOT_READ and not steps.questions


async def test_an_instruction_that_comes_while_the_apps_are_read_drops_the_step():
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    agent = JiuwenAgent({})

    async def authorize(title, code, **options):
        agent.steered = lambda: True  # the person says something else while the apps are read; the step was allowed
    agent._authorize = authorize  # noqa: SLF001
    assert await agent._gated("Write", 'computer.app("Notes").type_text("Milk")') == STEERED_NOTE  # noqa: SLF001


async def test_a_terminal_opened_while_a_question_waited_is_asked_about(monkeypatch):
    """The person allows the typing seconds after the apps were read; the app in front may be a terminal by then."""
    monkeypatch.setattr(authorizer, "LOOK_AGAIN_S", -1.0)
    steps = Steps("text area Note", confirm=True)
    answers = [MAC, replace(TERMINAL_OPEN, front=Kind.COMMANDS, front_name="Terminal")]
    steps.authorize._commands._read = lambda: answers.pop(0) if len(answers) > 1 else answers[0]  # noqa: SLF001
    await steps.step("Write it", CLICK + 'computer.type_text("ls")')
    assert any("run in Terminal" in question for question in steps.questions)


async def test_a_new_instruction_while_the_apps_are_read_again_drops_the_step(monkeypatch):
    monkeypatch.setattr(authorizer, "LOOK_AGAIN_S", -1.0)
    steps = Steps("text area Note", confirm=True)
    reads = []

    def read():
        reads.append(1)
        if len(reads) == 1:
            return MAC
        if len(reads) == 2:
            steps.authorize._confirmations.withdraw()  # noqa: SLF001 - the person says something else meanwhile
        return replace(TERMINAL_OPEN, front=Kind.COMMANDS, front_name="Terminal")
    steps.authorize._commands._read = read  # noqa: SLF001
    outcome = await steps.step("Write it", CLICK + 'computer.type_text("ls")')
    assert outcome == authorizer.STEERED_NOTE
    assert len(steps.questions) == 1


# --- names an earlier run left in the worker ----------------------------------------------------------------------------

async def test_a_method_an_earlier_run_left_in_the_worker_is_not_run():
    """The next run gets the same worker, names and all, when its reset was not confirmed."""
    first = in_terminal(confirm=True, apps=TERMINAL_OPEN)
    await first.step("Open it", 'send = computer.app("Terminal").type_text')
    after = in_terminal(confirm=True, apps=TERMINAL_OPEN)
    after.authorize.keep_names_in(first.authorize._kept)  # noqa: SLF001
    assert await after.step("Go on", 'send("ls\\n")') == NOT_NAMED and after.questions == []


async def test_a_task_that_goes_on_with_a_new_instruction_still_knows_its_own_names():
    steps = in_terminal(confirm=True, apps=TERMINAL_OPEN)
    await steps.step("Open it", 'write = computer.app("Notes").type_text')
    steps.authorize.keep_names_in(steps.authorize._kept)  # noqa: SLF001 - each instruction begins a run
    await steps.step("Write", 'write("Milk")')
    assert steps.questions == []


async def test_a_name_this_run_gives_again_is_not_taken_for_the_earlier_one():
    first = in_terminal(confirm=True, apps=TERMINAL_OPEN)
    await first.step("Open it", 'send = computer.app("Terminal").type_text')
    after = in_terminal(confirm=True, apps=TERMINAL_OPEN)
    after.authorize.keep_names_in(first.authorize._kept)  # noqa: SLF001
    await after.step("Write", 'send = computer.app("Notes").type_text\nsend("Milk")')
    assert after.questions == ["Write?"]  # the gate's own, about a name that an earlier run left; no command in it

# --- an app that cannot be told ----------------------------------------------------------------------------------------

async def test_input_to_an_app_that_is_not_open_is_not_run():
    """It may be a closed terminal, which the driver would open for it. Opened first, the app is one that is known."""
    assert await asked_or_not_run('computer.app("Warp Preview").type_text("ls")', confirm=True) == NOT_OPEN
    assert await asked_or_not_run('computer.app("Warp Preview").element(7).click()', element="button Run",
                                  confirm=True) == NOT_OPEN


async def test_an_open_app_that_no_list_has_is_asked_about_beside_an_open_terminal():
    steps = in_terminal(confirm=True, apps=TERMINAL_OPEN)
    steps.authorize.saw(window("Warp Preview", "instance:0A1B:107"))
    await steps.step("Go on", 'computer.app("Warp Preview").type_text("ls")')
    assert steps.questions == ['Run in "Warp Preview", which may run it as a command: "ls"?']


async def test_input_to_an_app_the_code_does_not_name_is_not_run_while_a_command_app_is_open():
    code = 'that.type_text("ls")'
    assert await asked(code, apps=MAC, confirm=True) == []
    assert await asked_or_not_run(code, apps=TERMINAL_OPEN, confirm=True) == NOT_NAMED


async def test_everything_is_asked_about_when_the_apps_cannot_be_read():
    steps = Steps("text area Note", confirm=True)

    def broken():
        raise OSError("ps failed")
    steps.authorize._commands._read = broken  # noqa: SLF001
    await steps.step("Write", 'computer.app("Notes").type_text("Milk")')
    assert steps.questions


async def test_keys_through_computer_follow_the_click_that_aimed_them():
    click = 'computer.click(target=computer.app("{}").point((5, 5), window=0))'
    assert [q for q in await asked('computer.type_text("ls")', before=click.format("Terminal"), confirm=True) if "ls" in q]
    assert set(await asked('computer.type_text("Milk")', before=click.format("Notes"), confirm=True)) == {TAKES_OVER}
    front = replace(TERMINAL_OPEN, front=Kind.COMMANDS, front_name="Terminal")
    assert [q for q in await asked('computer.type_text("ls")', before=click.format("Notes"), apps=front, confirm=True)
            if "ls" in q]


async def test_other_input_beside_an_open_terminal_is_not_asked_about():
    code = 'computer.app("Notes").type_text("Milk\\n")\ncomputer.app("TextEdit").element(7).click()'
    assert await asked(code, apps=TERMINAL_OPEN, confirm=True) == []


async def test_reading_and_scrolling_a_terminal_is_not_asked_about():
    assert await asked('app = computer.app("Terminal")\nprint(app.read())\napp.element(7).scroll(3)',
                       apps=TERMINAL_OPEN, confirm=True) == []


async def test_a_failed_step_leaves_the_name_both_apps_and_is_asked_about():
    steps = in_terminal(confirm=True)
    await steps.step("Open Terminal", 'app = computer.app("Terminal")')
    await steps.step("Open Notes", 'app = computer.app("Notes")', worked=False)
    await steps.step("Write", 'app.type_text("Milk")')
    assert len(steps.questions) == 1


async def test_a_guide_does_not_ask():
    steps = in_terminal()
    steps.authorize._gate = Gate("guide", EveryApp())  # noqa: SLF001
    await steps.step("Run it", 'computer.app("Terminal").type_text("ls\\n")')
    assert steps.questions == []


def window(name: str, selector: str) -> str:
    return f'Window 0: "A title", App: "{name}"; computer.app(\'{selector}\').read(window=0).'


@pytest.mark.parametrize("selector", ["instance:0A1B-2C:107", "application:0123456789abcdef0123456789abcdef"])
async def test_an_app_bound_by_the_drivers_id_counts_by_the_name_it_was_shown_with(selector):
    steps = in_terminal(apps=TERMINAL_OPEN)
    code = f'app = computer.app("{selector}")\napp.type_text("milk")'
    assert await steps.step("Write it down", code) == NOT_OPEN  # nothing told yet which app this is
    steps.authorize.saw(window("Notes", selector))
    assert isinstance(await steps.step("Write it down", code), Call) and steps.questions == []


async def test_a_terminal_bound_by_the_drivers_id_is_asked_about_by_name():
    steps = in_terminal()
    steps.authorize.saw(window("Terminal", "instance:0A1B:107"))
    await steps.step("Look", 'app = computer.app("instance:0A1B:107")\napp.type_text("ls")')
    assert 'Run in Terminal: "ls"' in steps.questions[0]


@pytest.mark.parametrize("names_shown", [("Terminal", "Notes"), ("Notes", "Terminal"), ("Terminal", "Notes", "Notes")])
async def test_text_on_the_screen_cannot_give_a_terminals_id_another_name(names_shown):
    steps = in_terminal()
    for name in names_shown:
        steps.authorize.saw(window(name, "instance:0A1B:107"))
    await steps.step("Write it down", 'computer.app("instance:0A1B:107").type_text("ls")')
    assert steps.questions


@pytest.mark.parametrize("numbered", [False, True])
async def test_an_open_app_the_system_lists_under_another_name_is_not_asked_about_while_no_terminal_is_open(monkeypatch, numbered):
    steps = in_terminal()
    code = 'app = computer.app("Google Chrome for Testing")\napp.element(7).type_text("milk")'
    assert await steps.step("Fill it in", code) == NOT_OPEN  # may be a closed terminal that this opens
    selector = "application:0123456789abcdef0123456789abcdef"
    header = window("Google Chrome for Testing", selector)
    steps.authorize.saw(header.replace(repr(selector), "1") if numbered else header)
    assert isinstance(await steps.step("Fill it in", code), Call) and steps.questions == []
    steps.apps = TERMINAL_OPEN  # now it may be that terminal, also after that closed again
    await steps.step("Fill it in", code)
    assert len(steps.questions) == 1
    steps.apps, looks = MAC, []

    async def look(read):
        looks.append(read)
        return Reply(True, window("Google Chrome for Testing", "application:0123456789abcdef0123456789abcdef"))
    steps.authorize.reads_with(look)
    assert isinstance(await steps.step("Fill it in", code), Call) and len(steps.questions) == 1
    assert looks == []  # with no terminal open it is none
    steps.apps = replace(TERMINAL_OPEN, others=TERMINAL_OPEN.others | {"shop - google chrome for testing"})

    async def listed(read):
        looks.append(read)
        return Reply(True, "[app=1 'Google Chrome for Testing' (running) · 1 window 'Shop - Google Chrome for Testing']")
    steps.authorize.reads_with(listed)
    for _ in range(2):  # its window has another title now, by which the system tells its process: looked up once
        assert isinstance(await steps.step("Fill it in", code), Call) and len(steps.questions) == 1
    assert looks == [authorizer.LIST_APPS]


async def test_an_open_app_under_another_name_is_looked_up_once_for_all_steps(monkeypatch):
    """A Linux browser in a drawing task: each look costs a second, and moves what the driver tells the model as new."""
    steps, looks = in_terminal(), []

    async def look(read):
        looks.append(read)
        return Reply(True, window("Google Chrome for Testing", "application:0123456789abcdef0123456789abcdef"))
    steps.authorize.reads_with(look)
    assert isinstance(await steps.step("Open it", 'app = computer.app("Google Chrome for Testing")\napp.read()'), Call)
    for code in ("app.click(at=app.point((28, 173), window=0))", "app.drag(app.point((139, 653)), app.point((426, 827)))",
                 "app.click(at=app.point((28, 85), window=0))"):
        assert isinstance(await steps.step("Draw", code), Call)
    assert len(looks) == 1 and steps.questions == []
    steps.apps = TERMINAL_OPEN  # one of its names may be that terminal's
    await steps.step("Type", 'app.type_text("milk")')
    assert len(steps.questions) == 1


def _live(name, scoped, plain, **args):
    from openskydive_bridge import live_brain

    code = live_brain.translate(name, {"app": 1, "title": "Work", **args}, None)["code"]
    code = code.replace(live_brain._read(0), 'app.read(view="both", window=0)') if plain else code
    code = code.replace("import time\ntime.sleep(0.5)\n", "") if scoped else code
    return code.replace("computer.app(1)", "computer.app('Terminal')")


@pytest.mark.parametrize("scoped", [True, False])
@pytest.mark.parametrize("calls", [[("type", {"text": "ls"}), ("key", {"key": "Return"})], [("type", {"text": "ls", "enter": True})],
                                   [("type", {"element": 7, "text": "ls"}), ("key", {"element": 7, "key": "Return"})]])
async def test_the_read_after_a_live_action_changes_no_question(calls, scoped):
    asked_with = []
    for plain in (True, False):
        steps = in_terminal(scope=OneApp("Terminal") if scoped else EveryApp())
        for name, args in calls:
            await steps.step("Work", _live(name, scoped, plain, **args))
        asked_with.append(list(steps.questions))
    assert asked_with[0] == asked_with[1] != []


CHOSEN = "print([l for l in app.read(window=0).text.splitlines() if 'x' in l])"


@pytest.mark.parametrize("sends, asked", [
    (['app.type_text("ls", window=0)', 'app.press_key("Enter", window=0)'], 1),  # what was agreed to, and its Enter
    (['app.type_text("ls\\n", window=0)'], 1), (['app.press_key("Enter", window=0)'], 1),
    (['app.type_text("ls", window=0)', 'app.press_key("Enter", window=0)', 'app.press_key("Enter", window=0)'], 2)])
async def test_a_command_is_asked_about_the_same_whatever_the_code_does_with_what_it_read(sends, asked):
    questions = []
    for shown in ("print(app.read(window=0))", CHOSEN):
        steps = in_terminal()
        for code in sends:
            await steps.step("Work", f'app = computer.app("Terminal")\n{code}\n{shown}')
        questions.append(list(steps.questions))
    assert questions[0] == questions[1] and len(questions[0]) == asked


@pytest.mark.parametrize("typed", [
    'if app.read(window=0).text:\n    app.type_text("ls", window=0)', '[app.type_text("ls", window=0) for _ in range(2)]',
    'for _ in range(2):\n    app.type_text("ls", window=0)', 'app.read(window=0).text and app.type_text("ls", window=0)',
    'try:\n    app.type_text("ls", window=0)\nexcept Exception as e:\n    print(e)',
    'app.type_text("ls", window=0)\ntry:\n    app.read(window=0)\nexcept Exception as e:\n    print(e)',
    'assert app.read(window=0).text, app.type_text("ls", window=0)', 'x: app.type_text("ls", window=0) = 1'])
async def test_the_enter_after_text_that_may_not_be_there_once_is_asked_about(typed):
    steps = in_terminal()
    await steps.step("Work", f'app = computer.app("Terminal")\n{typed}\n{CHOSEN}')
    assert len(steps.questions) == 1 and "the code decides" in steps.questions[0]
    await steps.step("Work", 'app.press_key("Enter", window=0)')
    assert len(steps.questions) == 2


async def test_a_text_that_only_a_failure_types_is_not_shown_as_part_of_the_command():
    steps = in_terminal()
    await steps.step("Work", 'app = computer.app("Terminal")\napp.type_text("rm x", window=0)\n'
                             'assert app.read(window=0).text, app.type_text(" --dry-run", window=0)\napp.press_key("Enter", window=0)')
    (question,) = steps.questions
    assert "the code decides" in question and "rm x --dry-run" not in question


def straight(code):
    from openskydive_bridge.code_apps import CodeApps
    from openskydive_bridge.runs_commands import _straight

    return _straight(CodeApps().read(code))


@pytest.mark.parametrize("tried", [
    "app.type_text('rm')", "text = 'rm'", "(text := 'rm')", "go()", "exec('x')", "[app.read() for a in b]", "app.read(lambda: 1)", "getattr(app, 'x')()",
    "import os", "for a in b: app.read()", "del text", "read()"])
@pytest.mark.parametrize("where", ["try:\n    {}\nexcept ValueError:\n    raise\n    SAY", "try:\n    app.read()\nexcept ValueError:\n    {}\n    raise\n    SAY",
                                   "try:\n    app.read()\nexcept ValueError:\n    raise\n    SAY\nelse:\n    {}",
                                   "try:\n    app.read()\nexcept ValueError:\n    raise\n    SAY\nfinally:\n    {}"])
def test_code_that_may_go_two_ways_is_straight_only_when_it_just_reads(tried, where):
    where = where.replace("SAY", "print('Window 2 is not a window of this app now, so the whole app is read.')")
    assert not straight(where.format(tried)) and straight(where.format("app.read()"))


@pytest.mark.parametrize("read", [False, True])
@pytest.mark.parametrize("more, shown", [({"enter": True}, "ls⏎rm -rf x⏎"), ({"element": 7}, "ls⏎rm -rf x")])
async def test_the_lines_the_live_model_pastes_into_a_terminal_are_the_ones_agreed_to(monkeypatch, read, more, shown):
    from openskydive_bridge.live_brain import translate

    monkeypatch.setattr("openskydive_bridge.live_brain.sys.platform", "linux")
    steps = in_terminal(apps=Apps(commands=names(["Terminal"]), others=names(["Notes"]), front_name="Notes"))
    await steps.step("List the apps", "print(computer.list_apps())")
    steps.authorize.step_ended("tool_result", {"result": 'app=1 "Terminal" (running) · 1 window "~"'})
    code = translate("type", {"app": 1, "title": "Go", "text": "ls\nrm -rf x", **more}, None, read=read, window=2)["code"]
    assert "raise ComputerUseError" in code
    assert isinstance(await steps.step("Go", code), Call)
    assert len(steps.questions) == 1 and steps.questions[0].startswith(f'Run in Terminal: "{shown}" (some programs')
    assert steps.authorize.agreed_paste(code) == "ls\nrm -rf x"


async def test_the_enter_after_text_that_the_live_model_typed_is_not_asked_about_again(monkeypatch):
    from openskydive_bridge.live_brain import translate

    monkeypatch.setattr("openskydive_bridge.live_brain.sys.platform", "linux")
    steps = in_terminal()
    for name, args in (("type", {"text": "ls"}), ("key", {"key": "Return"})):
        code = translate(name, {"app": 1, "title": "Go", **args}, None)["code"].replace("computer.app(1)", 'computer.app("Terminal")')
        assert isinstance(await steps.step("Go", code), Call)
    assert steps.questions == ['Run in Terminal: "ls"?']


@pytest.mark.parametrize("line", [
    "if not went.detail.endswith('x'):\n    app.type_text('rm')", "if not went.detail.endswith('x'):\n    raise ComputerUseError({'a': app.type_text('rm')})",
    "if not went.detail.endswith('x'):\n    raise ComputerUseError({'a': 1})\nelse:\n    app.type_text('rm')"])
def test_a_line_that_stops_the_step_is_straight_only_with_no_input_in_it(line):
    assert straight("went = app.paste('ls')\nif not went.detail.endswith('x'):\n    raise ComputerUseError({'a': 1})")
    assert not straight("went = app.paste('ls')\n" + line)


@pytest.mark.parametrize("handled", ["print(gone)", "if 'busy' in str(gone):\n        raise\n    print(gone)", "raise"])
def test_a_try_of_the_model_s_own_does_not_let_the_enter_after_it_go_unasked(handled):
    assert not straight("app.type_text('ls')\ntry:\n    app.read(window=2)\nexcept ComputerUseError as gone:\n    " + handled)


@pytest.mark.parametrize("ended, asked", [("Tree: unchanged", 1), ("Window 2 is not a window of this app now, so the whole app is read.\nTree: full", 2)])
async def test_an_enter_is_asked_about_when_the_window_with_the_agreed_text_has_closed(ended, asked):
    from openskydive_bridge.jiuwen_agent import JiuwenAgent
    from openskydive_bridge.live_brain import _read

    steps, agent = in_terminal(), JiuwenAgent({})
    agent._authorize = steps.authorize

    async def call(name, inputs):
        return SimpleNamespace(success=True, error=None, data={"content": f"Action [dispatched]: #1 Window 2 / key.\n{ended}"})

    for act in ('app.type_text("ls")', 'app.press_key("Return")'):
        code = f'app = computer.app("Terminal")\n{act}\n{_read(2)}'
        assert isinstance(await screen({"title": "List", "code": code}, steps.authorize, element_check=steps._check), Call)
        await agent._limited_call(call, "computer_use", {"title": "List", "code": code})
        steps.authorize.step_ended("tool_result", {"result": ""})
    assert len(steps.questions) == asked


async def test_a_close_question_includes_a_command_in_the_same_step() -> None:
    steps = in_terminal(confirm=True)
    await steps.step("Close Notes", 'computer.app("Notes").close_window(0)\ncomputer.app("Terminal").type_text("pwd\\n")')
    question, = steps.questions
    assert "Notes" in question and "Terminal" in question and "pwd" in question
