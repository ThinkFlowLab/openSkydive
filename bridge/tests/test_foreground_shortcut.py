"""One foreground shortcut per confirmation."""

import re
import time
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from openskydive_bridge import authorizer, foreground
from openskydive_bridge.arbiter import pause_button, resume_button
from openskydive_bridge.gate import Gate
from openskydive_bridge.scope import OneApp
from openskydive_bridge.driver import _key_options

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
async def test_one_question_names_the_key_and_app_even_with_confirmations_off(windows, code, chord, shown, confirm):
    allow, _, questions = authorizer_for(confirm=confirm)
    allow.app_is(2, "Chrome")
    assert await allow("Continue", code) is None
    [question] = questions
    assert "chrome" in question and shown in question and "keyboard" in question
    assert _key_options(allow, code)["front_keys"] == {"chord": chord, "window": "17:33"}
    assert "front_keys" not in _key_options(allow, code)


@pytest.mark.parametrize("last", [None, ("chrome", "17:34"), ("chrome", "18:33")])
async def test_a_change_of_focus_refuses_the_shortcut(windows, last):
    windows.side_effect = [FRONT, last]
    allow, _, questions = authorizer_for()
    assert await allow("Continue", CODE)
    assert len(questions) == 1
    assert "front_keys" not in _key_options(allow, CODE)


async def test_unknown_focus_refuses_without_a_question(windows):
    windows.return_value = None
    allow, _, questions = authorizer_for()
    assert await allow("Continue", CODE)
    assert not questions
    assert not allow.front_keys(CODE)


async def test_refusal_never_grants_keyboard_access(windows, monkeypatch):
    allow, _, questions = authorizer_for()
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


async def test_checked_plan_save_still_needs_its_own_permission(windows):
    allow, _, questions = authorizer_for()
    code = 'computer.app("Notes").press_key("ctrl+s", window=0, observe="none")'
    assert await allow("Save", code, quick=True) is None
    assert len(questions) == 1 and "Ctrl+S" in questions[0]
    assert allow.front_keys(code) == {"chord": "ctrl+s", "window": "17:33"}


async def test_a_bar_that_keeps_focus_prevents_input(windows, monkeypatch):
    allow, _, questions = authorizer_for()
    monkeypatch.setattr(allow, "_bar_let_go", AsyncMock(side_effect=[True, False]))
    assert await allow("Continue", CODE)
    assert len(questions) == 1 and not allow.front_keys(CODE)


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


async def test_pause_after_permission_cancels_the_press(windows, monkeypatch):
    allow, arbiter, questions = authorizer_for()

    async def pause_and_resume():
        arbiter.signal(pause_button("Paused"))
        arbiter.signal(resume_button())

    monkeypatch.setattr(allow, "_hands_off_first", pause_and_resume)
    assert await allow("Continue", CODE) == authorizer.INTERRUPTED
    assert len(questions) == 1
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


@pytest.mark.parametrize("program", ["notepad", "Code", "explorer"])
async def test_other_programs_still_get_one_after_a_yes(windows, program):
    windows.return_value = (program, "17:33")
    allow, _, questions = authorizer_for()
    assert await allow("Save", CODE) is None
    assert len(questions) == 1 and _key_options(allow, CODE)["front_keys"] == {"chord": "ctrl+a", "window": "17:33"}


async def test_a_terminal_pane_that_opens_while_the_question_waits_stops_the_shortcut(windows):
    windows.return_value = ("Code", "17:33")
    states = [KNOWN, Apps(commands=frozenset({"code"}), front=Kind.COMMANDS)]
    allow, _, questions = authorizer_for(runs_commands=lambda: states[min(len(questions), 1)])
    assert await allow("Save", CODE) is not None
    assert len(questions) == 1 and not allow.front_keys(CODE)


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
        "question": {"code": "ask.shortcut", "values": {"app": "chrome", "keys": "Ctrl+W", "step": "Close tab"}},
        "keys": "Ctrl+W", "does": {"code": "shortcut.closes", "values": {}}}}


PASTE = 'computer.app("Chrome").element(3).paste("one\\ntwo")'


@pytest.mark.parametrize("code, keys", (
    (PASTE, False), (f'{PASTE}\ncomputer.app("Chrome").press_key("Return")', True), ('put = computer.app("Chrome").paste\nput("a")', False),
))
async def test_a_paste_names_the_window_in_front_and_asks_nothing(windows, code, keys):
    allow, _, questions = authorizer_for()
    assert await allow("Fill in", code) is None
    assert _key_options(allow, code)["front_keys"] == {"keys": keys, "paste": "17:33"}
    assert not questions and not isinstance(allow.front_keys(code), dict)


async def test_a_name_an_earlier_step_left_may_paste_too(windows):
    allow, _, _ = authorizer_for()
    assert await allow("Keep it", 'put = computer.app("Chrome").paste') is None
    assert await allow("Fill in", 'put("a")') is None
    assert allow.front_keys('put("a")') == {"keys": True, "paste": "17:33"}


async def test_a_step_without_a_paste_reads_no_window(windows):
    allow, _, _ = authorizer_for()
    assert await allow("Type", 'computer.app("Chrome").type_text("paste")') is None
    windows.assert_not_called()


async def test_a_paste_is_for_its_own_step_until_a_pause_or_a_new_instruction(windows):
    allow, _, _ = authorizer_for()
    assert await allow("Fill in", PASTE) is None
    assert not allow.front_keys(PASTE.replace("two", "three")) and not allow.front_keys(PASTE)
    assert await allow("Fill in", PASTE) is None
    allow._confirmations.withdraw()
    assert not allow.front_keys(PASTE)
    assert await allow("Fill in", PASTE) is None
    assert await allow("Look", 'computer.app("Chrome").read()') is None
    assert not allow.front_keys(PASTE)


async def test_the_bar_or_an_unknown_window_in_front_gets_no_paste_and_the_step_goes_on(windows, monkeypatch):
    """The driver then sends the paste to a window at the back, or refuses."""
    allow, _, _ = authorizer_for()
    windows.return_value = None
    assert await allow("Fill in", PASTE) is None and not allow.front_keys(PASTE)
    windows.return_value = FRONT
    monkeypatch.setattr(allow, "_bar_let_go", AsyncMock(return_value=False))
    assert await allow("Fill in", PASTE) is None and not allow.front_keys(PASTE)


@pytest.mark.parametrize("limit", ("one app", "background", "hands", "system"))
async def test_where_the_keyboard_is_not_for_the_agent_no_window_is_read_for_a_paste(windows, monkeypatch, limit):
    allow, _, _ = authorizer_for()
    match limit:
        case "one app":
            allow._gate = Gate("act", OneApp("Chrome"), confirm=False)
        case "background":
            monkeypatch.setenv("OPENSKYDIVE_BACKGROUND_INPUT", "1")
        case "hands":
            allow._hands_only_taking_over = True
        case "system":
            monkeypatch.setattr(authorizer.sys, "platform", "darwin")
    await allow("Fill in", PASTE)
    windows.assert_not_called()
    assert not allow.front_keys(PASTE)
