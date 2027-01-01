import contextlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from openskydive_bridge import authorizer, chords, driver_patches
from openskydive_bridge.arbiter import pause_button
from openskydive_bridge.chords import RISKY_CHORDS
from openskydive_bridge.confirmation import allow_for
from openskydive_bridge.gate import Gate
from openskydive_bridge.fake_agent import DemoDesktop
from openskydive_bridge.messages import Message
from openskydive_bridge.real_agent import Call
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.window_close import CLOSE_CHORDS

from .driven_tasks import DrivenTasks
from .test_driving import Driven, READ
from .test_always_ask import authorizer_for
from .test_terminal_input_asks import Steps

TITLE = "Go on with the note"
CLOSES = f"{TITLE} (this step may close a window in Notes; its title could not be read)?"
CLOSES_SOME = f"{TITLE} (this step may close a window in Notes)?"  # where it may be more than one
BOUND = 'app = computer.app("Notes")\n'


@pytest.fixture(autouse=True)
def directed_shortcut_questions(monkeypatch):
    """Test risk warnings independently of Windows keyboard permission."""
    monkeypatch.setattr(authorizer, "sys", SimpleNamespace(platform="darwin"))


async def asked(*steps: str, title: str = TITLE, read_apps: bool = True, element: str = "text area Note", **options) -> list[str]:
    run = Steps(element, **options)
    if not read_apps:
        run.authorize, _, run.questions = authorizer_for()
        run.authorize._gate = Gate("act", EveryApp())  # noqa: SLF001
    for code in steps:
        run.questions.clear()
        assert isinstance(outcome := await run.step(title, code), Call), outcome
    return run.questions


@pytest.mark.parametrize("read_apps", (True, False))
@pytest.mark.parametrize("chord", RISKY_CHORDS)
async def test_each_shortcut_of_the_table_asks_once_and_says_what_it_does(chord, read_apps):
    [question] = await asked(f'computer.app("Notes").press_key("{chord}")', read_apps=read_apps)
    asked_first = f"{CLOSES_SOME} " if chord == "super+alt+w" else f"{CLOSES} " if chord in CLOSE_CHORDS else f"{TITLE}? "
    assert question.startswith(asked_first) and str(RISKY_CHORDS[chord]) in question


@pytest.mark.parametrize("chord", (
    "ctrl+enter", "Ctrl+Enter", "CTRL+RETURN", " ctrl + return ", "control+enter", "cmd+enter", "command+return", "win+enter",
    "windows+q", "Windows+Return", "meta+w", "alt+F4", "option+f4", "ctrl+W", "shift+del", "shift+Delete", "alt+cmd+esc",
    "shift+super+BackSpace", "Shift+Cmd+Q"))
async def test_other_spellings_ask_too(chord):
    assert len(await asked(f'computer.app("Notes").press_key("{chord}")')) == 1


@pytest.mark.parametrize("chords_of, does", (
    (("ctrl+shift+w", "Cmd+Shift+W"), "closes the window with all its tabs"), (("ctrl+F4",), "closes the tab or document"),
    (("win+ctrl+f4",), "closes the virtual desktop"), (("ctrl+shift+q", "cmd+option+q"), "quits the app"),
    (("cmd+option+shift+esc",), "forces the app in front to quit"), (("cmd+shift+d",), "sends (mail, chat)"),
    (("ctrl+shift+enter", "cmd+shift+enter"), "sends (mail, chat)"),
    (("alt+s",), "sends in Outlook and can activate Save in other apps"),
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
    aliases = getattr(validation, "_WINDOWS_ALIASES", {})
    keys = {*validation._CANONICAL_KEY_NAMES, *aliases, *"dejqsw"}  # noqa: SLF001
    names = {"Return": "return", "BackSpace": "backspace", "Delete": "delete", "Escape": "escape", "F4": "f4"}
    checked = 0
    systems = [{"macos": True}, {}]
    if aliases:
        systems.append({"windows": True})
    for system in systems:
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


WRITTEN = (
    BOUND + 'app.press_key("ctrl+w", window=1)',
    BOUND + 'app.press_key(key="ctrl+w")',
    BOUND + 'app.element(7).press_key("ctrl+w")',
    BOUND + 'app.press_key("ctrl+w" if app.read().text else "a")',
    BOUND + 'if False:\n    pass\nelse:\n    app.press_key("ctrl+w")',
    BOUND + 'try:\n    app.press_key("a")\nexcept Exception:\n    app.press_key("ctrl+w")',
)
NAMED = (
    BOUND + 'keys = "ctrl+w"\napp.press_key(keys)',
    BOUND + 'for keys in ["ctrl+a", "ctrl+w"]:\n    app.press_key(keys)',
    BOUND + 'all_keys = ("a", "ctrl+w")\nfor keys in all_keys:\n    app.press_key(keys)',
    BOUND + '[app.press_key(k) for k in ("a", "ctrl+w")]',
    BOUND + 'k = "a"\nif app.read().text:\n    k = "ctrl+w"\napp.press_key(k)',
)
MADE = (
    BOUND + 'app.press_key(f"ctrl+{chr(119)}")',
    BOUND + 'app.press_key("ctrl+" + "w")',
    BOUND + 'app.press_key(*["ctrl+w"])',
    BOUND + 'app.press_key(**{"key": "ctrl+w"})',
    BOUND + 'KEYS = {"close": "ctrl+w"}\napp.press_key(KEYS["close"])',
    BOUND + 'press = app.press_key\npress("ctrl+w")',
    BOUND + 'press = getattr(app, "press_key")\npress("ctrl+w")',
    BOUND + 'def press(keys):\n    app.press_key(keys)\npress("ctrl+w")',
    BOUND + 'k = "a"\nif True:\n    k = str("ctrl+w")\napp.press_key(k)',
    BOUND + 'import json\nk = "a"\nif True:\n    k = json.loads(\'"ctrl+w"\')\napp.press_key(k)',
    BOUND + 'k = "a"\nif True:\n    k = next(iter(["ctrl+w"]))\napp.press_key(k)',
    BOUND + 'import re\nk = "a"\nif True:\n    k = re.sub("x", "w", "ctrl+x")\napp.press_key(k)',
    BOUND + 'from collections import namedtuple\nk = namedtuple("K", "key")("ctrl+w")\napp.press_key(k.key)',
    BOUND + 'ks = []\nks.append(str("ctrl+w"))\nfor k in ks:\n    app.press_key(k)',
    BOUND + 'try:\n    raise ValueError("ctrl+w")\nexcept ValueError as e:\n    k = str(e)\napp.press_key(k)',
    BOUND + 'a = b = c = d = e = f = g = h = i = "x"\nfor _ in range(12):\n    app.press_key(a)\n    a, b, c, d, e, f, g, h, i = '
            'b, c, d, e, f, g, h, i, "ctrl+w"',
)
KEPT = (
    (BOUND + 'def close():\n    app.press_key("ctrl+w")', "close()"),
    (BOUND + 'p=getattr(app, "press" "_key")', 'p("ctrl+w")'),
    (BOUND + 'keys = "ctrl+w"', "app.press_key(keys)"),
    ('save = computer.app("Notes").press_key', 'save("ctrl+w")'),
    (BOUND + "press = app.press_key", 'press("ctrl+w")'),
    (BOUND + 'k = "a"\ndef f():\n    app.press_key(k)', 'k = "ctrl+w"\nf()'),
    (BOUND + 'k = "a"\nf = lambda: app.press_key(k)', 'k = "ctrl+w"\nf()'),
    (BOUND + 'k = "a"\ng = (app.press_key(k) for _ in range(1))', 'k = "ctrl+w"\nlist(g)'),
    (BOUND + 'ks = ["a"]\ndef f():\n    for k in ks:\n        app.press_key(k)', 'ks.append("ctrl+w")\nf()'),
    (BOUND + 'd = {"k": "a"}\ndef f():\n    app.press_key(d["k"])', 'd["k"] = "ctrl+w"\nf()'),
)
HARMLESS = (
    (BOUND + 'app.press_key("a")', 'for _ in range(3):\n    app.press_key("Down")'),
    (BOUND + "click = app.element(7).click", "click()"),
    (BOUND + 'app.press_key("a")', 'for k in ["Down"] * 3:\n    app.press_key(k)'),
    (BOUND + 'app.press_key("a")', 'for n, k in enumerate(["a", "b"]):\n    app.press_key(k)'),
    (BOUND + 'def press(k):\n    app.press_key(k)', 'press("a")'),
    (BOUND + 'keys = "ctrl+a"', "app.press_key(keys)"),
)


@pytest.fixture(params=(True, False), ids=("driver with 0071", "driver without"))
def holds_back(request, monkeypatch) -> bool:
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: request.param)
    return request.param


class Notes:

    text = "some text"

    def __init__(self, key):
        self.pressed, self._key = [], key

    def app(self, name):
        return self

    def element(self, number):
        return self

    def read(self, **_):
        return self

    def click(self):
        pass

    def press_key(self, key, *, window=None):
        self.pressed.append(self._key(key, SimpleNamespace(transport=SimpleNamespace(platform="macos"))))


async def run_for_real(steps) -> tuple[list[str], int]:
    ask_first = pytest.importorskip("computer_use.session.ask_first")
    client = pytest.importorskip("computer_use.client.computer")

    run, notes = Steps("text area Note"), Notes(client._key)
    names = {"computer": notes}
    try:
        for code in steps:
            assert isinstance(await run.step(TITLE, code), Call)
            ask_first.run_started(run.authorize.not_asked(code))
            with contextlib.suppress(Exception):
                exec(code, names)  # noqa: S102 - the tests' own code, on a stand-in
    finally:
        ask_first.run_started(None)
    return notes.pressed, len(run.questions)


@pytest.mark.parametrize("code", (*WRITTEN, *NAMED))
async def test_a_shortcut_that_the_code_shows_is_asked_about_once_and_may_then_be_pressed(code, holds_back):
    [question] = await asked(code)
    assert "Ctrl+W closes the window or tab." in question
    run = Steps("text area Note")
    assert run.authorize.not_asked(code) == (list(RISKY_CHORDS) if holds_back else None)
    await run.step(TITLE, code)
    assert run.authorize.not_asked(code) == ([chord for chord in RISKY_CHORDS if chord != "ctrl+w"] if holds_back else None)


@pytest.mark.parametrize("steps", [*((code,) for code in MADE), *KEPT])
async def test_one_that_the_code_hides_is_asked_about_or_left_to_the_driver_to_refuse(steps, holds_back):
    questions = await asked(*steps)
    if not holds_back:
        assert len(questions) == 1 and questions[0].endswith("It may press keys that cannot be shown before it runs.")
        return
    assert questions == []
    run = Steps("text area Note")
    for code in steps:
        await run.step(TITLE, code)
    assert "ctrl+w" in run.authorize.not_asked(steps[-1])


@pytest.mark.parametrize("steps", [*((code,) for code in (*WRITTEN, *NAMED, *MADE)), *KEPT])
async def test_with_the_real_driver_no_shortcut_is_pressed_that_was_not_asked_about(steps, monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: True)
    pressed, questions = await run_for_real(steps)
    assert "ctrl+w" not in pressed or questions == 1
    if steps[0] in (*WRITTEN[:3], *NAMED[:4]):
        assert "ctrl+w" in pressed


@pytest.mark.parametrize("steps", HARMLESS)
async def test_with_the_patch_harmless_keys_ask_nothing_and_are_pressed(steps, monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: True)
    assert await asked(*steps) == []
    pressed, questions = await run_for_real(steps)
    assert questions == 0 and (pressed or "click" in steps[0])


async def test_a_yes_holds_for_its_step_only(monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: True)
    code = 'computer.app("Notes").press_key("ctrl+w")'
    run = Steps("text area Note")
    await run.step(TITLE, code)
    assert "ctrl+w" not in run.authorize.not_asked(code) and "ctrl+w" in run.authorize.not_asked(code + "\n")
    await run.step(TITLE, 'computer.app("Notes").press_key("a")')
    assert "ctrl+w" in run.authorize.not_asked(code)
    await run.step(TITLE, code)
    run.authorize._arbiter.signal(pause_button("Paused."))  # noqa: SLF001
    assert "ctrl+w" in run.authorize.not_asked(code)


@pytest.mark.parametrize("confirm, confirm_all, tells", ((True, False, True), (False, True, True)))
async def test_the_driver_is_told_only_while_questions_are_asked(confirm, confirm_all, tells, monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: True)
    authorize, _, _ = authorizer_for()
    authorize._gate = Gate("act", EveryApp(), confirm=confirm, confirm_all=confirm_all)  # noqa: SLF001
    assert (authorize.not_asked("x = 1") is not None) is tells


@pytest.mark.parametrize("code", (
    'for _ in range(3):\n    app.press_key("ctrl+w")', 'while app.read().text:\n    app.press_key("ctrl+w")',
    'app.press_key("ctrl+w")\napp.press_key("ctrl+"+"w")', 'app.press_key("ctrl+w")\npress=app.press_key; press("ctrl+w")',
    'app.press_key("ctrl+w")\napp.press_key("ctrl+w")', 'def close():\n    app.press_key("ctrl+w")\nclose()\nclose()'))
async def test_a_shortcut_that_may_be_pressed_again_is_said_to_be_so(code, holds_back):
    [question] = await asked(BOUND + code)
    assert question.startswith(tuple(
        f"{closes} Ctrl+W closes the window or tab. It may be pressed more than once." for closes in (CLOSES, CLOSES_SOME)))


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
    assert question.count("sends (mail, chat).") == 1 and question.count("closes the window or tab. It may be pressed more than once.") == 1


async def test_keys_that_cannot_be_read_are_said_to_be_so():
    [question] = await asked(BOUND + "app.press_key(app.read().text)")
    assert question == f"{TITLE}? It may press keys that cannot be shown before it runs."


async def test_the_question_has_its_code_for_the_page():
    [question] = await asked('computer.app("Notes").press_key("ctrl+w")')
    assert question.say == {"code": "ask.presses", "values": {
        "question": {"code": "ask.question", "values": {"step": {"code": "ask.closesUnreadWindow", "values": {"step": TITLE, "app": "Notes"}}}},
        "keys": "Ctrl+W", "does": {"code": "shortcut.closes", "values": {}}}}


async def test_a_plans_step_that_is_marked_risky_asks_once_and_names_the_shortcut():
    authorize, _, questions = authorizer_for(confirm=True)
    assert await authorize(TITLE, 'computer.app("Notes").press_key("ctrl+w")', risky=True) is None
    assert questions == [f"{CLOSES} Ctrl+W closes the window or tab."]


@pytest.mark.parametrize("title, keys, word", (
    ("Send the mail", {"ctrl+enter"}, "Send"), (TITLE, {"ctrl+enter"}, "Allow"), (TITLE, {"a"}, "Go"),
    ("Cancel the order", {"a"}, "Allow"), ("Cancel the order", {"ctrl+enter"}, "Allow"),
    (Message("step.closeTab"), {"ctrl+w"}, "Close")))
def test_the_button_has_the_titles_verb_only_where_that_is_what_the_step_does(title, keys, word):
    assert allow_for(title, chords.read_keys("".join(f"app.press_key({key!r})\n" for key in keys))) == word


@pytest.mark.parametrize("platform, shown", (("darwin", "Cmd+Enter"), ("win32", "Win+Enter"), ("linux", "Super+Enter")))
def test_keys_are_written_as_on_the_persons_keyboard(platform, shown):
    assert chords.shown_chord("super+return", platform) == shown
    assert chords.shown_chord("alt+f4", platform) == "Alt+F4" and chords.shown_chord("super+alt+escape", platform).endswith("+Alt+Esc")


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
    run.authorize._ask = AsyncMock(return_value=False)  # noqa: SLF001
    assert "said no" in await run.step(TITLE, 'computer.app("Notes").press_key("ctrl+w")')


async def test_a_driven_step_tells_the_driver_what_was_not_asked_about(monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: True)
    driven, told = DrivenTasks(), []

    async def call(title, code, *, ask_first):
        told.append(ask_first)
        return {"content": []}

    driven.desk.call = call
    assert (await driven.task("act", 'computer.app("Notes").press_key("ctrl+w")', "print(1)", allow=True))[0] == ["ran", "ran"]
    assert ["ctrl+w" in chords for chords in told] == [False, True] and all("alt+f4" in chords for chords in told)
    await driven.session.close()


@pytest.mark.parametrize("steps", ((BOUND + "click = app.element(7).click", "click()"), ('save = computer.app("Notes").press_key',), (BOUND, "tap = app.press_key")))
async def test_storing_a_method_does_not_press_keys(steps, holds_back):
    assert await asked(*steps) == []


def test_long_chains_of_shortcut_names_keep_the_same_decision() -> None:
    assignments = [f"key{i} = key{i-1}" for i in range(1, 1200)]
    code = "\n".join(['key0 = "ctrl+w"', *assignments, "app.press_key(key1199)"])
    assert chords.read_keys(code).known == ("ctrl+w",)


async def test_demo_accepts_driver_restrictions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: True)
    driven = Driven(DemoDesktop())
    await driven.begin()
    await driven.step(READ)
    answer = await driven.answered(1)
    await driven.session.close()
    assert answer.outcome == "ran" and not answer.is_error


def test_unparsed_keys_are_unknown() -> None:
    parsed = chords.read_keys("app.press_key(")
    assert parsed.unread and not parsed.stored


@pytest.mark.driver_patches
def test_driver_probe_does_not_prevent_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, "/nonexistent/driver-python")
    assert Steps("text area Note").authorize.not_asked("x = 1") is None


async def test_direct_close_and_shortcut_share_one_question() -> None:
    [question] = await asked(BOUND + 'app.close_window(0)\napp.press_key("ctrl+w")')
    assert "close a window" in question and "Ctrl+W closes" in question
