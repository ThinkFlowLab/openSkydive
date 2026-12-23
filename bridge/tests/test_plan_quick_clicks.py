"""run_plan may have the picture after a click that nobody looks at taken early (driver patch 0013); no one else may."""

from types import SimpleNamespace

import pytest

from openskydive_bridge import authorizer as authorizer_module
from openskydive_bridge import driver_options
from openskydive_bridge.authorizer import BRIDGE_ONLY_NOTE, quick_element_click
from openskydive_bridge.gate import Gate, takes_over_input
from openskydive_bridge.jiuwen_agent import JiuwenAgent, ToolkitDesktop
from openskydive_bridge.scope import EveryApp

from .test_always_ask import authorizer_for
from .test_plan_runner import Calculator, plan, press, runner

QUICK = 'computer.app("Wizard").element(3).click(settle="reported")'
PLAIN = 'computer.app("Wizard").element(3).click()'


class QuickCalculator(Calculator):
    """A Calculator whose driver has the patch, with the setting on."""

    quick_clicks = True

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.quick: list[bool] = []

    async def act(self, title, code, *, quick=False, **options):
        self.quick.append(quick)
        assert quick == ('settle="reported"' in code), code
        return await super().act(title, code, **options)


KEY = {"kind": "key", "title": "Press Return", "text": "enter", "expect": {"kind": "none"}}
TYPE = {"kind": "type", "title": "Type 8", "text": "8", "expect": {"kind": "none"}}
POINT = {"kind": "click", "title": "Click a point", "at": [100, 200], "expect": {"kind": "none"}}
WAIT = {"kind": "wait", "title": "Wait", "seconds": 0.1, "expect": {"kind": "none"}}


async def test_only_an_unchecked_click_before_another_click_by_number_is_quick():
    desktop = QuickCalculator()
    outcome = await runner(desktop)(plan(press(9, "7"), press(10, "8"), press(11, "9", "789")))
    assert outcome.complete, outcome.text
    assert desktop.quick == [True, True, False] and desktop.display == "789"
    assert [record.get("quick") for record in outcome.records] == [True, True, None]


async def test_a_step_with_a_check_and_the_last_step_keep_the_whole_wait():
    desktop = QuickCalculator()
    outcome = await runner(desktop)(plan(press(9, "7", "7"), press(10, "8")))
    assert outcome.complete and desktop.quick == [False, False]
    alone = QuickCalculator()
    await runner(alone)(plan(press(9, "7")))
    assert alone.quick == [False]


@pytest.mark.parametrize("following", [KEY, TYPE, POINT, WAIT], ids=lambda step: step["title"])
async def test_a_click_before_a_step_that_does_not_look_at_its_element_keeps_the_whole_wait(following):
    desktop = QuickCalculator()
    await runner(desktop)(plan(press(9, "7"), following, press(10, "8")))
    assert desktop.quick and not desktop.quick[0]


@pytest.mark.parametrize("first", [press(10, "8"), {**press(9, "7"), "title": "Delete the file"}],
                         ids=["same element next", "risky title"])
async def test_a_click_likely_to_change_the_next_button_or_open_a_dialog_keeps_the_whole_wait(first):
    desktop = QuickCalculator()
    await runner(desktop)(plan(first, press(10, "8"), press(11, "9")))
    assert desktop.quick == [False, True, False]


async def test_a_click_on_a_control_the_plan_asks_about_keeps_the_whole_wait():
    class Shop(QuickCalculator):
        def tree(self):
            return super().tree().replace("9 button 7", "9 button Pay")

    desktop = Shop()
    await runner(desktop)(plan({**press(9, "Pay"), "title": "Press the button"}, press(10, "8")))
    assert desktop.quick and not desktop.quick[0]


@pytest.mark.parametrize("changed_from", ["the click", "the look before the next click"])
async def test_a_next_button_that_changed_is_seen_before_its_click_or_found_after_it(changed_from):
    """A quick click makes the next one come sooner, so the next button may become "Pay" before or after it is read."""

    class Changing(QuickCalculator):
        changed = False

        def tree(self):
            return super().tree().replace("10 button 8", "10 button Pay") if self.changed else super().tree()

        async def act(self, title, code, **options):
            pressed_before = len(self.quick)
            if pressed_before == 1:
                self.changed = True  # after the look at it, just before its click lands
            reply = await super().act(title, code, **options)
            if changed_from == "the click":
                self.changed = True
            return reply

    desktop = Changing()
    outcome = await runner(desktop)(plan(press(9, "7"), press(10, "8"), press(11, "9")))
    assert not outcome.complete, outcome.text
    if changed_from == "the click":
        assert desktop.quick == [True]  # not pressed
    else:
        assert desktop.quick == [True, True] and "which step 2 pressed" in outcome.text


class Late(QuickCalculator):
    """Its button 7 shows as ``name`` once ``after`` clicks were made, and is gone after ``gone`` of them."""

    def __init__(self, name, after, gone=99):
        super().__init__()
        self.name, self.after, self.gone = name, after, gone

    def tree(self):
        shown = super().tree()
        if len(self.quick) >= self.gone:
            return "\n".join(line for line in shown.split("\n") if "9 button 7" not in line)
        return shown.replace("9 button 7", f"9 button {self.name}") if len(self.quick) >= self.after else shown


async def test_a_pressed_button_whose_new_name_is_reported_late_stops_the_plan_one_step_later():
    """A quick click makes the look at the pressed button come sooner too, maybe before the app reports its new name.
    One step later it is looked at again: no further step runs, and a button gone by the end is not missed."""
    desktop = Late("Pay", after=2, gone=3)
    outcome = await runner(desktop)(plan(press(9, "7"), press(10, "8"), press(11, "9")))
    assert desktop.quick == [True, True]
    assert not outcome.complete and "which step 1 pressed" in outcome.text, outcome.text
    assert "Pay" in outcome.pressed_risky


async def test_a_new_name_reported_after_the_plans_last_click_is_found_at_the_end():
    desktop = Late("Archive", after=2)
    outcome = await runner(desktop)(plan(press(9, "7"), press(10, "8")))
    assert desktop.quick == [True, False]
    assert not outcome.complete and "which step 1 pressed" in outcome.text, outcome.text


async def test_a_button_pressed_twice_may_become_what_the_second_press_said():
    """The first press, by a quick click, is settled before the second one: it is not blamed for the new name."""
    desktop = Late("Pause", after=3)
    pauses = {**press(9, "7"), "expect": {"kind": "tree_text", "text": "button Pause"}}
    outcome = await runner(desktop)(plan(press(9, "7"), press(10, "8"), pauses))
    assert outcome.complete, outcome.text


async def test_without_the_setting_or_the_patch_every_step_is_as_before():
    desktop = Calculator()  # no quick_clicks, and an act that does not take ``quick``
    outcome = await runner(desktop)(plan(press(9, "7"), press(10, "8"), press(11, "9")))
    assert outcome.complete and not any("settle" in code for _, code in desktop.log)
    assert all("quick" not in record for record in outcome.records)


async def test_the_authorizer_lets_only_the_plans_own_click_have_an_early_picture():
    authorizer, _, _ = authorizer_for()
    assert await authorizer("Press Next", QUICK, quick=True) is None
    assert await authorizer("Press Next", QUICK) == BRIDGE_ONLY_NOTE  # the model's own code
    for code in ('computer.app("Wizard").element(3).click(settle="none")',
                 'computer.app("Wizard").element(3).click(settle="reported", observe="none")',
                 'computer.app("Wizard").element(3).click(ClickOption(count=2), settle="reported")',
                 'computer.app("Wizard").element(True).click(settle="reported")',
                 'computer.app("Wizard").element(n).click(settle="reported")',
                 'computer.app("Wizard").click(at=(1, 2), settle="reported")',
                 'computer.click(at=(1, 2), settle="reported")',
                 f'{QUICK}\n{QUICK}', f'x = {QUICK}', f'print({QUICK})'):
        assert not quick_element_click(code), code
        assert await authorizer("Press Next", code, quick=True) == BRIDGE_ONLY_NOTE, code


async def test_the_plans_word_is_kept_when_the_step_is_judged_again_after_a_wait(monkeypatch):
    """An app opened a command line while a question or a pause was waited out, so the step is judged anew."""
    monkeypatch.setattr(authorizer_module, "LOOK_AGAIN_S", -1.0)
    authorizer, _, _ = authorizer_for()
    found = [None, object(), None, None]  # the first look, the one after the wait, and both looks of the second time
    looks = []

    async def runs_command(code):
        looks.append(code)
        return object(), found[len(looks) - 1]

    authorizer._commands = SimpleNamespace(allowed=lambda *_: None)
    authorizer._runs_command = runs_command
    assert await authorizer("Press Next", QUICK, quick=True) is None
    assert len(looks) == 4


async def test_a_step_carries_the_plans_word_only_when_it_is_given():
    asked = []

    async def authorize(title, code, **options):
        asked.append(options)

    agent = JiuwenAgent({})
    agent._authorize = authorize
    await agent._gated("Click", QUICK)
    await agent._gated("Click", QUICK, quick=True)
    assert asked == [{}, {"quick": True}]


async def test_toolkit_desktop_passes_the_word_only_when_set_and_the_receipt_on():
    asked, seen = [], []
    receipt = "Performed click via native_pointer"

    class Toolkit:
        async def call(self, name, inputs):
            return SimpleNamespace(success=True, data={"content": receipt}, error=None)

    async def authorize(title, code, **options):
        asked.append(options)

    desktop = ToolkitDesktop(Toolkit(), authorize, saw=seen.append, quick_clicks=True)
    assert desktop.quick_clicks and not ToolkitDesktop(Toolkit(), authorize).quick_clicks
    assert (await desktop.act("Press", QUICK, quick=True)).text == receipt
    await desktop.act("Press", PLAIN)
    assert asked == [{"risky": False, "quick": True}, {"risky": False}]


def test_the_gate_judges_the_click_the_same_with_and_without_the_early_picture():
    for label in ("Next", "Delete account", "Send"):
        for options in ({}, {"confirm": False}, {"confirm_all": True}):
            gate = Gate("act", EveryApp(), **options)
            assert gate.check(label, QUICK) is gate.check(label, PLAIN), (label, options)
    assert takes_over_input(QUICK) == takes_over_input(PLAIN)
    assert Gate("dry", EveryApp()).check("Next", QUICK) is Gate("dry", EveryApp()).check("Next", PLAIN)


async def test_a_quick_click_on_a_risky_control_is_still_asked_about():
    """The words of the numbered control reach the question through the same record as for a plain click."""
    tree = 'app=1 window=1 "Wizard"\nTree: full\n\t3 button Delete account\n\t4 button Next\n'
    asked = []
    for code, options in ((PLAIN, {}), (QUICK, {"quick": True})):
        authorizer, _, questions = authorizer_for(confirm=True)
        authorizer.saw(tree)
        assert await authorizer("Press it", code, **options) is None  # the stand-in user says yes
        asked.append(questions)
    assert asked[0] == asked[1] and len(asked[0]) == 1, asked


def test_it_is_on_by_default_on_windows_only_needs_the_patch_and_0_turns_it_off(monkeypatch):
    name = driver_options.PLAN_QUICK_CLICKS
    assert not driver_options.plan_quick_clicks({}, "win32")  # conftest: the driver has no patch 0013
    monkeypatch.setattr(driver_options, "element_click_supported", lambda: True)
    for env in ({}, {name: ""}, {name: "1"}):
        assert driver_options.plan_quick_clicks(env, "win32")
    for value in ("0", " 0 "):
        assert not driver_options.plan_quick_clicks({name: value}, "win32")

    def asked():
        raise AssertionError("the driver is looked at only on Windows")

    monkeypatch.setattr(driver_options, "element_click_supported", asked)
    for system in ("darwin", "linux"):
        for env in ({}, {name: "1"}):
            assert not driver_options.plan_quick_clicks(env, system)
