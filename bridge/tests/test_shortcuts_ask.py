"""A shortcut that sends, closes, quits or deletes asks first, whatever the step's title says, and says what it does."""

import pytest

from openskydive_bridge import chords
from openskydive_bridge.chords import RISKY_CHORDS
from openskydive_bridge.confirmation import allow_for
from openskydive_bridge.gate import Gate
from openskydive_bridge.messages import Message
from openskydive_bridge.real_agent import Call
from openskydive_bridge.scope import EveryApp, OneApp

from .driven_tasks import DrivenTasks
from .test_always_ask import authorizer_for
from .test_terminal_input_asks import Steps

TITLE = "Go on with the note"
BOUND = 'app = computer.app("Notes")\n'


async def asked(*steps: str, title: str = TITLE, read_apps: bool = True, element: str = "text area Note", **options) -> list[str]:
    """The questions of the last of these steps, all in one task."""
    run = Steps(element, **options)
    if not read_apps:
        run.authorize, _, run.questions = authorizer_for()
        run.authorize._gate = Gate("act", EveryApp())  # noqa: SLF001
    for code in steps:
        run.questions.clear()
        assert isinstance(outcome := await run.step(title, code), Call), outcome
    return run.questions


# --- which keys --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("read_apps", (True, False))
@pytest.mark.parametrize("chord", RISKY_CHORDS)
async def test_each_shortcut_of_the_table_asks_once_and_says_what_it_does(chord, read_apps):
    [question] = await asked(f'computer.app("Notes").press_key("{chord}")', read_apps=read_apps)
    assert question.startswith(f"{TITLE}? ") and str(RISKY_CHORDS[chord]) in question


@pytest.mark.parametrize("chord", (
    "ctrl+enter", "Ctrl+Enter", "CTRL+RETURN", " ctrl + return ", "control+enter", "cmd+enter", "command+return", "win+enter",
    "windows+q", "Windows+Return", "meta+w", "alt+F4", "option+f4", "ctrl+W", "shift+del", "shift+Delete", "alt+cmd+esc",
    "shift+super+BackSpace", "Shift+Cmd+Q", "hyper+x", "fn+ctrl+w", "ctrl+", "+w"))
async def test_other_spellings_ask_too_and_so_does_one_that_cannot_be_read(chord):
    assert len(await asked(f'computer.app("Notes").press_key("{chord}")')) == 1


@pytest.mark.parametrize("chords_of, does", (
    (("ctrl+shift+w", "Cmd+Shift+W"), "closes the window with all its tabs"), (("ctrl+F4",), "closes the tab or document"),
    (("win+ctrl+f4",), "closes the virtual desktop"), (("ctrl+shift+q", "cmd+option+q"), "quits the app"),
    (("cmd+option+shift+esc",), "forces the app in front to quit"), (("cmd+shift+d",), "sends (mail, chat)"),
    (("ctrl+shift+enter", "cmd+shift+enter"), "sends (mail, chat)"),
    (("alt+s",), "sends in Outlook; elsewhere it may press a button such as Save"),
    (("ctrl+shift+d",), "discards a draft or deletes a conversation (mail)"), (("cmd+option+j",), "erases the junk mail (Mail)"),
    (("shift+backspace",), "deletes without the Recycle Bin"), (("cmd+shift+del",), "empties the Trash"),
    (("cmd+option+shift+del",), "empties the Trash without asking")))
async def test_known_shortcuts_of_mail_browsers_and_systems_ask(chords_of, does):
    for chord in chords_of:
        [question] = await asked(f'computer.app("Notes").press_key("{chord}")')
        assert question.endswith(f" {does}."), chord


@pytest.mark.parametrize("chord", ("ctrl+d", "cmd+d", "ctrl+backspace", "cmd+l", "cmd+shift+h", "ctrl+shift+h",
                                   "cmd+option+backspace", "enter", "a", "+", "ctrl++", "ctrl+a", "cmd+c", "ctrl+s", "ctrl+n", "ctrl+tab", "shift+tab", "Page_Down",
                                   "backspace", "f4", "escape", "cmd+f", "ctrl+shift+n"))
async def test_other_keys_ask_nothing(chord):
    assert await asked(f'computer.app("Notes").press_key("{chord}")') == []


def test_every_spelling_that_the_driver_takes_for_one_of_them_is_known():
    validation = pytest.importorskip("computer_use.protocol.validation")
    modifiers = ("super", "cmd", "command", "meta", "win", "windows", "ctrl", "control", "alt", "option", "opt", "shift")
    keys = {*validation._CANONICAL_KEY_NAMES, *validation._WINDOWS_ALIASES, *"dejqsw"}  # noqa: SLF001
    names = {"Return": "return", "BackSpace": "backspace", "Delete": "delete", "Escape": "escape", "F4": "f4"}
    checked = 0
    for system in ({"windows": True}, {"macos": True}, {}):
        for first in modifiers:
            for second in ("", *modifiers):
                for key in keys:
                    written = "+".join(part for part in (first, second, key) if part)
                    try:
                        *held, last = validation.normalize_key(written, **system).split("+")
                    except ValueError:
                        continue
                    chord = "+".join([m for m in ("super", "ctrl", "alt", "shift") if m in held] + [names.get(last, last)])
                    if chord in RISKY_CHORDS:
                        checked += 1
                        assert chords.what_it_does(written) == RISKY_CHORDS[chord], written
    assert checked > 100


# --- how the code presses it ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("code", (
    BOUND + 'app.press_key("ctrl+w", window=1)',
    BOUND + 'app.press_key(key="ctrl+w")',
    BOUND + 'app.element(7).press_key("ctrl+w")',
    BOUND + 'field = app.element(7)\nfield.press_key("ctrl+w")',
    BOUND + 'keys = "ctrl+w"\napp.press_key(keys)',
    BOUND + 'for keys in ["ctrl+a", "ctrl+w"]:\n    app.press_key(keys)',
    BOUND + 'KEYS = {"close": "ctrl+w"}\napp.press_key(KEYS["close"])',
    BOUND + '[app.press_key(k) for k in ("a", "ctrl+w")]',
    BOUND + 'app.press_key("ctrl+w" if app.read().text else "a")',
    BOUND + 'app.press_key(f"ctrl+{chr(119)}")',
    BOUND + 'app.press_key("ctrl+" + "w")',
    BOUND + 'app.press_key("+".join(["ctrl", "w"]))',
    BOUND + 'app.press_key(*["ctrl+w"])',
    BOUND + 'app.press_key(**{"key": "ctrl+w"})',
    BOUND + 'app.press_key(app.read().text)',
    BOUND + 'press = app.press_key\npress("ctrl+w")',
    BOUND + 'def close():\n    app.press_key("ctrl+w")\nclose()',
    BOUND + 'def press(keys):\n    app.press_key(keys)\npress("ctrl+w")',
    BOUND + '(lambda: app.press_key("ctrl+w"))()',
    BOUND + 'if False:\n    pass\nelse:\n    app.press_key("ctrl+w")',
    BOUND + 'try:\n    app.press_key("a")\nexcept Exception:\n    app.press_key("ctrl+w")',
))
async def test_however_the_code_presses_it_it_asks_once(code):
    assert len(await asked(code)) == 1


@pytest.mark.parametrize("read_apps", (True, False))
@pytest.mark.parametrize("before, code", (
    (BOUND + 'keys = "ctrl+w"', "app.press_key(keys)"),
    (BOUND + 'keys = ["a", "ctrl+w"]', "for k in keys:\n    app.press_key(k)"),
    (BOUND + "press = app.press_key", 'press("ctrl+w")'),
    (BOUND + 'def close():\n    app.press_key("ctrl+w")', "close()"),
    (BOUND + 'held = [app.press_key]', 'held[0]("ctrl+w")'),
    (BOUND + 'app.press_key("ctrl+w")', 'app.press_key("ctrl+w")'),
))
async def test_a_name_or_a_yes_of_an_earlier_step_lets_nothing_through(before, code, read_apps):
    assert len(await asked(before, code, read_apps=read_apps)) == 1


@pytest.mark.parametrize("before, code", (
    (BOUND + 'keys = "ctrl+a"', "app.press_key(keys)"),
    (BOUND + 'def mark():\n    app.press_key("ctrl+a")', "mark()"),
    (BOUND + "click = app.element(7).click", "click()"),
    (BOUND + 'for k in ("a", "b"):\n    app.press_key(k)', 'app.type_text("ctrl+w")'),
    (BOUND + '"press ctrl+w to close"', 'print("app.press_key(\\"ctrl+w\\")")'),
))
async def test_what_presses_none_of_them_asks_nothing(before, code):
    assert await asked(before, code) == []


async def test_a_name_from_before_this_task_may_press_any_key():
    from openskydive_bridge.kept_names import KeptNames

    kept = KeptNames()
    kept.note(BOUND + "press = app.press_key")
    for runs_commands in (None, lambda: Steps("x").apps):
        authorize, _, questions = authorizer_for(confirm=True, runs_commands=runs_commands)
        authorize.keep_names_in(kept)
        assert await authorize(TITLE, 'press("ctrl+w")') is None
        assert len(questions) == 1


# --- one question, and only where questions are asked --------------------------------------------------------------------

@pytest.mark.parametrize("title, code, begins", (
    ("Send the mail", BOUND + 'app.press_key("cmd+enter")', "Send the mail? "),
    (TITLE, 'computer.click(target=computer.app("Notes").element(7))\ncomputer.press_key("cmd+enter")',
     "Take over your mouse and keyboard to go on with the note? "),
))
async def test_a_step_that_asks_anyway_asks_once_and_names_the_shortcut(title, code, begins):
    [question] = await asked(code, title=title)
    assert question.startswith(begins) and "sends (mail, chat)" in question


async def test_in_a_terminal_the_one_question_has_the_command_and_what_the_shortcut_does():
    [question] = await asked('computer.app("Terminal").press_key("ctrl+w")')
    assert "Terminal" in question and "closes the window or tab" in question


async def test_two_shortcuts_are_both_named_and_one_twice_only_once():
    [question] = await asked(BOUND + 'app.press_key("ctrl+enter")\napp.press_key("ctrl+w")\napp.press_key("ctrl+w")')
    assert question.count("sends (mail, chat)") == 1 and question.count("closes the window or tab") == 1


async def test_keys_that_cannot_be_read_are_said_to_be_so():
    [question] = await asked(BOUND + "app.press_key(app.read().text)")
    assert question == f"{TITLE}? It may press keys that cannot be shown before it runs."


async def test_the_question_has_its_code_for_the_page():
    [question] = await asked('computer.app("Notes").press_key("ctrl+w")')
    assert question.say == {"code": "ask.presses", "values": {
        "question": f"{TITLE}?", "keys": "Ctrl+W", "does": {"code": "shortcut.closes", "values": {}}}}


async def test_a_plans_step_that_is_marked_risky_asks_once_and_names_the_shortcut():
    authorize, _, questions = authorizer_for(confirm=True)
    assert await authorize(TITLE, 'computer.app("Notes").press_key("ctrl+w")', risky=True) is None
    assert questions == [f"{TITLE}? Ctrl+W closes the window or tab."]


@pytest.mark.parametrize("title, keys, word", (
    ("Send the mail", {"ctrl+enter"}, "Send"), (TITLE, {"ctrl+enter"}, "Allow"), (TITLE, {"a"}, "Go"),
    (Message("step.closeTab"), {"ctrl+w"}, "Close")))
def test_the_button_has_the_titles_verb_only_where_that_is_what_the_step_does(title, keys, word):
    assert allow_for(title, chords.asked_about([frozenset(keys)])) == word


@pytest.mark.parametrize("platform, shown", (("darwin", "Cmd+Enter"), ("win32", "Win+Enter"), ("linux", "Super+Enter")))
def test_keys_are_written_as_on_the_persons_keyboard(platform, shown):
    assert chords.shown_chord("super+return", platform) == shown
    assert chords.shown_chord("alt+f4", platform) == "Alt+F4" and chords.shown_chord("super+alt+escape", platform).endswith("+Alt+Esc")


async def test_a_shortcut_that_cannot_be_read_is_shown_as_it_is_written():
    [question] = await asked('computer.app("Notes").press_key("hyper+x")')
    assert question == f"{TITLE}? It presses 'hyper+x', a shortcut that openSkydive cannot read."


async def test_with_the_questions_off_it_asks_nothing():
    assert await asked('computer.app("Notes").press_key("ctrl+w")', confirm=False) == []


async def test_private_mode_dry_run_and_guide_stay_as_they_are():
    run = Steps("text area Note", scope=OneApp("Notes"))
    assert "Private mode" in await run.step(TITLE, 'computer.app("Mail").press_key("ctrl+w")') and run.questions == []
    for mode in ("dry", "guide"):
        run = Steps("text area Note")
        run.authorize._gate = Gate(mode, EveryApp())  # noqa: SLF001
        assert "Not run" in await run.step(TITLE, 'computer.app("Notes").press_key("ctrl+w")') and run.questions == []


@pytest.mark.parametrize("code, asks", (('computer.app("Notes").press_key("ctrl+w")', True), ('computer.app("Notes").press_key("a")', False)))
@pytest.mark.parametrize("read_apps", (True, False))
async def test_a_plan_is_told_beforehand_that_it_would_ask(code, asks, read_apps):
    run = Steps("text area Note")
    if not read_apps:
        run.authorize, _, run.questions = authorizer_for(confirm=True)
    assert await run.authorize.asks(TITLE, code) is asks and run.questions == []


async def test_another_agents_step_asks_too_and_each_time():
    driven = DrivenTasks()
    code = 'computer.app("Notes").press_key("ctrl+w")'
    driven.desk.computer.press_key = lambda *_: None
    assert (await driven.task("act", code, code, allow=True))[0] == ["ran", "ran"]
    assert len(driven.of("confirm")) == 2 and (await driven.task("act", code))[0] == ["asked"]
    await driven.session.close()


async def test_a_no_runs_nothing():
    run = Steps("text area Note")
    run.authorize._ask = _says_no  # noqa: SLF001
    assert "Skip" in await run.step(TITLE, 'computer.app("Notes").press_key("ctrl+w")')


async def _says_no(*_: object) -> bool:
    return False
