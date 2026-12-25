"""A run_plan step that types says which window it types into, and no other window ever gets the text."""

import pytest

from openskydive_bridge.plan_steps import InvalidStep, read_plan, step_code

from .test_plan_runner import Calculator, PlanRun, RENUMBERED, plan, press, runner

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
