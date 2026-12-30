"""Normal mode (the default) does what was said without a question; Safe mode asks at the step that has consequences.

Both are run as the app starts them: through the bridge's own flags, with an agent that asks no model.
"""

import ast
import json
from dataclasses import replace

import pytest

from openskydive_bridge import authorizer, driver_patches, foreground
from openskydive_bridge.arbiter import pause_button, resume_button
from openskydive_bridge.authorizer import NAME_THE_FIELD, NOT_RUN, REPEAT_ENDED, THEIRS_TO_TYPE, WRITE_THE_KEY
from openskydive_bridge.chords import DELETE_FOR_GOOD, IN_FINDER, RISKY_CHORDS
from openskydive_bridge.element_check import ElementCheck
from openskydive_bridge.gate import Gate
from openskydive_bridge.runs_commands import names
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.window_close import only_closes

from .test_always_ask import CLICK, agreement, authorizer_for
from .test_apps_read_at_start import Bridge, ColdApps
from .test_terminal_input_asks import MAC, WINDOWS, Call, Reply, Steps

CHAT = replace(MAC, others=names(["Chat", "Notes"]), front_name="Chat")
SEND = [("Click the message field", 'computer.app("Chat").element(3).click()'),
        ("Type 123", 'computer.app("Chat").element(3).type_text("123")'),
        ("Send the message", 'computer.app("Chat").element(3).press_key("Return")')]


class Does:
    """An agent that sends these steps, and stops at the first that may not run."""

    def __init__(self, steps):
        self.steps, self.ran, self.note = steps, [], None

    async def judge(self, question):
        return "never"  # these tasks delete nothing for good and pay nothing (ask_first.py)

    async def run(self, query, conversation_id, emit, authorize):
        for title, code in self.steps:
            self.note = await authorize(title, code)
            if self.note is not None:
                return "Not done."
            self.ran.append(title)
        return "Done."

    async def close(self):
        return None


def start(text: str) -> str:
    return json.dumps({"dir": "command", "type": "start", "task": "t1", "text": text, "mode": "act"}) + "\n"


def bridge(monkeypatch, steps, *, safe=False, apps=CHAT) -> Bridge:
    read = ColdApps(apps)
    read.warm.set()
    return Bridge(monkeypatch, read, agent=Does(steps), safe=safe)


async def test_normal_mode_sends_what_was_said_without_a_question(monkeypatch):
    app = bridge(monkeypatch, SEND)
    app.pipe.write(start("发送 123"))
    await app.until(lambda: app.said("done") or app.said("confirm"))
    assert app.said("confirm") == [] and app.agent.ran == [title for title, _ in SEND]
    await app.close()


@pytest.mark.parametrize("allow", [True, False])
async def test_safe_mode_asks_once_and_only_at_the_sending(monkeypatch, allow):
    app = bridge(monkeypatch, SEND, safe=True)
    app.pipe.write(start("发送 123"))
    await app.until(lambda: app.said("confirm"))
    assert app.agent.ran == [title for title, _ in SEND[:2]]
    app.pipe.write(json.dumps({"dir": "command", "type": "answer", "task": "t1", "id": "c1", "allow": allow}) + "\n")
    await app.until(lambda: app.said("done"))
    assert len(app.said("confirm")) == 1 and (app.agent.note is None) is allow
    await app.close()


# The first is what a model wrote for two open Notepad windows (Windows, 12-27).
CLOSES = ["r1 = computer.app(2).close_window(0)\nprint(r1.window_lifecycle)\n"
          "r2 = computer.app(3).close_window(0)\nprint(r2.window_lifecycle)",
          "computer.app(2).close_window(0)",
          'computer.app("Notes").close_window(window=0)',
          "for number in (2, 3):\n    computer.app(number).close_window(0)",
          'app = computer.app("Chat")\napp.focus()\napp.close_window(0)',
          "a9 = computer.app(9)\no = a9.read()\nprint(a9.close_window(1))",
          'for window in computer.list_windows():\n    if "notepad" in window.title.lower():\n'
          '        print(f"{window.title}")\n        computer.app("Notes").close_window(window.id)']
AND_MORE = ['computer.app("Chat").element(3).click()\ncomputer.app("Chat").close_window(0)',
            'computer.app("Chat").close_window(0)\ncomputer.app("Chat").press_key("Return")',
            'app = computer.app("Chat")\nsend = app.element(3).click\napp.close_window(0)\nsend()',
            # Not known to only close windows: what the code does beside it is not on the list.
            *('app = computer.app("Chat")\napp.close_window(0)\n' + more for more in (
                'app.read(menu_path=["File", "Delete"])', "app.read(allow_foreground=True)", 'app.read("full")',
                "app.read(*more)", "read = app.read\nread(menu_path=more)", "computer.read()",
                'import os\nos.remove("x")', 'import shutil\nshutil.rmtree("x")', 'import subprocess\nsubprocess.run(["x"])',
                'import operator\noperator.attrgetter("click")(app.element(3))()',
                'import builtins\nbuiltins.getattr(app.element(3), "click")()', 'exec("app.element(3).cl" + "ick()")',
                'match app.element(3):\n    case object(click=press):\n        press()',
                'open("x", "w")', 'path.unlink()', '[path.unlink][0]()', 'app.title = "x"', 'app._send("x")',
                'print = path.unlink\nprint()', 'with path:\n    pass', 'def later():\n    pass', '(lambda: 1)()'))]


async def closing(monkeypatch, code, answer, *, safe=False, before=()):
    app = bridge(monkeypatch, [*before, ("关闭两个记事本窗口", code)], safe=safe)
    judged = []

    async def judge(question):
        judged.append(question)
        if answer is None:
            raise OSError("no answer")
        return answer

    app.agent.judge = judge
    app.pipe.write(start("把记事本关掉"))
    await app.until(lambda: app.said("done") or app.said("confirm"))
    asked = len(app.said("confirm"))
    await app.close()
    return asked, app.agent, judged


@pytest.mark.parametrize("answer", ["might", None])
@pytest.mark.parametrize("code", CLOSES)
async def test_normal_mode_closes_without_a_question_or_the_judge(monkeypatch, code, answer):
    asked, agent, judged = await closing(monkeypatch, code, answer)
    # The last one goes through every window of the app, and nobody asked for all: the model is told so.
    assert asked == 0 and len(agent.ran) == (code != CLOSES[-1])
    assert not any("next step" in question for question in judged)


def test_keys_and_clicks_through_the_whole_computer_are_no_close():
    for more in ('computer.press_key("Return")', "computer.click(3, 4)", 'other = computer\nother.press_key("Return")', "computer.app"):
        code = 'computer.app("Chat").close_window(0)\n' + more
        assert only_closes(ast.parse(code), code) is (more == "computer.app")


def test_only_a_read_that_is_given_nothing_may_stand_beside_a_close():
    for read in ("read()", "read(window=0)", "read(settle=True)", "read(menu_path=more)", "read(**more)", "read(*more)", "read"):
        code = f'app = computer.app("Chat")\nprint(app.{read})\napp.close_window(0)'
        assert only_closes(ast.parse(code), code) is (read in ("read()", "read"))


@pytest.mark.parametrize("answer", ["might", None])
@pytest.mark.parametrize("code", AND_MORE)
async def test_a_step_that_closes_a_window_and_sends_more_is_still_judged(monkeypatch, code, answer):
    assert (await closing(monkeypatch, code, answer))[0] == 1


async def test_a_close_that_uses_what_an_earlier_step_kept_is_still_judged(monkeypatch):
    kept = ("Look", 'send = computer.app("Chat").element(3).click')
    asked, agent, judged = await closing(monkeypatch, 'computer.app("Chat").close_window(0)\nsend()', None, before=[kept])
    assert asked == 1


@pytest.mark.parametrize("code", CLOSES)
async def test_safe_mode_still_asks_before_these_windows_close(monkeypatch, code):
    assert (await closing(monkeypatch, code, "never", safe=True))[0] == 1


# --- one step at a time, through the run's own Authorizer ----------------------------------------------------------

EXPLORER = replace(MAC, others=names(["Explorer"]), files=names(["Explorer"]), front_name="Explorer")


def steps(*, safe=False, element="text field Message", apps=CHAT) -> Steps:
    return Steps(element, confirm=safe, apps=apps)


async def ran(run: Steps, title: str, code: str) -> bool:
    return isinstance(await run.step(title, code), Call)


@pytest.mark.parametrize("safe", [False, True])
@pytest.mark.parametrize("app, key", [
    *(("Explorer", key) for key in ("shift+delete", "Shift+Del", "cmd+shift+backspace", "option+shift+cmd+delete")),
    *((finder, "cmd+option+backspace") for finder in ("Finder", "访达", "com.apple.finder", "/System/Library/CoreServices/Finder.app"))])
async def test_a_key_that_deletes_for_good_is_asked_about_in_both_modes(app, key, safe):
    run = steps(safe=safe, apps=replace(EXPLORER, others=names(["Explorer", app])))
    assert await ran(run, "Remove the file", f'computer.app("{app}").press_key("{key}")')
    assert len(run.questions) == 1


@pytest.mark.parametrize("chord", RISKY_CHORDS)
async def test_normal_mode_asks_about_a_shortcut_only_where_it_deletes_for_good(chord, monkeypatch):
    monkeypatch.setattr(authorizer.sys, "platform", "darwin")  # Windows also asks for the keyboard: test_foreground_shortcut.py
    run = steps()
    code = f'computer.app("Notes").press_key("{chord}")'
    every = chord == "super+alt+w"  # closes all windows of the app, which nobody asked for: the model is told, not the person asked
    assert await ran(run, "Go on", code) is not every
    assert len(run.questions) == (chord in DELETE_FOR_GOOD) == await run.authorize.asks("Go on", code)


def test_the_keys_that_delete_for_good():
    assert DELETE_FOR_GOOD == {"shift+delete", "shift+backspace", "super+shift+backspace", "super+shift+delete",
                               "super+alt+shift+backspace", "super+alt+shift+delete"}


async def test_normal_mode_does_not_ask_about_the_finders_shortcut_in_another_app():
    run = steps()
    assert await ran(run, "Go on", 'computer.app("Notes").press_key("cmd+option+backspace")') and run.questions == []


@pytest.mark.parametrize("holds_back", [True, False])
@pytest.mark.parametrize("app", ["Notes", "Finder"])
async def test_normal_mode_asks_nothing_about_keys_that_the_code_does_not_show(app, holds_back, monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: holds_back)
    run = steps()
    code = f'app = computer.app("{app}")\napp.press_key(app.read().text)'
    note = await run.authorize("Go on", code)
    assert run.questions == []
    if holds_back:  # the driver checks the key that it sends
        assert note is None and set(run.authorize.not_asked(code)) == DELETE_FOR_GOOD | IN_FINDER
    else:  # nothing checks it: the model is told to write it out
        assert note == WRITE_THE_KEY
        assert await ran(run, "Go on", f'computer.app("{app}").press_key("Tab")') and run.questions == []


async def test_a_yes_to_the_finders_shortcut_lets_the_driver_press_it(monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: True)
    for shown in ('computer.app("Finder").press_key("cmd+option+backspace")',
                  'for key in ["cmd+option+backspace"]:\n    computer.app("Finder").press_key(key)'):
        run = steps()
        assert await ran(run, "Go on", shown) and len(run.questions) == 1
        assert set(run.authorize.not_asked(shown)) == DELETE_FOR_GOOD


@pytest.mark.parametrize("holds_back", [True, False])
@pytest.mark.parametrize("before, questions, call", [
    ('app = computer.app("Notes")\ndef f(): app.press_key("cmd+option+backspace")', 0, 'app = computer.app("Finder")\nf()'),
    ('app = computer.app("Finder")\ndef f(): app.press_key("cmd+option+backspace")', 1, "f()"),
    ('app = computer.app("Finder")\nf = lambda: app.press_key("cmd+option+backspace")', 1, "f()"),
    ('def f(a): a.press_key("cmd+option+backspace")', 1, 'f(computer.app("Finder"))'),
    ('def f(a):\n    for key in ["cmd+option+delete"]:\n        a.press_key(key)', 1, 'f(computer.app("Finder"))')])
async def test_the_finders_shortcut_in_a_function_of_an_earlier_step_is_held_back(before, questions, call, holds_back, monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: holds_back)
    run = steps()
    await run.authorize("Get ready", before)
    assert len(run.questions) == questions
    for _ in range(2):
        note = await run.authorize("Go on", call)
        assert note is None and IN_FINDER <= set(run.authorize.not_asked(call)) if holds_back else note == WRITE_THE_KEY
    assert len(run.questions) == questions


@pytest.mark.parametrize("holds_back", [True, False])
async def test_a_function_of_an_earlier_step_that_presses_tab_goes_on(holds_back, monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: holds_back)
    run = steps()
    assert await ran(run, "Get ready", 'app = computer.app("Finder")\ndef f(): app.press_key("Tab")')
    assert await ran(run, "Go on", "f()") and run.questions == []


async def test_the_finders_shortcut_written_out_for_another_app_is_not_held_back(monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: True)
    run, code = steps(), 'computer.app("Notes").press_key("cmd+option+backspace")'
    assert await ran(run, "Go on", code) and run.questions == []
    assert set(run.authorize.not_asked(code)) == DELETE_FOR_GOOD


async def test_in_normal_mode_the_driver_holds_back_only_keys_that_delete_for_good_and_were_not_asked_about(monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: True)
    run = steps()
    hidden, shown = 'computer.app("Notes").press_key("shift+" + "delete")', 'computer.app("Notes").press_key("shift+delete")'
    assert await ran(run, "Go on", hidden) and run.questions == []
    assert set(run.authorize.not_asked(hidden)) == DELETE_FOR_GOOD | IN_FINDER
    assert await ran(run, "Go on", shown) and len(run.questions) == 1
    assert set(run.authorize.not_asked(shown)) == DELETE_FOR_GOOD - {"shift+delete"}


@pytest.mark.parametrize("safe", [False, True])
async def test_a_key_that_deletes_for_good_is_asked_about_where_a_name_holds_it(safe):
    run = steps(safe=safe)
    assert await ran(run, "Go on", 'for key in ("a", "shift+delete"):\n    computer.app("Notes").press_key(key)')
    assert len(run.questions) == 1


@pytest.mark.parametrize("key", ["delete", "cmd+backspace"])
async def test_moving_a_file_to_the_trash_is_asked_about_in_safe_mode_only(key):
    code = f'computer.app("Explorer").press_key("{key}")'
    for safe, questions in ((False, 0), (True, 1)):
        run = steps(safe=safe, apps=EXPLORER)
        assert await ran(run, "Move the file to the Recycle Bin", code)
        assert len(run.questions) == questions


@pytest.mark.parametrize("key", ["enter", "space", "ctrl+z"])
async def test_other_keys_that_act_on_files_are_asked_about_in_safe_mode_only(key, monkeypatch):
    monkeypatch.setattr(authorizer.sys, "platform", "darwin")  # as above
    for safe in (False, True):
        run = steps(safe=safe, apps=EXPLORER)
        assert await ran(run, "Go on", f'computer.app("Explorer").press_key("{key}")')
        assert len(run.questions) == safe


# --- terminals and boxes that run commands -------------------------------------------------------------------------

@pytest.mark.parametrize("apps, code", [
    (MAC, 'computer.app("Terminal").type_text("ls\\n")'),
    (MAC, 'computer.app("Terminal").press_key("Enter")'),
    (MAC, 'computer.app("Terminal").type_text(input_of_mine)'),
    (MAC, 'computer.app("Nobody Knows").type_text("ls\\n")'),
    (replace(MAC, open=True), 'print(send)\nsend("ls\\n")'),
    (WINDOWS, 'computer.app("Run").type_text("notepad\\n")'),
    (WINDOWS, 'computer.app("SearchHost").type_text("cmd")'),
])
async def test_normal_mode_asks_about_no_command_and_reads_no_apps_for_it(apps, code):
    run, reads = steps(element="text area shell", apps=apps), []
    run.authorize._commands._read = lambda: reads.append(1) or apps  # noqa: SLF001
    assert await run.authorize("Go on", code) is None
    assert run.questions == [] and reads == []


async def test_normal_mode_lets_a_paste_of_several_lines_go_into_a_terminal():
    run, code = steps(element="text area shell", apps=MAC), 'computer.app("Terminal").paste("cd x\\nls\\n")'
    assert await ran(run, "Paste", code)
    assert run.questions == [] and run.authorize.agreed_paste(code) == "cd x\nls\n"


TERMINAL = 'app = computer.app("Terminal")\n'


@pytest.mark.parametrize("code", ['app.type_text("ls\\n")', 'app.type_text("ls")\napp.press_key("Enter")',
                                  'app.paste("cd x\\nls\\n")'])
async def test_safe_mode_does_not_ask_about_a_command_said_to_be_harmless_and_told_whole(code):
    for word, questions in (({"harmless": True}, 0), ({}, 1), ({"risky": True}, 1)):
        run = steps(safe=True, element="text area shell", apps=MAC)
        assert await run.authorize("List the files", TERMINAL + code, **word) is None
        assert len(run.questions) == questions, word


@pytest.mark.parametrize("code", [
    'app.press_key("Enter")',  # runs what stands there already
    "app.type_text(what)",
    'for line in ("ls", "pwd"):\n    app.type_text(line)',
    'app.type_text("ls\\n")\ncomputer.app("Notes").type_text("x")',
])
async def test_safe_mode_asks_when_the_step_does_not_tell_all_that_runs(code):
    run = steps(safe=True, element="text area shell", apps=MAC)
    assert await run.authorize("List the files", TERMINAL + code, harmless=True) is None
    assert len(run.questions) == 1


async def test_a_word_of_harmless_does_not_quiet_the_gate():
    run = steps(safe=True, element="text area shell", apps=MAC)
    assert await run.authorize("Delete the folder", TERMINAL + 'app.type_text("rm -rf x\\n")', harmless=True) is None
    assert len(run.questions) == 1


@pytest.mark.parametrize("field", ["secure text field Protected: true", "text field Password", "text field 验证码"])
@pytest.mark.parametrize("code", ['.type_text("x1")', '.paste("x1")', '.press_key("x")'])
async def test_normal_mode_leaves_a_password_or_a_code_to_the_user(field, code):
    run = steps(element=field)
    await run.step("Read", 'computer.app("Chat").element(7).read()')
    assert await run.step("Fill in the form", f'computer.app("Chat").element(7){code}') == THEIRS_TO_TYPE
    assert run.questions == []


async def test_a_password_typed_to_the_focus_is_left_to_the_user_too():
    tree = 'app=1 window=1 "Chat"\nTree: full\n\t3 text field Name\n\t4 secure text field Protected: true\n'
    typed = ("Type", 'computer.app("Chat").type_text("x1")')
    for before, note in ((None, NAME_THE_FIELD), (3, None), (4, THEIRS_TO_TYPE)):
        authorize = steps().authorize
        authorize.saw(tree)
        if before is not None:
            assert await authorize("Click the field", f'computer.app("Chat").element({before}).click()') is None
        assert await authorize(*typed) == note
        if note is None:
            assert await authorize("Next field", 'computer.app("Chat").press_key("Tab")') is None
            assert await authorize(*typed) == NAME_THE_FIELD


LOGIN = 'Window 0, App: "Chat"\nTree: full\n\t3 text field Name\n\t4 secure text field Protected: true\n'
CODE_PAGE = LOGIN.replace("secure text field Protected: true", "text field 验证码")
APP = 'app = computer.app("Chat")\n'


def on(page: str, apps=CHAT) -> Steps:
    """The model's calls in an app that shows this page, which it has read."""
    run = steps(apps=apps)

    async def look(code):
        return Reply(True, page)

    run._check = ElementCheck(look, run.authorize.labels_of, saw_element=run.authorize.saw_element,  # noqa: SLF001
                              saw=run.authorize.saw, given_back=lambda: None, names=lambda: run._bindings.names("s1"))  # noqa: SLF001
    run.authorize.saw(page)
    return run


@pytest.mark.parametrize("page", [LOGIN, CODE_PAGE])
@pytest.mark.parametrize("calls", [
    pytest.param(['f = app.element(4)\nf.type_text("x1")'], id="a name in the same step"),
    pytest.param(["f = app.element(4)", 'f.type_text("x1")'], id="a name of an earlier step"),
    pytest.param(['for i in (4,):\n    app.element(i).type_text("x1")'], id="a loop"),
    pytest.param(['def go(e):\n    e.type_text("x1")\ngo(app.element(4))'], id="a function"),
    pytest.param(['app.element("Password").type_text("x1")'], id="by its name"),
    pytest.param(['app.element(4).click()\napp.type_text("x1")'], id="clicked in the same step"),
    pytest.param(['app.element(4).focus()\napp.type_text("x1")'], id="focused in the same step"),
    pytest.param(["app.element(4).focus()", 'app.type_text("x1")'], id="focused in an earlier step"),
    pytest.param(['app.element(3).type_text("me")\napp.press_key("Tab")\napp.type_text("x1")'], id="Tab in the same step"),
    pytest.param(['app.element(3).press_key("Tab")', 'app.type_text("x1")'], id="Tab in the field before"),
    pytest.param(['app.press_key("Tab")', 'app.type_text("x1")'], id="Tab in an earlier step"),
    pytest.param(['computer.click(300, 200)\napp.type_text("x1")'], id="a click at a point"),
    pytest.param(['app.element(4).press_key("cmd+v")'], id="the paste shortcut on Mac"),
    pytest.param(['app.element(4).click()', 'app.press_key("ctrl+v")'], id="the paste shortcut to the focus"),
])
async def test_no_way_to_type_reaches_a_field_for_a_password_or_a_code(page, calls, monkeypatch):
    monkeypatch.setattr(foreground, "shortcut_window", lambda: ("Chat", "1:2"))
    run = on(page)
    *before, last = calls
    for code in before:
        await run.step("Go on", APP + code)
    assert await run.step("Go on", ("" if last.startswith("f.") else APP) + last) in (THEIRS_TO_TYPE, NAME_THE_FIELD)
    assert run.questions == []


@pytest.mark.parametrize("read", [
    pytest.param('Window 0, App: "Chat"\nTree: diff\n~\t3 text field Name\n', id="what changed"),
    pytest.param('Window 0, App: "Chat"\nTree: unchanged\n', id="nothing changed"),
    pytest.param('Window 0, App: "Notes"\nTree: full\n\t9 text area Note\nReported AX focus in window 0 at capture: element 9.\n',
                 id="another app"),
    pytest.param('Window 1, App: "Chat"\nTree: full\n\t9 text area Note\n', id="another window"),
])
async def test_a_later_read_does_not_forget_the_password_field_that_was_clicked(read):
    authorize = steps().authorize
    authorize.saw(LOGIN)
    assert await authorize("Click the field", APP + "app.element(4).click()") is None
    authorize.saw(read)
    assert await authorize("Type", APP + 'app.type_text("x1")') in (THEIRS_TO_TYPE, NAME_THE_FIELD)


NEW_FIELD = 'Window 0, App: "Chat"\nTree: {}\n+\t9 {}\n'
SIGN_IN = 'Window 0, App: "Chat"\nTree: full\n\t3 text field Email\n\t5 button Next\n'


@pytest.mark.parametrize("read", [
    *(NEW_FIELD.format(kind, field) for kind in ("diff", "changes", "partial", "full")
      for field in ("secure text field Protected: true", "text field 验证码")),
    pytest.param("9 secure text field Protected: true", id="one element, read alone"),
])
@pytest.mark.parametrize("before", ["app.element(5).click()", 'app.element(3).type_text("me")', "app.element(3).click()"])
async def test_a_password_field_that_appears_may_have_taken_the_focus(before, read):
    authorize = steps().authorize
    authorize.saw(SIGN_IN)
    assert await authorize("Go on", APP + before) is None
    authorize.saw(read)
    assert await authorize("Type", APP + 'app.type_text("x1")') == NAME_THE_FIELD
    assert await authorize("Type", APP + 'app.element(3).type_text("me")') is None


async def test_a_password_field_known_from_its_check_alone_counts_as_shown():
    authorize = steps().authorize
    authorize.saw(SIGN_IN)
    authorize.saw_element("9 secure text field Protected: true")
    assert await authorize("Type", APP + 'app.press_key("Tab")\napp.type_text("x1")') == NAME_THE_FIELD


@pytest.mark.parametrize("calls", [
    ['app.element(5).click()\napp.type_text("x1")'],
    ["app.element(5).click()", 'app.type_text("x1")'],
    ['app.element(3).type_text("me\\n")', 'app.type_text("x1")'],
    ['app.element(3).type_text("me\\t")\napp.type_text("x1")'],
])
async def test_the_focus_after_a_button_or_an_enter_is_not_known(calls):
    run = on(LOGIN + "\t5 button Sign in\n")
    *before, last = calls
    for code in before:
        assert await ran(run, "Go on", APP + code)
    assert await run.step("Go on", APP + last) == NAME_THE_FIELD


@pytest.mark.parametrize("page", [LOGIN, CODE_PAGE])
@pytest.mark.parametrize("calls", [
    ['app.element(3).type_text("me\\tx1")'],
    ['app.element(3).type_text("me\\nx1")'],
    ['app.element(3).type_text("me\\tx1\\n")'],
    ['app.element(3).paste("me\\tx1")'],
    ['app.element(3).click()\napp.type_text("me\\tx1")'],
    ["app.element(3).click()", 'app.type_text("me\\tx1")'],
    ['t = "me\\tx1"\napp.element(3).type_text(t)'],
    ['f = app.element(3)\nf.type_text("me\\tx1")'],
    ['app.element(9).type_text("me\\tx1")'],
    ['n = "x1"\napp.element(3).type_text(f"me\\t{n}")'],
    ['n = "x1"', 'app.element(3).type_text(f"me\\t{n}")'],
    ['app.element(3).type_text("me" + chr(9) + "x1")'],
    ['app.element(3).type_text("\\t".join(["me", "x1"]))'],
    ['app.element(3).paste("\\t".join(["me", "x1"]))'],
])
async def test_text_that_goes_on_after_a_tab_may_reach_the_password_field(page, calls):
    run = on(page + "\t9 text area Note\n")
    *before, last = calls
    for code in before:
        assert await ran(run, "Go on", APP + code)
    assert await run.step("Go on", APP + last) == NAME_THE_FIELD
    assert run.questions == []


@pytest.mark.parametrize("code", [
    'app.element(3).type_text("me\\n")',
    'app.element(3).type_text("me\\t")',
    'app.element(9).type_text("one\\ntwo\\n")',
    'app.element(9).click()\napp.type_text("one\\ntwo")',
])
async def test_a_tab_or_enter_with_nothing_after_it_and_lines_in_a_text_area_are_typed(code):
    assert await ran(on(LOGIN + "\t9 text area Note\n"), "Write", APP + code)


async def test_text_with_a_tab_is_typed_where_no_password_field_shows():
    assert await ran(on(SIGN_IN), "Write", APP + 'app.element(3).type_text("a\\tb\\nc")')


@pytest.mark.parametrize("keys", [
    'for k in "x1":\n    app.element(4).press_key(k)',
    'for k in "tab":\n    app.element(4).press_key(k)',
    'word = "home"\nfor k in word:\n    app.element(4).press_key(k)',
    '[app.element(4).press_key(k) for k in "end"]',
    'app.element(4).press_key("tab"[0])',
    'a, b = "up"\napp.element(4).press_key(a)',
    'app.element(4).press_key("x1")',
    'app.element(4).press_key("numpad1")',
])
async def test_a_password_spelled_key_by_key_is_left_to_the_user(keys):
    assert await on(LOGIN).step("Fill in the form", APP + keys) == THEIRS_TO_TYPE


@pytest.mark.parametrize("calls", [
    ['app.element(3).type_text("me")'],
    ['f = app.element(3)\nf.type_text("me")'],
    ["f = app.element(3)", 'f.type_text("me")'],
    ['app.element(3).click()\napp.type_text("me")'],
    ["app.element(3).click()", 'app.type_text("me")', 'app.type_text(" too")'],
    ['app.element(3).click()\napp.press_key("ctrl+v")'],
    ['app.element(4).click()\napp.element(3).type_text("me")'],
    ['app.element(4).press_key("Return")'],
    ['app.element(4).press_key("shift+Tab")'],
])
async def test_an_ordinary_field_beside_a_password_is_typed_into(calls):
    run = on(LOGIN)
    for n, code in enumerate(calls):
        assert await ran(run, "Fill in the name", ("" if code.startswith("f.") else APP) + code), n


async def test_a_page_with_no_password_field_takes_typing_however_the_focus_moved():
    authorize = steps().authorize
    authorize.saw(LOGIN)
    authorize.saw('Window 0, App: "Notes"\nTree: full\n\t9 text area Note\n')
    for code in ('app.press_key("Tab")', 'app.type_text("Milk")', 'app.click(3, 4)\napp.type_text("Milk")'):
        assert await authorize("Write", 'app = computer.app("Notes")\n' + code) is None
    authorize.saw('Window 0, App: "Chat"\nTree: full\n\t3 text field Message\n')  # signed in: that page is gone
    assert await authorize("Write", APP + 'app.type_text("Milk")') is None


async def test_a_long_text_that_speaks_of_a_password_is_no_password_field():
    run = steps(element=f'text area Value: "Reset your password. {"word " * 80}"')
    await run.step("Read", 'computer.app("Chat").element(7).read()')
    assert await ran(run, "Write", 'computer.app("Chat").element(7).type_text("Milk")')


@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_a_preview_shows_the_password_step_as_any_other(mode):
    run = steps(element="text field Password")
    run.authorize._gate = Gate(mode, EveryApp(), confirm=False)  # noqa: SLF001
    run.authorize.saw("Tree: full\n7 text field Password\n")
    assert await run.authorize("Type", 'computer.app("Chat").element(7).type_text("x1")') == NOT_RUN[mode]


@pytest.mark.parametrize("safe", [False, True])
async def test_repeated_clicking_begins_without_a_question_in_normal_mode_and_still_ends_with_a_pause(safe):
    authorize, arbiter, questions = authorizer_for(confirm=safe)
    token = agreement()
    assert await authorize("Click Next repeatedly", CLICK, always_ask=True, repeat=token) is None
    assert [await authorize("Click Next", CLICK, repeat=token) for _ in range(3)] == [None] * 3
    assert len(questions) == safe and token.used == 3
    arbiter.signal(pause_button("Paused"))
    arbiter.signal(resume_button())
    assert await authorize("Click Next", CLICK, repeat=token) == REPEAT_ENDED


async def test_a_press_that_was_not_planned_is_told_at_the_end_in_normal_mode(monkeypatch):
    app = bridge(monkeypatch, SEND[:1])
    does, plain = app.agent, app.agent.run

    async def run(query, conversation_id, emit, authorize):
        said = await plain(query, conversation_id, emit, authorize)
        authorize.pressed_unasked("Pay")
        return said

    does.run = run
    app.pipe.write(start("点一下"))
    await app.until(lambda: app.said("done") or app.said("paused"))
    assert app.said("paused") == [] and "Pay" in str(app.said("done")[0])
    await app.close()


@pytest.mark.parametrize("element, code", [
    ("text field Search", 'computer.app("Chat").element(7).press_key("Return")'),
    ("button Search", 'computer.app("Chat").element(7).click()'),
    ("button Submit", 'computer.app("Chat").element(7).click()'),
])
async def test_submitting_a_search_is_not_asked_about(element, code):
    run = steps(element=element)
    assert await ran(run, "Submit the search", code)
    assert run.questions == []
