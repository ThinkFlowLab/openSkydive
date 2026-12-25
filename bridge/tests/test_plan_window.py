"""A run_plan step that types says which window it types into, and no other window ever gets the text."""

import re
from types import SimpleNamespace

import pytest

from openskydive_bridge.arbiter import Arbiter
from openskydive_bridge.authorizer import Authorizer
from openskydive_bridge.confirmation import Confirmations
from openskydive_bridge.gate import Gate
from openskydive_bridge.jiuwen_agent import ToolkitDesktop
from openskydive_bridge.plan_steps import InvalidStep, read_plan, step_code
from openskydive_bridge.run import Run
from openskydive_bridge.scope import EveryApp

from .test_plan_runner import HELD, RENUMBERED, Calculator, PlanRun, Reply, Watch, plan, press, runner

NONE = {"kind": "none"}


def types(text="12+7", **extra) -> dict:
    return {"kind": "type", "title": f"Type {text}", "text": text, "expect": NONE, **extra}


def acts(desktop) -> list[str]:
    return [code for what, code in desktop.log if what == "act"]


def with_window(number: int, *flags: str) -> str:
    """The heading of another window of the app, as the driver writes it when several are read."""
    return f'Window {number}: "Paste" ({", ".join(("current", *flags))}); window={number}\n'


class Opens(Calculator):
    """While the user is asked, a sheet of the app opens and becomes its current window."""

    async def act(self, title, code, *, risky=False, ready=None):
        async def after_the_question():
            self.head = 'App: "计算器".\n' + with_window(3, "modal", "parent=0")
            await ready()

        return await super().act(title, code, risky=risky, ready=after_the_question)


@pytest.mark.parametrize("step, call", [
    (types(window=0), 'type_text("12+7", window=0)'),
    (types(window="0"), 'type_text("12+7", window=0)'),
    ({"kind": "key", "title": "Press Return", "text": "return", "window": 0, "expect": NONE},
     'press_key("return", window=0)'),
])
async def test_the_step_goes_to_the_window_it_names(step, call):
    desktop = Calculator()
    await runner(desktop)(plan(step))
    # The code the question and the gate are given is the code that runs, with the window in it.
    assert acts(desktop) == [f'computer.app("Calculator").{call}']


async def test_a_step_with_no_window_is_sent_as_before_and_none_is_filled_in():
    desktop = Calculator()
    await runner(desktop)(plan(types()))
    assert acts(desktop) == ['computer.app("Calculator").type_text("12+7")']


async def test_nothing_is_typed_when_the_app_has_another_current_window():
    outcome = await runner(desktop := Calculator())(plan(types(window=4)))
    assert not acts(desktop)
    assert "window 4 is not the app's current window, which is window 0" in outcome.text


async def test_nothing_is_typed_when_the_tree_does_not_tell_the_current_window():
    desktop = Calculator()
    desktop.head = 'App: "计算器".\n'
    outcome = await runner(desktop)(plan(types(window=0)))
    assert not acts(desktop) and "cannot be told" in outcome.text


async def test_a_window_number_from_before_a_reset_is_not_used():
    desktop = Calculator()
    run = runner(desktop)
    run._watch.ids_current = lambda app: False
    run._watch.session = 2
    outcome = await run(plan(types(window=0)))
    assert not acts(desktop) and RENUMBERED in outcome.text


async def test_nothing_is_typed_when_a_dialog_opened_while_the_user_was_asked():
    desktop = Opens()
    outcome = await runner(desktop)(plan(types(window=0, risky=True)))
    assert desktop.risky == [True]
    assert desktop.display == "0"
    assert "not run: window 0 is not the app's current window, which is window 3" in outcome.text


async def test_a_step_after_one_that_opened_a_dialog_does_not_type_into_either_window():
    desktop = Calculator()

    def opens(it):
        it.head = 'App: "计算器".\n' + with_window(3, "modal", "parent=0")

    desktop.after_press = opens
    first = press(9, "7", expect={"kind": "screen_change"})
    from .driver_fixtures import CALC_KEYS
    first["element"] = CALC_KEYS["7"][0]
    outcome = await runner(desktop)(plan(first, types(window=0)))
    assert [code for code in acts(desktop) if "type_text" in code] == []
    assert "window 0 is not the app's current window" in outcome.text or "dialog" in outcome.text


@pytest.mark.parametrize("step, why", [
    (types(window=True), "whole number"), (types(window=-1), "whole number"), (types(window="front"), "whole number"),
    (types(window=0, element=5, label="Name"), "without an element"),
    ({"kind": "click", "title": "Press", "at": [1, 1], "window": 0, "expect": NONE}, "without an element"),
])
def test_a_window_that_cannot_be_read_is_refused(step, why):
    with pytest.raises(InvalidStep, match=why):
        read_plan(plan(step), None)


def test_the_window_is_not_part_of_a_click():
    step = read_plan(plan({"kind": "click", "title": "Press", "at": [1, 1], "expect": NONE}), None).steps[0]
    assert step.window is None and "window" not in step_code("Calculator", step)


DIALOG = 'App: "计算器".\n' + with_window(3, "modal", "parent=0")


async def test_a_dialog_that_opened_during_a_wait_keeps_the_text_back():
    desktop = Calculator()

    async def sleep(_seconds):
        desktop.head = DIALOG

    outcome = await PlanRun(desktop, sleep=sleep)(
        plan({"kind": "wait", "title": "Wait", "seconds": 5, "expect": NONE}, types(window=0)))
    assert not acts(desktop) and "not run" in outcome.text


async def test_a_dialog_that_an_unchecked_step_opened_keeps_the_next_text_back():
    class Slash(Calculator):
        async def act(self, title, code, *, risky=False, ready=None):
            reply = await super().act(title, code, risky=risky, ready=ready)
            self.head = DIALOG
            return reply

    desktop = Slash()
    outcome = await runner(desktop)(plan(types("/", window=0), types("12", window=0)))
    assert acts(desktop) == ['computer.app("Calculator").type_text("/", window=0)']
    assert "2. Type 12 -> not run" in outcome.text


async def test_a_driver_reset_while_the_user_was_asked_ends_the_window_number():
    class Resets(Calculator):
        async def act(self, title, code, *, risky=False, ready=None):
            async def after_the_question():
                run._watch.ids_current = lambda app: False
                await ready()

            return await super().act(title, code, risky=risky, ready=after_the_question)

    desktop = Resets()
    run = runner(desktop)
    outcome = await run(plan(types(window=0, risky=True)))
    assert desktop.display == "0" and RENUMBERED in outcome.text


# ---- a look at the window leaves every other check of the step as it was --------------------------------------

def key(name, **extra) -> dict:
    return {"kind": "key", "title": f"Press {name}", "text": name, "expect": NONE, **extra}


@pytest.mark.parametrize("window", [{}, {"window": 0}])
@pytest.mark.parametrize("steps", [
    lambda w: (key("tab"), key("return", **w)),
    lambda w: (key("tab"), key("space", **w)),
    lambda w: (types("1"), key("tab"), key("return", **w)),
    lambda w: (key("tab", **w), types("1", **w), key("return", **w)),  # a look before each step
])
async def test_a_key_that_presses_what_tab_moved_to_is_asked_about_with_a_window_too(steps, window):
    desktop = Calculator()
    desktop.extra = '\n61 button "Pay now" (focused)\n'
    planned = steps(window)
    await runner(desktop)(plan(*planned))
    assert desktop.risky == [False] * (len(planned) - 1) + [True]


@pytest.mark.parametrize("window", [{}, {"window": 0}])
async def test_typing_after_tab_with_a_password_field_in_the_window_is_asked_about_with_a_window_too(window):
    desktop = Calculator()
    desktop.extra = "\n61 secure text field Password\n"
    await runner(desktop)(plan(key("tab"), types("abc", **window), types("def", **window)))
    assert desktop.risky == [False, True, True]  # neither look, before the step or after the yes, forgets the Tab


class MovesByItself(Calculator):
    """The page puts the focus in ``then`` by itself, once the first step ran or, ``while_asked``, before the yes."""

    def __init__(self, start, then, while_asked=False):
        super().__init__()
        self.focus, self.then, self.while_asked = start, then, while_asked

    def tree(self):
        tree = re.sub("(?m)^Reported AX focus.*\n", "", super().tree())
        fields = "\n60 text field Name\n61 secure text field Password\n"
        return f"{tree}{fields}Reported AX focus in window 0 at capture: element {self.focus}.\n"

    async def act(self, title, code, *, risky=False, ready=None):
        if self.while_asked and risky:
            self.focus = self.then
        reply = await super().act(title, code, risky=risky, ready=ready)
        if not self.while_asked:
            self.focus = self.then
        return reply


@pytest.mark.parametrize("while_asked", [False, True], ids=["after a step", "while asked"])
async def test_typing_is_asked_about_from_the_look_that_shows_the_focus_in_a_password_field_on(while_asked):
    desktop = MovesByItself(60, 61, while_asked)
    steps = types("ab", element=60, label="Name"), types("cd", window=0, risky=while_asked), types("ef"), key("5")
    await runner(desktop)(plan(*steps))
    assert desktop.risky == [False, True, True, True]  # the last two give no window: what the look showed still counts


async def test_a_step_after_that_look_that_puts_the_focus_elsewhere_ends_the_question():
    desktop = MovesByItself(60, 61)
    steps = (types("ab"), types("cd", window=0), types("ef", element=60, label="Name"), types("gh"))
    await runner(desktop)(plan(*steps))
    assert desktop.risky == [False, True, False, False]


@pytest.mark.parametrize("window", [{}, {"window": 0}])
async def test_a_look_at_the_window_does_not_end_a_question_asked_without_it(window):
    desktop = MovesByItself(61, 60)
    await runner(desktop)(plan(types("ab"), types("cd", **window), types("ef")))
    assert desktop.risky == [True, True, True]


async def test_a_password_field_that_only_the_look_shows_counts_after_a_tab():
    """The focus the driver reports may lag: Tab may have moved it into the field that has just appeared."""
    class Appears(Calculator):
        async def act(self, title, code, *, risky=False, ready=None):
            reply = await super().act(title, code, risky=risky, ready=ready)
            self.extra = "\n61 secure text field Password\nReported AX focus in window 0 at capture: element 9.\n"
            return reply

    desktop = Appears()
    desktop.extra = "\nReported AX focus in window 0 at capture: element 9.\n"
    await runner(desktop)(plan(key("tab"), types("abc", window=0)))
    assert desktop.risky == [False, True]


@pytest.mark.parametrize("asked", [True, False])
@pytest.mark.parametrize("window", [{}, {"window": 0}])
async def test_the_look_just_before_the_step_does_not_end_its_accounting(window, asked, monkeypatch):
    """It is taken after a yes, and after a permission that took long without a question. The step still counts as
    taking the mouse and keyboard over while it runs: what the user does then pauses it."""
    confirmations = Confirmations()
    run = Run("t", lambda event: None)
    arbiter = Arbiter(lambda: confirmations.waiting)
    arbiter.begin(run.say)
    authorizer = Authorizer(run, Gate("act", EveryApp(), False), confirmations, arbiter,
                            on_refused=lambda title, code: None, hands_only_taking_over=True,
                            app_input_takes_over=True)
    app, during = Calculator(), []

    class Connection:
        async def call(self, _name, arguments):
            reply = await app.read(arguments["code"])
            return SimpleNamespace(isError=not reply.ok, content=[SimpleNamespace(type="text", text=reply.text)])

    async def call(_name, _arguments):
        during.append(authorizer.taking_over_now)
        return SimpleNamespace(success=True, data={"content": "ok"}, error=None)

    async def look(_title, code):
        return await authorizer.may_look(code)

    if not asked:
        monkeypatch.setattr("openskydive_bridge.plan_runner.RECHECK_AFTER", -1)
    desktop = ToolkitDesktop(SimpleNamespace(connection=Connection(), call=call), authorizer, look=look)
    outcome = await PlanRun(desktop)(plan(types(risky=asked, **window)))
    assert outcome.records[0].get("rechecked", False) == bool(window)
    assert during == [True]


async def test_nothing_is_typed_when_a_dialog_came_to_block_the_window_while_the_user_was_asked():
    class Blocks(Calculator):
        async def act(self, title, code, *, risky=False, ready=None):
            async def after_the_question():
                self.blocked = "Blocked by: 3\n"
                await ready()

            return await super().act(title, code, risky=risky, ready=after_the_question)

    desktop = Blocks()
    outcome = await runner(desktop)(plan(types(window=0, risky=True)))
    assert "1. Type 12+7 -> not run: while the user was asked" in outcome.text and "window 3" in outcome.text


async def test_what_the_user_changed_in_a_pause_during_that_look_still_stops_the_plan():
    """The look waits a pause out: its tree is not what the app is compared with after the pause."""
    watch = Watch()

    class Paused(Calculator):
        sent = 0

        async def act(self, title, code, *, risky=False, ready=None):
            before = watch.pauses
            await ready()
            if watch.pauses != before:
                return HELD  # as ToolkitDesktop
            self.sent += 1
            return Reply(True, "ok")

        async def look(self, code):
            if not watch.pauses:
                watch.pauses += 1
                self.display = "555"
            return await super().read(code)

    desktop = Paused()
    outcome = await PlanRun(desktop, watch=watch)(plan(types(window=0, risky=True)))
    assert not desktop.sent and "the run was paused, and since then the app is not as it was" in outcome.text


# ---- the look at the window after the user's yes ---------------------------------------------------------------

class Asked(Calculator):
    """``meanwhile`` happens while the user is asked; ``sent`` is what still went to the app after the yes."""

    def __init__(self, meanwhile):
        super().__init__()
        self.meanwhile, self.answer, self.sent = meanwhile, None, []

    async def act(self, title, code, *, risky=False, ready=None):
        async def after_the_question():
            self.meanwhile(self)
            await ready()

        reply = await super().act(title, code, risky=risky, ready=after_the_question if ready else None)
        self.sent.append(code)
        return reply

    async def read(self, code):
        reply = await super().read(code)
        return self.answer(reply) if self.answer else reply


@pytest.mark.parametrize("answer", [
    lambda reply: Reply(False, "ComputerUseError: boom"),
    lambda reply: "Not run: Private mode shares only \"Notes\".",
    lambda reply: Reply(True, reply.text.replace("Tree: full", "Tree: diff")),
    lambda reply: Reply(True, reply.text.replace("Tree: full", "Tree: unchanged")),
], ids=["failed", "refused", "diff", "unchanged"])
async def test_nothing_is_typed_when_the_window_cannot_be_read_whole_after_the_yes(answer):
    desktop = Asked(lambda it: setattr(it, "answer", answer))
    outcome = await runner(desktop)(plan(types(window=0, risky=True)))
    assert desktop.risky == [True] and not desktop.sent
    assert "1. Type 12+7 -> not run: which window is current could not be read" in outcome.text


async def test_a_step_stopped_by_that_look_reports_the_app_as_it_is_now():
    def dialog(it):
        it.head, it.display = DIALOG, "555"

    desktop = Asked(dialog)
    outcome = await runner(desktop)(plan(types(window=0, risky=True)))
    assert not desktop.sent and "not run" in outcome.text
    assert "555" in outcome.text.split("The app now:")[1]


async def test_the_steps_after_that_look_are_judged_by_what_it_showed():
    def password(it):
        it.extra = "\n61 secure text field Password\n"

    desktop = Asked(password)
    await runner(desktop)(plan(types("ab", window=0, risky=True), key("tab"), types("cd")))
    assert desktop.risky == [True, False, True]  # the password field came while the user was asked
