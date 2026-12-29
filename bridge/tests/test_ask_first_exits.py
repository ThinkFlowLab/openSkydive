"""No text typed where a password may go leaves by any way out, whatever kind of step typed it or comes after it.

The table has a line for every method that sends input: a new one without a line fails the first test. The ways out are
the question about the task, those about this step and the next, what the overlay is told, and the log.
"""

import logging

import pytest

from openskydive_bridge.ask_first import AskFirst
from openskydive_bridge.authorizer import NAME_THE_FIELD
from openskydive_bridge.element_check import ElementCheck
from openskydive_bridge.gate import INPUT_METHODS
from openskydive_bridge.plan_runner import Reply

from .test_ask_first import NOTHING, Judge, names
from .test_normal_mode import CHAT, steps
from .test_terminal_input_asks import WINDOWS, Steps

APP = 'app = computer.app("Chat")\n'
SECRET = "hunter2"
FIELD = "secure text field Password"

# How each method is written in a step. Those that type do it into the password field.
KINDS = {
    "click": "app.element(9).click()",
    "double_click": "app.element(9).double_click()",
    "right_click": "app.element(9).right_click()",
    "drag": "app.drag((1, 2), (3, 4))",
    "begin_drag": "app.begin_drag((1, 2))",
    "drag_point": "app.drag_point((3, 4))",
    "release": "app.release()",
    "move_to": "app.move_to((1, 2))",
    "move_and_observe": "app.move_and_observe((1, 2))",
    "scroll": "app.scroll(0, 3)",
    "paste": f'app.element(7).paste("{SECRET}")',
    "type_text": f'app.element(7).type_text("{SECRET}")',
    "press_key": 'app.element(7).press_key("4")',
    "perform_action": 'app.element(9).perform_action("AXPress")',
    "invoke": "app.element(9).invoke()",
    "open_menu": "app.element(9).open_menu()",
    "close": "app.close()",
    "close_window": "app.close_window()",
    "focus": "app.focus()",
    "reopen": "app.reopen()",
    "create": 'computer.create("Chat")',
}
# Other ways to write them.
SHAPES = {
    "a point": "app.click(10, 20)",
    "found by its name": f'app.element(app.find("Password")[0]).type_text("{SECRET}")',
    "a name": f'word = "{SECRET}"\napp.element(7).type_text(word)',
    "two parts": 'app.element(7).type_text("hunter" + "2")',
    "a loop": f'for c in "{SECRET}":\n    app.element(7).press_key(c)',
    "a list": f'[app.element(7).type_text(c) for c in ["{SECRET}"]]',
    "and Enter": f'app.element(7).type_text("{SECRET}\\n")',
    "the name before it": f'app.element(7).type_text("me\\t{SECRET}\\n")',
}


PAGE = f'Window 0, App: "Chat"\nTree: full\n1 text Welcome\n7 {FIELD}\n9 button Go\n'

WHOLE = ("Action [dispatched]: #1 Window 0 / Element 7 / insert. Dispatched the addressed keyboard messages. "
         "The password field took every character.")


class Told:
    """A run whose every way out is written down."""

    def __init__(self, safe: bool, caplog, said: str = "Sign in", field: str = FIELD):
        caplog.set_level(logging.DEBUG)
        self.caplog, self.events, self.field = caplog, [], field
        self.run = steps(safe=safe, apps=CHAT, element=field)
        self.run._check = ElementCheck(self.look, self.run.authorize.labels_of, saw_element=self.run.authorize.saw_element,  # noqa: SLF001
                                       saw=self.run.authorize.saw, given_back=lambda: None,
                                       names=lambda: self.run._bindings.names("s1"))  # noqa: SLF001
        self.run.authorize.reads_with(self.window)
        self.judge = Judge(NOTHING, names("", ""))
        authorize = self.run.authorize
        authorize.ask_first = AskFirst(self.judge, said, (), lambda text: authorize.hides(authorize.scrub(text)))
        run = authorize._run  # noqa: SLF001
        emit = run._emit  # noqa: SLF001 - what a run sends, with what it hides already taken out
        for cell in emit.__closure__:
            if callable(cell.cell_contents) and cell.cell_contents.__class__.__name__ == "function":
                out = cell.cell_contents
                cell.cell_contents = lambda event: (self.events.append(event), out(event))[1]
                break

    async def look(self, code):
        return Reply(True, f"Element 7:\nTree: full\n7 {self.field}\n9 button Go\n")

    async def window(self, code):
        return Reply(True, f'Window 0, App: "Chat"\nTree: full\n1 text Welcome\n7 {self.field}\n9 button Go\n')

    async def step(self, title, code):
        authorize = self.run.authorize
        authorize._run.say("step", n=1, title=title, dry=False)  # noqa: SLF001
        return await self.run.step(title, APP + code, said=WHOLE)  # so a password that it types is not in the way

    def ways_out(self):
        return {"task": self.judge.tasks, "steps": self.judge.steps, "events": [str(e.fields) for e in self.events],
                "log": [record.getMessage() for record in self.caplog.records]}

    def leaks(self, *texts):
        return [(way, text) for way, told in self.ways_out().items() for one in told for text in texts if text in one]


def test_every_method_that_sends_input_has_its_line():
    assert set(KINDS) == set(INPUT_METHODS)


@pytest.mark.parametrize("safe", [False, True])
@pytest.mark.parametrize("kind", [*KINDS, *SHAPES])
async def test_a_step_and_the_ones_after_it_tell_nothing_of_a_password(kind, safe, caplog):
    code = {**KINDS, **SHAPES}[kind]
    told = Told(safe, caplog)
    await told.step("Fill in the password", f'app.element(7).type_text("{SECRET}")')
    assert told.events and told.judge.steps == [] and len(told.run.questions) == safe
    asked = len(told.run.questions)
    await told.step(f"Use {SECRET} there", code)
    if safe and SECRET in code:
        # Typing where a password goes: asked about when it is one text into one named field, else left to the user.
        assert len(told.run.questions) == asked + (kind == "type_text") and told.judge.steps == []
    told.run.authorize.saw(f'Window 0, App: "Chat"\nTree: full\n1 text {SECRET}\n7 {FIELD} {SECRET}\n9 button Sign in\n')
    await told.step(f"Sign in with {SECRET}", "app.element(9).click()")
    assert told.judge.steps  # the last step is told, without it
    assert told.leaks(SECRET) == []


@pytest.mark.parametrize("keys", [["4", "7", "1", "1", "0", "8"], ["KP_4", "numpad7", "1", "1", "0", "8"]])
async def test_a_code_typed_key_by_key_is_told_nowhere(keys, caplog):
    told = Told(True, caplog)
    told.run.authorize.saw(PAGE)
    for key in keys:
        await told.step("Go on", f'app.element(7).press_key("{key}")')
    assert told.run.questions == [] and told.judge.steps == []  # each is left to the user
    looks(told, Reply(True, PAGE))  # keys were sent there since it was read
    await told.step("Confirm 471108", "app.element(9).click()")
    assert told.judge.steps and told.leaks("471108") == []


async def test_a_step_that_uses_what_an_earlier_one_kept_for_a_password_is_not_run_and_not_sent(caplog):
    told = Told(True, caplog, field="text field Message")
    told.run.authorize.saw(PAGE.replace(FIELD, "text field Message"))
    ready = await told.step("Get ready", f'word = "{SECRET}"\ndef go():\n    app.element(7).type_text(word)')
    assert not isinstance(ready, str)  # no field for a password was there yet, so what it types was no secret either
    told.field, told.judge.steps[:] = FIELD, []
    told.run.authorize.saw(PAGE)
    assert await told.step("Fill it in", "go()") == NAME_THE_FIELD
    assert await told.step("Again", "go()") == NAME_THE_FIELD
    assert told.run.questions == [] and told.judge.steps == [] and told.leaks(SECRET) == []


async def test_never_for_the_task_does_not_spare_the_question_about_a_password(caplog):
    told = Told(True, caplog)
    told.judge.answers["task"] = "never"
    await told.step("Fill it in", f'app.element(7).type_text("{SECRET}")')
    assert len(told.run.questions) == 1


async def test_what_was_typed_is_forgotten_with_the_task(caplog):
    told = Told(True, caplog)
    await told.step("Fill it in", f'app.element(7).type_text("{SECRET}")')
    authorize = told.run.authorize
    assert SECRET not in authorize.hides(f"x {SECRET}")
    authorize.ended(stopped=False)
    assert authorize.hides(f"x {SECRET}") == f"x {SECRET}"


# --- what is not seen whole is no "no" -------------------------------------------------------------------------------

CHATTED = 'Window 0, App: "Chat"\nTree: full\n1 text Ben: hi\n9 button Go\n'


def looks(told, answer):
    reads = []

    async def look(code):
        reads.append(code)
        return answer
    told.run.authorize._look = look  # noqa: SLF001
    return reads


@pytest.mark.parametrize("code", ["app.click(10, 20)", 'app.press_key("Return")'])
async def test_a_point_or_a_key_in_an_app_not_read_is_looked_at_and_else_asked_about(code, caplog):
    for answer, questions in ((CHATTED, 0), (None, 1)):
        told = Told(False, caplog, field="text field Message")
        reads = looks(told, Reply(answer is not None, answer or ""))
        await told.step("Go on", code)
        assert len(told.run.questions) == questions and len(reads) == 1
        assert len(told.judge.steps) == 1 - questions


async def test_a_window_too_long_to_send_says_so_and_a_key_there_is_asked_about(caplog):
    lines = "\n".join(f"{n} text line number {n} of the long window" for n in range(10, 600))
    long = f'Window 0, App: "Chat"\nTree: full\n1 dialog Empty the bin?\n9 button Go\n{lines}\n'
    told = Told(False, caplog, field="text field Message")
    looks(told, Reply(False, ""))
    told.run.authorize.saw(long)
    await told.step("Go on", 'app.press_key("Return")')
    assert len(told.run.questions) == 1
    looks(told, Reply(True, long))
    await told.step("Go on", "app.element(9).click()")
    assert len(told.run.questions) == 1 and "left out here" in told.judge.steps[-1]


async def test_the_model_is_told_the_title_and_the_code_an_earlier_step_left(caplog):
    told = Told(False, caplog, field="text field Message")
    told.run.authorize.saw(CHATTED)
    looks(told, Reply(True, CHATTED))
    await told.step("Get ready", "go = app.element(9).click")
    await told.step("Empty the bin", "go()")
    assert "go = app.element(9).click" in told.judge.steps[-1]
    assert "title for it, which may be wrong: Empty the bin" in told.judge.steps[-1]


async def test_the_model_is_told_a_text_an_earlier_step_left_in_a_name(caplog):
    told = Told(False, caplog, field="text field Message")
    told.run.authorize.saw(CHATTED)
    await told.step("Get ready", 'c = "drop table x"')
    await told.step("Go on", "app.element(9).type_text(c)")
    assert "drop table x" in told.judge.steps[-1]


# --- a task that another agent drives (MCP), in Normal mode, until the user has decided -------------------------------

TERMINAL, RUN, SEARCH, OTHER = (f'computer.app("{name}")' for name in ("Windows Terminal", "Run", "SearchHost", "Whatever"))
NOTEPAD = 'computer.app("Notepad")'


@pytest.mark.parametrize("title, code, element, on_main, here", [
    # Asked about on main with the same switch off: each still is.
    ("Go on", TERMINAL + '.type_text("ls\\n")', "text area", True, True),
    ("Go on", TERMINAL + '.type_text("rm -rf old\\n")', "text area", True, True),
    ("Go on", TERMINAL + '.press_key("Return")', "text area", True, True),
    ("Go on", RUN + '.type_text("notepad\\n")', "text field Open", True, True),
    ("Go on", SEARCH + '.type_text("notepad\\n")', "text field Search", True, True),
    # Asked about here only: a word of the gate's.
    ("Delete the note", NOTEPAD + ".element(7).click()", "button OK", False, True),
    ("Go on", NOTEPAD + ".element(7).click()", "button Send", False, True),
    ("Go on", NOTEPAD + ".element(7).click()", "button Pay", False, True),
    ("Go on", NOTEPAD + ".element(7).click()", "button Don't Save", False, True),
    # In neither.
    ("Go on", NOTEPAD + ".element(7).click()", "button Save", False, False),
    ("Go on", NOTEPAD + '.press_key("Return")', "button OK", False, False),
    ("Go on", NOTEPAD + '.element(7).type_text("hi\\n")', "text area", False, False),
    ("Go on", NOTEPAD + ".click(10, 20)", "button OK", False, False),
])
async def test_a_driven_step_with_no_model_is_asked_about_no_less_than_before_the_modes(title, code, element, on_main, here):
    run = Steps(element, apps=WINDOWS, confirm=False)
    run.authorize.ask_first = AskFirst(None, "")
    await run.step(title, code)
    assert bool(run.questions) == here >= on_main


async def test_a_driven_step_to_an_app_that_is_not_known_is_still_not_run():
    run = Steps("text field", apps=WINDOWS, confirm=False)
    run.authorize.ask_first = AskFirst(None, "")
    assert isinstance(await run.step("Go on", OTHER + '.type_text("x\\n")'), str) and run.questions == []
