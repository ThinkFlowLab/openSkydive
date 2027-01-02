"""run_plan may have the picture after a click that nobody looks at left out (driver patch 0027); no one else may."""

import base64
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from openskydive_bridge import authorizer as authorizer_module
from openskydive_bridge import driver_options
from openskydive_bridge.authorizer import BRIDGE_ONLY_NOTE, quick_element_click
from openskydive_bridge.code_apps import CodeApps, Reading
from openskydive_bridge.gate import Gate, takes_over_input
from openskydive_bridge.jiuwen_agent import JiuwenAgent, ToolkitDesktop
from openskydive_bridge.plan_runner import UNTOLD, PlanRun, PlanState, Reply
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.window_frames import DeliveredFrames

from .test_always_ask import authorizer_for
from .test_plan_runner import Calculator, Watch, plan, press, runner

QUICK = 'computer.app("Wizard").element(3).click(observe="none")'
REPORTED = 'computer.app("Wizard").element(3).click(settle="reported")'  # on Linux
PLAIN = 'computer.app("Wizard").element(3).click()'


class QuickCalculator(Calculator):
    """A Calculator whose driver has the patch, with the setting on."""

    quick_clicks = driver_options.UNSEEN

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.quick: list[bool] = []  # whether each step was sent with no picture after it

    async def act(self, title, code, *, quick=False, **options):
        self.quick.append(quick)
        assert quick == (self.quick_clicks in code), code
        return await super().act(title, code, **options)


class LinuxCalculator(QuickCalculator):
    """Its driver answers early instead, and only a click that the plan does not wait for may ask for it."""

    quick_clicks = driver_options.REPORTED


async def waits(desktop, *steps) -> tuple[list[float], object]:
    """How long the plan waited by itself between each click and whatever it did next, and the plan's outcome."""
    now, came, waited = [0.0], [], []

    async def act(title, code, **options):
        reply = await type(desktop).act(desktop, title, code, **options)
        came.append(now[0])
        return reply

    async def read(code):
        if len(waited) < len(came):
            waited.append(round(now[0] - came[-1], 2))
        return await type(desktop).read(desktop, code)

    async def sleep(seconds):
        now[0] += seconds

    desktop.act, desktop.read = act, read
    outcome = await PlanRun(desktop, clock=lambda: now[0], sleep=sleep)(plan(*steps))
    return waited, outcome


KEY = {"kind": "key", "title": "Press Return", "text": "enter", "expect": {"kind": "none"}}
TYPE = {"kind": "type", "title": "Type 8", "text": "8", "expect": {"kind": "none"}}
POINT = {"kind": "click", "title": "Click a point", "at": [100, 200], "expect": {"kind": "none"}}
WAIT = {"kind": "wait", "title": "Wait", "seconds": 0.1, "expect": {"kind": "none"}}


async def test_a_click_before_another_click_by_number_is_quick():
    desktop = QuickCalculator()
    outcome = await runner(desktop)(plan(press(9, "7"), press(10, "8"), press(11, "9", "789")))
    assert outcome.complete, outcome.text
    assert desktop.quick == [True, True, True] and desktop.display == "789"
    assert [record.get("quick") for record in outcome.records] == [True, True, None]


async def test_on_linux_only_an_unchecked_click_before_another_click_by_number_asks_for_an_early_answer():
    desktop = LinuxCalculator()
    waited, outcome = await waits(desktop, press(9, "7"), press(10, "8"), press(11, "9", "789"))
    assert outcome.complete and desktop.quick == [True, True, False] and not any(waited), outcome.text
    assert [record.get("quick") for record in outcome.records] == [True, True, None]
    for steps in ([press(9, "7", "7"), press(10, "8")], [press(9, "7")], [press(9, "7"), KEY], [press(9, "7"), POINT],
                  [press(10, "8"), press(10, "8")], [{**press(9, "7"), "title": "Delete the file"}, press(10, "8")]):
        desktop = LinuxCalculator()
        waited, _ = await waits(desktop, *steps)
        assert not any(desktop.quick) and not any(waited), steps  # the driver's whole read, and no wait added to it


async def test_a_pause_or_a_new_instruction_during_a_quick_click_is_seen_before_the_next_one():
    """A touch of the mouse or keyboard pauses the run (hands_off.py), here while the first quick click is under way.
    The next click knows of the pause (PlanRun._after_pause), as after any other step: nothing read the app since the
    first one, so what the person changed cannot be told and no element is pressed by its number."""
    for what in ("pause", "instruction"):
        desktop, watch = QuickCalculator(), Watch()
        act = desktop.act

        async def touched(title, code, *, act=act, watch=watch, what=what, **options):
            reply = await act(title, code, **options)
            if what == "pause":
                watch.pauses = watch.pauses or 1
            else:
                watch.instruction = True
            return reply

        desktop.act = touched
        outcome = await runner(desktop, watch=watch)(plan(press(9, "7"), press(10, "8"), press(11, "9", "789")))
        if what == "instruction":
            assert desktop.quick == [True] and not outcome.complete, outcome.text
        else:
            assert desktop.quick == [True] and not outcome.complete and UNTOLD in outcome.text, outcome.text


@pytest.mark.parametrize("check", [{"kind": "tree_text", "text": "text 7"}, {"kind": "screen_change"}],
                         ids=lambda check: check["kind"])
async def test_a_checked_click_leaves_the_picture_out_and_waits_before_its_check(check):
    desktop = QuickCalculator()
    waited, outcome = await waits(desktop, {**press(9, "7"), "expect": check}, press(10, "8"))
    assert outcome.complete and desktop.quick == [True, True] and waited[0] == 0.5, outcome.text


async def test_a_dialog_that_opens_soon_after_a_checked_click_stops_the_plan():
    now, clicked = [0.0], []

    class Asking(QuickCalculator):
        def tree(self):
            if clicked and now[0] - clicked[0] >= 0.25:
                self.blocked = "Blocked by: 2\n"
            return super().tree()

        async def act(self, title, code, **options):
            reply = await super().act(title, code, **options)
            clicked.append(now[0])
            return reply

        async def read(self, code):
            now[0] += 0.1
            return await super().read(code)

    async def sleep(seconds):
        now[0] += seconds

    desktop = Asking()
    outcome = await PlanRun(desktop, clock=lambda: now[0], sleep=sleep)(
        plan(press(9, "7", "7"), press(10, "8", "78"), press(11, "9", "789")))
    assert not outcome.complete and len(clicked) == 1 and "now blocks" in outcome.text, outcome.text


@pytest.mark.parametrize("last", [press(9, "7"), press(9, "7", "7")], ids=["no check", "a check of the tree"])
async def test_the_last_step_waits_as_long_with_no_picture(last):
    desktop = QuickCalculator()
    waited, outcome = await waits(desktop, last)
    assert outcome.complete and desktop.quick == [True] and waited == [0.5], outcome.text
    assert "quick" not in outcome.records[0]


async def test_a_click_that_failed_is_not_waited_for_twice():
    class Broken(QuickCalculator):
        async def act(self, title, code, **options):
            await super().act(title, code, **options)
            return Reply(False, "ComputerUseError: stale_target")

    waited, outcome = await waits(Broken(), press(9, "7"))
    assert not outcome.complete and waited == [0.5], outcome.text


@pytest.mark.parametrize("following", [KEY, TYPE, POINT, WAIT], ids=lambda step: step["title"])
async def test_a_click_before_a_step_that_does_not_look_at_its_element_keeps_the_whole_wait(following):
    desktop = QuickCalculator()
    waited, outcome = await waits(desktop, press(9, "7"), following, press(10, "8"))
    assert desktop.quick[0] and waited[0] == 0.5 and "quick" not in outcome.records[0]


async def test_a_click_on_the_same_element_next_keeps_the_whole_wait():
    waited, outcome = await waits(QuickCalculator(), press(10, "8"), press(10, "8"), press(11, "9"))
    assert outcome.complete and waited == [0.5, 0, 0.5], outcome.text


async def test_a_click_with_a_risky_title_keeps_the_drivers_own_wait_and_picture():
    desktop = QuickCalculator()
    await runner(desktop)(plan({**press(9, "7"), "title": "Delete the file"}, press(10, "8"), press(11, "9")))
    assert desktop.quick == [False, True, True]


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
    assert desktop.quick == [True, True]
    assert not outcome.complete and "which step 1 pressed" in outcome.text, outcome.text


@pytest.mark.parametrize("reading", [0, 0.4], ids=["at once", "after slow looks"])
async def test_a_plan_that_stops_after_a_quick_click_reports_as_late_as_after_a_click_that_waited(reading):
    """The app may still be on its way to the click's result: the model must not be shown that as the app now."""
    clock = SimpleNamespace(now=0.0)

    class HalfWay(QuickCalculator):
        clicked = None

        def tree(self):
            shown = super().tree()
            if self.clicked is None:
                return shown
            half = clock.now < self.clicked + 0.45
            return shown.replace("10 button 8", "10 button Next page") + f"\n40 text {'Half-way' if half else 'Result'}"

        async def read(self, code):
            if self.clicked is not None:
                clock.now += reading
            return await super().read(code)

        async def act(self, title, code, **options):
            reply = await super().act(title, code, **options)
            self.clicked = clock.now
            return reply

    async def sleep(seconds):
        clock.now += seconds

    desktop = HalfWay()
    outcome = await PlanRun(desktop, clock=lambda: clock.now, sleep=sleep)(
        plan(press(9, "7"), press(10, "8"), press(11, "9")))
    assert desktop.quick == [True] and not outcome.complete, outcome.text
    assert "text Result" in outcome.text and "Half-way" not in outcome.text
    assert clock.now < 0.5 + 3 * reading + 0.01  # no longer than that: the looks count towards it


async def test_a_button_pressed_twice_may_become_what_the_second_press_said():
    """The first press, by a quick click, is settled before the second one: it is not blamed for the new name."""
    desktop = Late("Pause", after=3)
    pauses = {**press(9, "7"), "expect": {"kind": "tree_text", "text": "button Pause"}}
    outcome = await runner(desktop)(plan(press(9, "7"), press(10, "8"), pauses))
    assert outcome.complete, outcome.text


async def test_without_the_setting_or_the_patch_every_step_is_as_before():
    desktop = Calculator()  # no quick_clicks, and an act that does not take ``quick``
    outcome = await runner(desktop)(plan(press(9, "7"), press(10, "8"), press(11, "9")))
    assert outcome.complete and not any("settle" in code or "observe" in code for _, code in desktop.log)
    assert all("quick" not in record for record in outcome.records)


async def test_the_authorizer_lets_only_the_plans_own_click_have_an_early_picture():
    authorizer, _, _ = authorizer_for()
    for code in (QUICK, REPORTED):
        assert await authorizer("Press Next", code, quick=True) is None
        assert await authorizer("Press Next", code) == BRIDGE_ONLY_NOTE  # the model's own code
    for code in ('computer.app("Wizard").element(3).click(settle="none")',
                 'computer.app("Wizard").element(3).click(observe="none", settle="reported")',
                 'computer.app("Wizard").element(3).click(ClickOption(count=2), observe="none")',
                 'computer.app("Wizard").element(3).click(settle="reported", observe="none")',
                 'computer.app("Wizard").element(3).click(observe="reported")',
                 'computer.app("Wizard").element(True).click(observe="none")',
                 'computer.app("Wizard").element(n).click(observe="none")',
                 'computer.app("Wizard").click(at=(1, 2), observe="none")',
                 'computer.click(at=(1, 2), observe="none")',
                 f'{QUICK}\n{QUICK}', f'x = {QUICK}', f'print({QUICK})'):
        assert not quick_element_click(code), code
        assert await authorizer("Press Next", code, quick=True) == BRIDGE_ONLY_NOTE, code


async def test_the_plans_word_is_kept_when_the_step_is_judged_again_after_a_wait(monkeypatch):
    """An app opened a command line while a question or a pause was waited out, so the step is judged anew."""
    monkeypatch.setattr(authorizer_module, "LOOK_AGAIN_S", -1.0)
    authorizer, _, _ = authorizer_for()
    found = [None, object(), None, None]  # the first look, the one after the wait, and both looks of the second time
    looks = []

    async def runs_command(code, asked=False):
        looks.append(code)
        return Reading(code, [], {}, {}), found[len(looks) - 1]

    authorizer._commands = SimpleNamespace(allowed=lambda *_: None, sends=lambda reading: False, reading=CodeApps().read, knows_menus=False)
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

    desktop = ToolkitDesktop(Toolkit(), authorize, saw=seen.append, quick_clicks=driver_options.UNSEEN)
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


def test_it_is_on_by_default_on_windows_and_linux_needs_the_patch_and_0_turns_it_off(monkeypatch):
    name = driver_options.PLAN_QUICK_CLICKS
    assert driver_options.plan_quick_clicks({}, "win32") == ""  # conftest: the driver has neither patch
    assert driver_options.plan_quick_clicks({}, "linux") == ""
    monkeypatch.setattr(driver_options, "element_click_supported", lambda option: True)
    for system, option in (("win32", driver_options.UNSEEN), ("linux", driver_options.REPORTED)):
        for env in ({}, {name: ""}, {name: "1"}):
            assert driver_options.plan_quick_clicks(env, system) == option
        for value in ("0", " 0 "):
            assert not driver_options.plan_quick_clicks({name: value}, system)

    def asked(option):
        raise AssertionError("the driver is not looked at on macOS")

    monkeypatch.setattr(driver_options, "element_click_supported", asked)
    for env in ({}, {name: "1"}):
        assert not driver_options.plan_quick_clicks(env, "darwin")


class EarlyPicture(dict):
    """The data of a quick click's reply: its text may be read, its picture (``multimodal``, ``mcp_result``) not."""

    def _only_text(self, key):
        assert key == "content", f"the early picture was looked at: {key}"

    def __getitem__(self, key):
        self._only_text(key)
        return super().__getitem__(key)

    def get(self, key, default=None):
        self._only_text(key)
        return super().get(key, default)

    def __iter__(self):
        raise AssertionError("the early picture was passed on")

    items = values = keys = __iter__


class PicturedDriver:
    """The toolkit over a driver that answers every call with a picture. Only a click that asked for it is pictured
    early, and that reply (text and picture) shows the app half-way: ``Half-way`` is on no other picture or tree."""

    def __init__(self):
        self.app = QuickCalculator()
        self.connection = SimpleNamespace(call=self.read)
        self.sent: list[tuple[str, str]] = []  # what kind of call, and its code
        self.painted = False

    async def call(self, name, inputs):
        code = inputs["code"]
        early = "observe=" in code
        self.sent.append(("early click" if early else "click", code))
        reply = await self.app.act(inputs["title"], code, quick=early)
        self.painted = self.painted or ".click(at=(" in code
        if early:
            half_way = reply.text + "\n\t99 button Half-way: Pay\n"
            return SimpleNamespace(success=True, error=None, data=EarlyPicture(
                content=half_way, multimodal=["Half-way"], mcp_result={"content": ["Half-way"]}))
        return SimpleNamespace(success=reply.ok, error=None, data={"content": reply.text})

    async def read(self, name, inputs):
        code = inputs["code"]
        if 'view="image"' not in code:
            self.sent.append(("read", code))
            reply = await self.app.read(code)
            return SimpleNamespace(isError=not reply.ok, content=[SimpleNamespace(type="text", text=reply.text)])
        self.sent.append(("picture", code))
        image = Image.new("RGB", (200, 120), (255, 255, 255))
        if self.painted:
            image.paste((0, 0, 0), (32, 22, 48, 38))
        out = BytesIO()
        image.save(out, "PNG")
        return SimpleNamespace(isError=False, content=[
            SimpleNamespace(type="text", text='Image: window 200x120 px\nWindow 0: "Calculator", onScreen=true'),
            SimpleNamespace(type="image", data=base64.b64encode(out.getvalue()).decode())])


REGION = {"kind": "click", "title": "Tap the star", "at": [40, 30], "expect": {"kind": "region_change"}}


@pytest.mark.parametrize("last", [press(11, "9", "789"), REGION, press(11, "9")],
                         ids=["a check of the tree", "a check of the picture", "no check"])
async def test_checks_looks_and_the_models_report_never_use_an_early_picture(last):
    """An early picture may show the app half-way, so nothing is judged by it and the model never gets it: each check,
    each look at a pressed button and the plan's report come from a call of their own that asks for no early picture."""
    pytest.importorskip("openjiuwen")  # CI's bridge job runs without it; its bridge-jiuwen job has it
    from openskydive_bridge.jiuwen_tools import RunPlanTool

    driver = PicturedDriver()

    async def yes(title, code, **options):
        return None

    seen: list[str] = []
    desktop = ToolkitDesktop(driver, yes, saw=seen.append, quick_clicks=driver_options.UNSEEN)
    tool = RunPlanTool(lambda: desktop, PlanState(), frames=lambda: DeliveredFrames(driver.read, yes))
    # A region_change step is judged by pictures of its own and is no click of an element.
    result = await tool.invoke(plan(press(9, "7"), press(10, "8"), last))
    assert result.success, result.error
    kinds = [kind for kind, _ in driver.sent]
    assert kinds.count("early click") == (2 if last is REGION else 3)
    assert [code for kind, code in driver.sent if kind != "early click" and ("settle" in code or "observe" in code)] == []
    # Every click is followed by a read of its own before the next one, and the plan ends on one.
    after = [following for kind, following in zip(kinds, kinds[1:] + ["nothing"]) if kind == "early click"]
    assert set(after) == {"read"}
    assert kinds[-1] == "read"
    if last is REGION:
        assert kinds.count("picture") >= 2 and "picture" in kinds[kinds.index("click"):]
    # The model gets the report's text only, from the last read.
    assert set(result.data) == {"content"} and "The app now:" in result.data["content"]
    assert not any("Half-way" in text for text in (result.data["content"], *seen))


async def test_a_key_the_driver_refuses_after_a_quick_click_ends_the_plan_with_one_late_read(monkeypatch):
    """The new read after a refused call is for computer_use only: a plan reads the app itself, and as late as ever."""
    from openskydive_bridge import plan_runner

    monkeypatch.setattr(plan_runner, "sys", SimpleNamespace(platform="win32"))

    class Unread(QuickCalculator):
        reads: list[str] = []

        async def read(self, code):
            self.reads.append(code)
            return await super().read(code)

        async def act(self, title, code, **options):
            reply = await super().act(title, code, **options)
            if "press_key" not in code:
                return reply
            self.reads.clear()
            return Reply(False, "ComputerUseError: this App has no delivered input context\nEffect: none")

    desktop = Unread()
    outcome = await runner(desktop)(plan(press(9, "7"), press(10, "8", "78"), KEY, press(11, "9")))
    assert desktop.quick == [True, True, False] and desktop.display == "78", outcome.text
    assert [r.get("quick") for r in outcome.records] == [True, None, None]  # the click before the key is waited for
    assert not outcome.complete and "nothing was sent" in outcome.text, outcome.text
    assert len(desktop.reads) == 1 and "settle" not in desktop.reads[0] and "observe" not in desktop.reads[0]
