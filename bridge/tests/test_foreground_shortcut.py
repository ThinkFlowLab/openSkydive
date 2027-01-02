"""One foreground shortcut per permission, after one question in Safe mode and none in Normal mode."""

import re
import time
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from openskydive_bridge import authorizer, foreground
from openskydive_bridge.arbiter import pause_button, resume_button
from openskydive_bridge.chords import _NOT_APPROVED, SHORTCUT_ALONE, refused_with_other_code
from openskydive_bridge.gate import Gate
from openskydive_bridge.scope import OneApp
from openskydive_bridge.driver import _key_options
from openskydive_bridge.plan_steps import read_plan, step_code

from openskydive_bridge.runs_commands import UNREAD, Apps, Kind, names
from openskydive_bridge.runs_commands_fixed import WINDOWS_OTHER_SCREENS, WINDOWS_TERMINAL_WINDOWS, WINDOWS_TERMINALS

from . import test_always_ask
from .test_terminal_input_asks import asked_or_not_run

CODE = 'computer.app("Chrome").press_key("ctrl+a", window=1)'
FRONT = ("chrome", "17:33")
KNOWN = Apps(others=frozenset({"chrome", "notepad", "notes"}), hosts=frozenset({"code", "explorer"}), commands=frozenset({"cmd", "windowsterminal"}),
             other_screens=frozenset({"mstsc", "vmware"}))


def authorizer_for(confirm=False, runs_commands=lambda: KNOWN):
    return test_always_ask.authorizer_for(confirm=confirm, runs_commands=runs_commands)


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(authorizer.sys, "platform", "win32")
    reader = Mock(return_value=FRONT)
    monkeypatch.setattr(foreground, "shortcut_window", reader)
    return reader


@pytest.mark.parametrize("code,chord,shown", [
    (CODE, "ctrl+a", "Ctrl+A"),
    (CODE.replace("ctrl+a", "ctrl++"), "ctrl++", "Ctrl++"),
    ('app.press_key(key="Ctrl+Enter", window=2)', "Ctrl+Enter", "Ctrl+Enter"),
    ('app = computer.app(2)\napp.press_key("alt+shift+f8")', "alt+shift+f8", "Alt+Shift+F8"),
])
@pytest.mark.parametrize("confirm", [False, True])
async def test_one_question_names_the_key_and_app_where_one_is_due(windows, code, chord, shown, confirm):
    allow, _, questions = authorizer_for(confirm=confirm)
    allow.app_is(2, "Chrome")
    assert await allow("Continue", code) is None
    assert len(questions) == (confirm or chord == "Ctrl+Enter")
    assert all("chrome" in question and shown in question and "keyboard" in question for question in questions)
    assert _key_options(allow, code)["front_keys"] == {"chord": chord, "window": "17:33"}
    assert "front_keys" not in _key_options(allow, code)


@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("last", [None, ("chrome", "17:34"), ("chrome", "18:33")])
async def test_a_change_of_focus_refuses_the_shortcut(windows, last, confirm):
    windows.side_effect = [FRONT, last]
    allow, _, questions = authorizer_for(confirm=confirm)
    assert await allow("Continue", CODE) == authorizer.SHORTCUT_REFUSED and "No shortcut was sent" in authorizer.SHORTCUT_REFUSED
    assert len(questions) == confirm
    assert "front_keys" not in _key_options(allow, CODE)


async def test_unknown_focus_refuses_without_a_question(windows):
    windows.return_value = None
    allow, _, questions = authorizer_for()
    assert await allow("Continue", CODE)
    assert not questions
    assert not allow.front_keys(CODE)


async def test_refusal_never_grants_keyboard_access(windows, monkeypatch):
    allow, _, questions = authorizer_for(confirm=True)
    answer = allow._confirmations.answer
    monkeypatch.setattr(allow._confirmations, "answer", lambda name, yes: answer(name, False))
    assert await allow("Continue", CODE)
    assert len(questions) == 1
    assert not allow.front_keys(CODE)


async def test_permission_lapses_on_a_new_instruction_or_a_different_call(windows):
    allow, _, _ = authorizer_for()
    assert await allow("Continue", CODE) is None
    assert not allow.front_keys(CODE.replace("ctrl+a", "ctrl+x"))
    assert not allow.front_keys(CODE)
    assert await allow("Continue", CODE) is None
    allow._confirmations.withdraw()
    assert not allow.front_keys(CODE)


@pytest.mark.parametrize("code", [
    CODE + "\n" + CODE, "for item in items:\n    app.press_key('ctrl+a')",
    "app.press_key(\"bogus+x\")",
    'app.press_key("ctrl+a", window=select())', 'computer.press_key("ctrl+a")',
    'app.press_key("alt+tab")', 'app.press_key("ctrl+alt+delete")',
    'app.element(2).press_key("ctrl+a")', 'app.press_key(keys)',
])
async def test_only_a_single_literal_app_press_can_get_a_window_grant(windows, code):
    allow, _, _ = authorizer_for()
    await allow("Continue", code)
    assert not isinstance(allow.front_keys(code), dict)
    windows.assert_not_called()


async def test_the_bridge_and_background_mode_never_ask_for_a_foreground_shortcut(windows):
    allow, _, questions = authorizer_for()
    assert await allow("Continue", CODE, bridge_owned=True) is None
    assert not isinstance(allow.front_keys(CODE), dict)
    allow._hands_only_taking_over = True
    assert await allow("Continue", CODE) is None
    assert not allow.front_keys(CODE)
    assert not questions
    windows.assert_not_called()


@pytest.mark.parametrize("confirm", [False, True])
async def test_checked_plan_save_still_needs_its_own_permission(windows, confirm):
    allow, _, questions = authorizer_for(confirm=confirm)
    code = 'computer.app("Notes").press_key("ctrl+s", window=0, observe="none")'
    assert await allow("Save", code, quick=True) is None
    assert len(questions) == confirm and all("Ctrl+S" in question for question in questions)
    assert allow.front_keys(code) == {"chord": "ctrl+s", "window": "17:33"}


@pytest.mark.parametrize("code, told", [
    ('app = computer.app("N")\napp.click(at=(1, 2))\napp.press_key("ctrl+a", window=w)', True),
    ('app = computer.app("N")\nfield = app.element(5)\nfield.press_key("ctrl+a")', False),
    ('app = computer.app("N")\nfor f in [app.element(5)]:\n    f.press_key("ctrl+a")', False),
    ('app = computer.app("N")\nfield = app.element(5)\nfield.click()\napp.press_key("ctrl+a", window=0)', True)])
def test_only_a_press_on_the_app_gets_the_advice(code, told):
    """The driver takes the user's yes for a press on the app, not for one on an element."""
    assert refused_with_other_code(code, _NOT_APPROVED) == (SHORTCUT_ALONE if told else None)


@pytest.fixture
def breaks_allowed(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.plan_steps.sys.platform", "win32")


@pytest.mark.parametrize("confirm", [False, True])
async def test_the_plan_for_a_new_text_file_can_get_each_of_its_shortcuts_approved(windows, breaks_allowed, confirm):
    """(Windows 12-28) In one call Ctrl+N, the text and Ctrl+S get no permission: the driver refused them, and the file took 74 s."""
    windows.return_value = ("notepad", "17:33")
    tree = ('Window 0: "Untitled - Notepad", App: "Notepad"; window=0\nTree: full\n0 window Untitled - Notepad\n'
            "\t2 document (text-input, reports focus) Text editor")
    changes = {"kind": "screen_change"}
    plan = read_plan({"app": "Notepad", "steps": [
        {"kind": "key", "title": "Open a new tab", "text": "ctrl+n", "window": 0, "expect": changes},
        {"kind": "type", "title": "Type the text", "text": "hello world", "window": 0, "expect": {"kind": "none"}},
        {"kind": "key", "title": "Save the file", "text": "ctrl+s", "window": 0, "expect": changes}]}, tree)
    assert not plan.cut and [step.risk() for step in plan.steps] == [None, None, None]
    allow, _, questions = authorizer_for(confirm=confirm)
    granted = []
    for step in plan.steps:
        code = step_code("Notepad", step)
        assert await allow(step.title, code) is None
        granted.append(_key_options(allow, code).get("front_keys"))
    assert granted == [{"chord": "ctrl+n", "window": "17:33"}, None, {"chord": "ctrl+s", "window": "17:33"}]
    assert len(questions) == 2 * confirm and all(key in question for key, question in zip(("Ctrl+N", "Ctrl+S"), questions))
    lines = read_plan({"app": "Notepad", "steps": [
        {"kind": "key", "title": "Open a new tab", "text": "ctrl+n", "window": 0, "expect": changes},
        {"kind": "type", "title": "Type the text", "text": "\n".join(f"line {n}" for n in range(20)), "window": 0,
         "expect": changes},
        {"kind": "key", "title": "Save the file", "text": "ctrl+s", "window": 0, "expect": changes}]}, tree)
    assert not lines.cut and [step.risk() for step in lines.steps] == [None, None, None]
    together = "\n".join(step_code("Notepad", step) for step in plan.steps)
    assert await allow("Create the file", together) is None
    assert not isinstance(_key_options(allow, together).get("front_keys"), dict) and len(questions) == 2 * confirm


@pytest.mark.parametrize("where", ["act", "one app", "background input", "asks only to take over", "macOS"])
async def test_a_refused_shortcut_is_offered_again_only_where_the_user_can_be_asked(windows, monkeypatch, where):
    allow, _, _ = authorizer_for()
    match where:
        case "one app":
            allow._gate = Gate("act", OneApp("Chrome"), confirm=False)
        case "background input":
            monkeypatch.setenv("OPENSKYDIVE_BACKGROUND_INPUT", "1")
        case "asks only to take over":
            allow._hands_only_taking_over = True
        case "macOS":
            monkeypatch.setattr(authorizer.sys, "platform", "darwin")
    said = "this window cannot receive the shortcut as one unit. The shortcut was not sent. Use its menu or button."
    assert allow.shortcut_refused(f"import time\n{CODE}", said) == (SHORTCUT_ALONE if where == "act" else None)
    # a press on an element is not asked about, also when it stands alone
    assert allow.shortcut_refused('import time\ncomputer.app("Chrome").element(5).press_key("ctrl+s")', said) is None


@pytest.mark.parametrize("confirm", [False, True])
async def test_a_bar_that_keeps_focus_prevents_input(windows, monkeypatch, confirm):
    allow, _, questions = authorizer_for(confirm=confirm)
    monkeypatch.setattr(allow, "_bar_let_go", AsyncMock(side_effect=[True, False]))
    assert await allow("Continue", CODE)
    assert len(questions) == confirm and not allow.front_keys(CODE)


def test_a_caller_with_no_keyboard_authority_never_gets_a_permission():
    assert "front_keys" not in _key_options(object(), CODE)


async def test_risk_and_step_share_the_keyboard_question(windows):
    allow, _, questions = authorizer_for(confirm=True)
    assert await allow("Send the reply", 'app.press_key("ctrl+enter")') is None
    [question] = questions
    assert question.count("?") == 1
    assert "Send the reply" in question and "Ctrl+Enter" in question and "send" in question


@pytest.mark.parametrize("private", [False, True])
async def test_restricted_input_never_reads_the_foreground(windows, monkeypatch, private):
    allow, _, questions = authorizer_for()
    if private:
        allow._gate = Gate("act", OneApp("Chrome"), confirm=False)
    else:
        monkeypatch.setenv("OPENSKYDIVE_BACKGROUND_INPUT", "1")
    windows.return_value = ("Other", "14:77")
    await allow("Continue", CODE)
    windows.assert_not_called()
    assert not questions
    assert not allow.front_keys(CODE)


@pytest.mark.parametrize("confirm", [False, True])
async def test_pause_after_permission_cancels_the_press(windows, monkeypatch, confirm):
    allow, arbiter, questions = authorizer_for(confirm=confirm)

    async def pause_and_resume():
        arbiter.signal(pause_button("Paused"))
        arbiter.signal(resume_button())

    monkeypatch.setattr(allow, "_hands_off_first", pause_and_resume)
    assert await allow("Continue", CODE) == authorizer.INTERRUPTED
    assert len(questions) == confirm
    assert not allow.front_keys(CODE)


async def test_a_terminal_gets_no_shortcut_and_no_question(windows):
    windows.return_value = ("terminal", "8:46")
    note = await asked_or_not_run('computer.app("Terminal").press_key("Ctrl+Shift+V")', confirm=False)
    assert note == authorizer.SHORTCUT_WITHHELD


@pytest.mark.parametrize("typed", [False, True], ids=["a model's step", "a typed command"])
@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("program, apps", [
    ("cmd", KNOWN), ("WindowsTerminal", KNOWN), ("Code", Apps(commands=frozenset({"code"}), hosts=frozenset())),
    ("ping", Apps(front=Kind.COMMANDS, others=frozenset({"ping"}))), ("mstsc", KNOWN), ("vmware", KNOWN),
    ("CredentialUIBroker", Apps(others=frozenset({"credentialuibroker"}))), ("consent", Apps(others=frozenset({"consent"}))),
    ("LogonUI", Apps(others=frozenset({"logonui"}))), ("nobody-knows", KNOWN), ("chrome", UNREAD), ("chrome", None),
])
async def test_these_programs_get_no_shortcut_whoever_asks_for_it(windows, program, apps, typed, confirm):
    windows.return_value = (program, "17:33")
    allow, _, questions = authorizer_for(confirm=confirm, runs_commands=None if apps is None else lambda: apps)
    for chord in ("ctrl+c", "ctrl+v", "ctrl+enter"):
        code = CODE.replace("ctrl+a", chord)
        assert await allow("Copy the selection", code, as_said=typed) == authorizer.SHORTCUT_WITHHELD
        assert not questions and not isinstance(_key_options(allow, code).get("front_keys"), dict)


def test_the_driver_withholds_shortcuts_from_the_same_programs():
    [patch] = (Path(__file__).resolve().parents[2] / "scripts" / "computer-use-patches").glob("*-send-an-approved-shortcut-to-ordinary-programs-in-front-on-windows.patch")
    lists = dict(re.findall(r"^\+ +static readonly HashSet<string> (Withheld\w+) = [^\n]+\{\n(.*?)^\+ +\};", patch.read_text(encoding="utf-8"), re.M | re.S))
    driver = {kind: names(re.findall(r'"([^"]+)"', text)) for kind, text in lists.items()}
    assert driver["WithheldPrograms"] == WINDOWS_TERMINALS | WINDOWS_OTHER_SCREENS | {"credentialuibroker", "consent", "logonui"}
    assert WINDOWS_TERMINAL_WINDOWS <= driver["WithheldClasses"]


@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("program", ["notepad", "Code", "explorer"])
async def test_other_programs_still_get_one(windows, program, confirm):
    windows.return_value = (program, "17:33")
    allow, _, questions = authorizer_for(confirm=confirm)
    assert await allow("Save", CODE) is None
    assert len(questions) == confirm and _key_options(allow, CODE)["front_keys"] == {"chord": "ctrl+a", "window": "17:33"}


@pytest.mark.parametrize("confirm", [False, True])
async def test_a_terminal_pane_that_opens_before_it_is_sent_stops_the_shortcut(windows, monkeypatch, confirm):
    windows.return_value = ("Code", "17:33")
    states = [KNOWN]
    allow, _, questions = authorizer_for(confirm=confirm, runs_commands=lambda: states[-1])

    async def opens():
        states.append(Apps(commands=frozenset({"code"}), front=Kind.COMMANDS))
    monkeypatch.setattr(allow, "_hands_off_first", opens)  # once the question, where one was due, has its answer
    assert await allow("Save", CODE) is not None
    assert len(questions) == confirm and not allow.front_keys(CODE)


async def test_a_program_that_cannot_be_told_in_time_gets_none(windows, monkeypatch):
    allow, _, questions = authorizer_for(runs_commands=lambda: time.sleep(0.2) or KNOWN)
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.02)
    assert await allow("Save", CODE) == authorizer.SHORTCUT_WITHHELD
    assert not questions and not allow.front_keys(CODE)


async def test_a_plain_key_needs_no_such_permission(windows):
    windows.return_value = ("cmd", "17:33")
    allow, _, questions = authorizer_for()
    assert await allow("Continue", CODE.replace("ctrl+a", "Return")) is None
    assert not questions


async def test_the_window_warning_includes_the_localized_risk(windows):
    allow, _, questions = authorizer_for(confirm=True)
    assert await allow("Close tab", CODE.replace("ctrl+a", "ctrl+w"), risky=True) is None
    [question] = questions
    assert question.say == {"code": "ask.presses", "values": {
        "question": {"code": "ask.shortcut", "values": {"app": "chrome", "keys": "Ctrl+W",
            "step": {"code": "ask.closesUnreadWindow", "values": {"step": "Close tab", "app": "Chrome"}}}},
        "keys": "Ctrl+W", "does": {"code": "shortcut.closes", "values": {}}}}
