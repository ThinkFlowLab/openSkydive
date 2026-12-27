"""A computer_use call that acts on an element by number is checked against what that element shows now.

On a private Linux desktop (12-22) the model read a page, clicked "Alpha", and 1.2 s later clicked "Beta" by its
number. Beta had become "Pay +¥30" meanwhile; the gate judged the label of the trees it had seen ("Beta"), so the
click ran unasked, 3 times out of 3. Here the authorize rail of both agents is given such calls, through a real
Session and Authorizer, with a stand-in driver whose app changes after the model's read.
"""

import asyncio
import re
from types import SimpleNamespace

import pytest

from openskydive_bridge import element_labels
from openskydive_bridge.authorizer import NOT_RUN
from openskydive_bridge.element_labels import ElementLabels
from openskydive_bridge.id_ledger import PLANNED_BEFORE, STALE_IDS
from openskydive_bridge.jiuwen_agent import JiuwenAgent
from openskydive_bridge.real_agent import RealAgent
from openskydive_bridge.scope import EveryApp, OneApp

from .driver_delivery import element_read, element_reply
from .driver_fixtures import calculator
from .test_element_labels import TOO_MUCH
from .test_session import Overlay, Scripted

pytest.importorskip("openjiuwen")

APP = 'computer.app("计算器")'
EIGHT = 10  # "button 8" in the Calculator fixture
CLICK_EIGHT = f"{APP}.element({EIGHT}).click()"
DEFUNCT = "ComputerUseError: begin [desktop]: Native accessible is defunct."


class Desk:
    """The driver's connection: the Calculator, whose element 10 is ``to`` once ``changed`` (None: gone)."""

    def __init__(self, to: str | None = "button 8", *, element_fails=False, whole_fails=False):
        self.to, self.element_fails, self.whole_fails = to, element_fails, whole_fails
        self.changed = False
        self.reads: list[str] = []

    def tree(self) -> str:
        tree = calculator()
        if not self.changed:
            return tree
        if self.to is None:
            return tree.replace(f"| {EIGHT} button 8 ", "")
        return tree.replace(f"{EIGHT} button 8 ", f"{EIGHT} {self.to} ")

    async def call(self, name, inputs):
        code = inputs["code"]
        self.reads.append(code)
        number = element_read(code)
        if number is not None:
            text = None if self.element_fails else element_reply(self.tree(), number)
            if text is None:
                return SimpleNamespace(isError=True, content=[SimpleNamespace(type="text", text=DEFUNCT)])
        elif self.whole_fails:
            return SimpleNamespace(isError=True, content=[SimpleNamespace(type="text", text="ComputerUseError: x")])
        else:
            text = self.tree()
        return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=text)])

    async def dispatch(self, name, inputs):  # never reached here: the rail decides before dispatch
        raise AssertionError("dispatched")


def agent_with_rail(kind: str, desk: Desk, monkeypatch):
    """The agent and its own authorize rail, as it builds them, with ``desk`` as the toolkit's connection."""
    toolkit = SimpleNamespace(connection=desk, call=desk.dispatch)
    if kind == "jiuwen":
        agent = JiuwenAgent({})
        rails = agent._rails(toolkit)
        agent._refresh_apps(toolkit)
    else:
        import computer_use_agent

        from openskydive_bridge import real_agent

        made = {}

        def create_agent(model, **options):
            made.update(options)
            return SimpleNamespace(toolkit=toolkit)

        monkeypatch.setattr(computer_use_agent, "create_agent", create_agent)
        monkeypatch.setattr(real_agent.driver_patches, "require", lambda: None)
        monkeypatch.setattr(real_agent, "from_env", lambda env: None)
        monkeypatch.setattr(RealAgent, "_model", lambda self, settings: None)
        agent = RealAgent({})
        agent._build()
        rails = made["rails"]
    rail = next(r for r in rails if type(r).__name__ == "AuthorizeRail")
    return agent, rail


async def through_rail(rail, title: str, code: str):
    """What the rail does with one computer_use call: None when it lets the call go on, else the note."""
    from openjiuwen.core.single_agent.rail.base import ToolCallInputs

    inputs = ToolCallInputs(tool_call=SimpleNamespace(id="c"), tool_name="computer_use",
                            tool_args={"title": title, "code": code})
    ctx = SimpleNamespace(inputs=inputs, extra={})
    await rail.before_tool_call(ctx)
    return inputs.tool_msg.content if ctx.extra.get("_skip_tool") else None


async def in_a_session(kind, desk, monkeypatch, calls, *, answer=None, change="after_read", mode="act",
                       scope=None, confirm=True):
    """A run whose model read the Calculator, then sends ``calls`` (title, code), each through the agent's rail.

    ``change``: "after_read" (the app changes after the model's read), "while_asked" (while a question is open,
    which is answered ``answer`` 0.3 s later), or "never". Returns the notes and the questions asked."""
    notes, asked, keys = [], [], []
    agent, rail = agent_with_rail(kind, desk, monkeypatch)

    async def run(on_event, authorize):
        agent._authorize = authorize
        agent._on_event = on_event
        result = calculator()
        on_event("tool_call", {"name": "computer_use", "arguments": {"title": "Read", "code": f"{APP}.read()"}})
        on_event("tool_result", {"name": "computer_use", "result": {"content": [{"type": "text", "text": result}]}})
        agent.ledger.given(f"{APP}.read()", result)  # as the agent's own call path notes a read given to the model
        desk.reads.clear()
        if change == "after_read":
            desk.changed = True
        for title, code in calls:
            notes.append(await through_rail(rail, title, code))
            keys.append([e.fields.get("active") for e in overlay.of("keys")])  # as the rail returns, not at the end
        return "done"

    overlay = Overlay(Scripted(run), confirm=confirm, scope=scope or EveryApp())

    async def answering():
        seen = 0
        while True:
            await asyncio.sleep(0.005)
            questions = overlay.of("confirm")
            if len(questions) > seen:
                seen = len(questions)
                asked.append(questions[-1].fields.get("question"))
                if change == "while_asked":
                    desk.changed = True
                await asyncio.sleep(0.3)
                await overlay.send("answer", task="t1", id=questions[-1].fields["id"], allow=bool(answer))

    answers = asyncio.ensure_future(answering())
    try:
        await overlay.start(mode=mode)
        await overlay.until("done")
    finally:
        answers.cancel()
    overlay.keys_after = keys
    return notes, asked, overlay


KINDS = ["jiuwen", "classic"]


@pytest.mark.parametrize("kind", KINDS)
async def test_an_element_renamed_to_something_risky_after_the_read_is_not_clicked_unasked(kind, monkeypatch):
    desk = Desk("button Pay +¥30")
    notes, asked, _ = await in_a_session(kind, desk, monkeypatch, [("Click 8", CLICK_EIGHT)])
    assert notes[0] is not None and "Pay +¥30" in notes[0], notes
    assert asked == []


@pytest.mark.parametrize("kind", KINDS)
async def test_an_element_gone_since_the_read_is_not_acted_on(kind, monkeypatch):
    desk = Desk(None)
    notes, asked, _ = await in_a_session(kind, desk, monkeypatch, [("Click 8", CLICK_EIGHT)])
    assert notes[0] is not None and "no longer" in notes[0], notes


@pytest.mark.parametrize("kind", KINDS)
async def test_a_number_that_now_names_another_element_is_not_acted_on(kind, monkeypatch):
    desk = Desk("link Terms")
    notes, asked, _ = await in_a_session(kind, desk, monkeypatch, [("Click 8", CLICK_EIGHT)])
    assert notes[0] is not None and "link Terms" in notes[0], notes


@pytest.mark.parametrize("kind", KINDS)
async def test_the_same_element_now_showing_a_price_is_asked_about(kind, monkeypatch):
    # Same role and name; the price is in its first bracket group, which identity leaves out. The gate judges
    # the label it shows now, and asks.
    desk = Desk("button 8 (+¥30)")
    notes, asked, _ = await in_a_session(kind, desk, monkeypatch, [("Click 8", CLICK_EIGHT)], answer=False)
    assert len(asked) == 1 and notes[0] is not None and notes[0].startswith("Not run"), (asked, notes)


RECORDS = "\tVisual records: text | text\n\t\t9 Rush |   10 Paid\n\t\t11 Slow | 12 Not paid"


class Records(Desk):
    """Rows whose heading gives the cells' role: only the read of element 10 alone writes it with the element."""

    async def call(self, name, inputs):
        reply = await super().call(name, inputs)
        if element_read(inputs["code"]) is not None:
            reply.content[0].text = "Element 10:\nTree: full\n10 text Paid\n"
        return reply


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("title", "questions"), [("Open it", 0), ("Delete the payment", 1)])
async def test_a_cell_written_without_its_role_is_the_element_its_own_read_shows(kind, title, questions, monkeypatch):
    shown = calculator().replace("\t\t\t9 button 7 | 10 button 8 | 11 button 9     | 12 button 乘", RECORDS)
    assert "10 Paid" in shown
    monkeypatch.setitem(globals(), "calculator", lambda: shown)
    notes, asked, _ = await in_a_session(kind, Records(), monkeypatch, [(title, CLICK_EIGHT)], answer=True, change="never")
    assert len(asked) == questions and notes == [None], (asked, notes)


class WithOptions(Desk):
    """The driver, which reads one element the same way whatever options ``element`` is given."""

    async def call(self, name, inputs):
        code = re.sub(r"\.element\((?:target=)?(\d+)[^)]*\)", r".element(\1)", inputs["code"])
        return await super().call(name, {**inputs, "code": code})


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("named", ["10, window=0", "10, timeout_ms=5000", "target=10"])
async def test_a_price_is_asked_about_when_the_call_names_its_element_with_an_option(kind, named, monkeypatch):
    desk = WithOptions("button 8 (+¥30)")
    notes, asked, _ = await in_a_session(kind, desk, monkeypatch, [("Click it", f"{APP}.element({named}).click()")],
                                         answer=False)
    assert len(asked) == 1 and notes[0] is not None and notes[0].startswith("Not run"), (asked, notes)


@pytest.mark.parametrize("kind", KINDS)
async def test_an_unchanged_element_is_read_alone_once_and_the_call_goes_on(kind, monkeypatch):
    desk = Desk()
    notes, asked, _ = await in_a_session(kind, desk, monkeypatch, [("Click 8", CLICK_EIGHT)], change="never")
    assert notes == [None] and asked == []
    assert desk.reads == [element_read_code(EIGHT)]  # one element read, no whole read, no read after a quick yes


@pytest.mark.parametrize("kind", KINDS)
async def test_an_app_handle_bound_in_the_code_is_checked_too(kind, monkeypatch):
    desk = Desk("link Terms")
    code = f"app = {APP}\napp.element({EIGHT}).click()"
    notes, asked, _ = await in_a_session(kind, desk, monkeypatch, [("Click 8", code)])
    assert notes[0] is not None and "link Terms" in notes[0], notes


@pytest.mark.parametrize("kind", KINDS)
async def test_a_label_that_changes_while_the_user_is_asked_stops_the_call_after_the_yes(kind, monkeypatch):
    desk = Desk("button Delete everything")
    # A title the gate asks about; the element changes while the question is open; the user says yes.
    notes, asked, overlay = await in_a_session(kind, desk, monkeypatch, [("Delete the 8", CLICK_EIGHT)],
                                               answer=True, change="while_asked")
    assert len(asked) == 1
    assert notes[0] is not None and "Delete everything" in notes[0], notes
    assert desk.reads.count(element_read_code(EIGHT)) == 2  # before the question, and after the yes


@pytest.mark.parametrize("kind", KINDS)
async def test_esc_held_after_a_yes_is_given_back_when_the_call_is_not_sent(kind, monkeypatch):
    desk = Desk("button Delete everything")
    code = f"{APP}.element({EIGHT}).press_key('Return')"
    notes, asked, overlay = await in_a_session(kind, desk, monkeypatch, [("Delete the 8", code)],
                                               answer=True, change="while_asked")
    assert notes[0] is not None and "Delete everything" in notes[0], notes
    assert overlay.keys_after == [[True, False]], overlay.keys_after  # held after the yes, given back at once


@pytest.mark.parametrize("kind", KINDS)
async def test_an_element_that_cannot_be_read_is_not_taken_as_unchanged(kind, monkeypatch):
    desk = Desk("button Pay +¥30", element_fails=True, whole_fails=True)
    notes, asked, _ = await in_a_session(kind, desk, monkeypatch, [("Click 8", CLICK_EIGHT)])
    assert notes[0] is not None and "could not be read" in notes[0], notes
    assert asked == []


@pytest.mark.parametrize("kind", KINDS)
async def test_an_element_read_that_fails_falls_back_to_the_whole_tree(kind, monkeypatch):
    desk = Desk(element_fails=True)
    notes, asked, _ = await in_a_session(kind, desk, monkeypatch, [("Click 8", CLICK_EIGHT)], change="never")
    assert notes == [None]
    assert desk.reads == [element_read_code(EIGHT), f'{APP}.read(view="tree", full=True)']


@pytest.mark.parametrize("kind", KINDS)
async def test_an_element_in_a_tree_too_much_to_read_is_not_said_to_be_gone(kind, monkeypatch):
    monkeypatch.setattr(element_labels, "MAX_WORK", 100)  # so that it is too much at once, not after seconds
    desk = Desk(element_fails=True)
    desk.tree = lambda: TOO_MUCH if desk.changed else calculator()
    notes, _, _ = await in_a_session(kind, desk, monkeypatch, [("Click 8", CLICK_EIGHT)])
    assert "more than can be read" in notes[0] and "no longer in the app" not in notes[0]


# ---- what is left as it was --------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
async def test_a_dry_run_reads_nothing_more(kind, monkeypatch):
    desk = Desk("button Pay +¥30")
    notes, asked, _ = await in_a_session(kind, desk, monkeypatch, [("Click 8", CLICK_EIGHT)], mode="dry")
    assert desk.reads == [] and notes[0] is not None and "dry run" in notes[0]


@pytest.mark.parametrize("kind", KINDS)
async def test_an_element_by_name_or_a_read_is_not_read_again(kind, monkeypatch):
    desk = Desk()
    calls = [("Click", f'{APP}.element("button 8").click()'), ("Read", f"{APP}.element({EIGHT}).read()")]
    notes, asked, _ = await in_a_session(kind, desk, monkeypatch, calls, change="never")
    assert notes == [None, None] and desk.reads == []


def element_read_code(number: int) -> str:
    return f"{APP}.element({number}).read()"


@pytest.mark.parametrize("kind", KINDS)
async def test_private_mode_reads_nothing_of_another_app(kind, monkeypatch):
    from openskydive_bridge.scope import OneApp

    desk = Desk("button Pay +¥30")
    notes, asked, _ = await in_a_session(kind, desk, monkeypatch, [("Click 8", CLICK_EIGHT)], scope=OneApp("Notes"))
    assert desk.reads == [] and notes[0] is not None and notes[0].startswith("Not run"), notes


@pytest.mark.parametrize("kind", KINDS)
async def test_the_task_s_result_checks_keep_what_they_know_after_the_element_read(kind, monkeypatch):
    # A Calculator task: the bridge knows its keys from the model's read (task_outcome). The element read before
    # the call is one element with no app header: it must not empty them.
    # A session makes these checks on macOS only (Session._outcome), so it is told it runs there, on every platform.
    monkeypatch.setattr("openskydive_bridge.session.sys", SimpleNamespace(platform="darwin"))
    desk = Desk()
    seen = {}
    agent, rail = agent_with_rail(kind, desk, monkeypatch)

    async def run(on_event, authorize):
        agent._authorize = authorize
        tree = 'Window 0, App: "计算器".\nTree: full\n4 text 85\n21 button 3 | 22 button 4 | 26 button 等于\n'
        desk.tree = lambda: tree
        authorize.saw(tree)
        agent.ledger.given(f"{APP}.read()", tree)
        seen["before"] = dict(authorize.outcome.digits)
        seen["note"] = await through_rail(rail, "Press 4", f"{APP}.element(22).click()")  # 4 is not in "× 3"
        seen["after"] = dict(authorize.outcome.digits)
        return "done"

    overlay = Overlay(Scripted(run))
    await overlay.send("start", task="t1", text="用计算器把当前显示的数字乘以 3", mode="act")
    await asyncio.wait_for(overlay.session._worker, 2)  # it ends "failed": the sum was never entered
    assert seen["before"] == seen["after"] == {"21": "3", "22": "4"}
    assert seen["note"] is not None and "inconsistent" in seen["note"]
    assert desk.reads == [element_read_code(22)]


def test_which_elements_a_call_acts_on():
    from openskydive_bridge.element_check import Target, targets

    app = 'computer.app("Notes")'
    assert targets(f"{app}.element(5).click()") == [Target("Notes", 5)]
    assert targets(f"a = {app}\na.element(5).type_text('x')\na.element(6).click()\na.element(5).click()") == [
        Target("Notes", 5), Target("Notes", 6)]
    assert targets("computer.app(3).element(7).scroll('down')") == [Target(3, 7)]
    assert targets(f"e = {app}.element(5)\nprint(e.read())\ne.click()") == [Target("Notes", 5)]
    # Not covered: a read only, an element by name, a handle from elsewhere or bound twice, a computed number.
    assert targets(f"print({app}.element(5).read())") == []
    assert targets(f'{app}.element("Send").click()') == []
    assert targets("app.element(5).click()") == []
    assert targets(f"a = {app}\na = computer.app('Mail')\na.element(5).click()") == [Target("Mail", 5)]  # in order
    assert targets(f"for n in (5, 6):\n    {app}.element(n).click()") == []
    assert targets("computer.app(name).element(5).click()") == []
    assert targets("not python (") == []


@pytest.mark.parametrize("kind", KINDS)
async def test_numbers_of_an_app_the_model_has_not_read_are_refused_with_no_read_of_their_own(kind, monkeypatch):
    # No read of this app was given to the model in this driver session.
    desk = Desk()
    agent, rail = agent_with_rail(kind, desk, monkeypatch)
    seen = {}

    async def run(on_event, authorize):
        agent._authorize = authorize
        authorize.saw(calculator())
        seen["note"] = await through_rail(rail, "Click 8", CLICK_EIGHT)
        return "done"

    overlay = Overlay(Scripted(run))
    await overlay.start()
    await overlay.until("done")
    assert seen["note"] == STALE_IDS and desk.reads == []


@pytest.mark.parametrize("kind", KINDS)
async def test_a_button_number_from_before_a_reset_is_refused_without_asking_the_person(kind, monkeypatch):
    # User feedback of 12-24 (#558): the question was shown, answered, and the click then refused all the same.
    desk = Desk("Pay ¥30")
    desk.changed = True
    agent, rail = agent_with_rail(kind, desk, monkeypatch)
    seen = {}

    async def run(on_event, authorize):
        agent._authorize = authorize
        authorize.saw(desk.tree())
        agent.ledger.given(f"{APP}.read(full=True)", desk.tree())
        agent.ledger.renew()
        agent.ledger.plan()
        seen["note"] = await through_rail(rail, "Click Pay", CLICK_EIGHT)
        return "done"

    overlay = Overlay(Scripted(run))
    await overlay.start()
    async with asyncio.timeout(3):
        while not {"confirm", "done"} & {event.type for event in overlay.events}:
            await asyncio.sleep(0.01)
    assert "confirm" not in [event.type for event in overlay.events]
    assert seen["note"].startswith(STALE_IDS)


@pytest.mark.parametrize("kind", KINDS)
async def test_the_next_call_of_a_reply_already_refused_is_not_asked_about_either(kind, monkeypatch):
    desk = Desk("Pay ¥30")
    desk.changed = True
    agent, rail = agent_with_rail(kind, desk, monkeypatch)
    notes = []

    async def run(on_event, authorize):
        agent._authorize = authorize
        agent.ledger.given(f"{APP}.read(full=True)", desk.tree())
        agent.ledger.renew()
        agent.ledger.plan()
        monkeypatch.setattr(agent._refresher, "running", listed)
        notes.append(await through_rail(rail, "Click Pay", CLICK_EIGHT))
        notes.append(await through_rail(rail, "Delete the file", f'{APP}.press_key("delete")'))
        return "done"

    async def listed(app):
        return True

    overlay = Overlay(Scripted(run))
    await overlay.start()
    async with asyncio.timeout(3):
        while not {"confirm", "done"} & {event.type for event in overlay.events}:
            await asyncio.sleep(0.01)
    assert overlay.of("confirm") == []
    assert notes[0].startswith(STALE_IDS) and "Tree: full" in notes[0] and notes[1] == PLANNED_BEFORE


@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_where_nothing_is_clicked_an_outdated_number_gets_the_modes_own_note(mode, monkeypatch):
    desk = Desk()
    agent, rail = agent_with_rail("jiuwen", desk, monkeypatch)
    seen = {}

    async def run(on_event, authorize):
        agent._authorize = authorize
        seen["note"] = await through_rail(rail, "Click 8", CLICK_EIGHT)
        return "done"

    overlay = Overlay(Scripted(run))
    await overlay.start(mode=mode)
    await overlay.until("done")
    assert seen["note"] == NOT_RUN[mode] and desk.reads == []


async def test_in_private_mode_an_app_that_is_not_shared_keeps_its_own_note(monkeypatch):
    desk = Desk()
    agent, rail = agent_with_rail("jiuwen", desk, monkeypatch)
    seen = {}

    async def run(on_event, authorize):
        agent._authorize = authorize
        seen["note"] = await through_rail(rail, "Click 8", CLICK_EIGHT)
        return "done"

    overlay = Overlay(Scripted(run), scope=OneApp("Notes"))
    await overlay.start()
    await overlay.until("done")
    assert not seen["note"].startswith(STALE_IDS) and desk.reads == []


@pytest.mark.parametrize("kind", KINDS)
async def test_an_outdated_call_that_comes_during_a_pause_waits_for_resume_and_then_shows_the_window(kind, monkeypatch):
    desk = Desk()
    agent, rail = agent_with_rail(kind, desk, monkeypatch)
    seen = {}

    async def listed(app):
        return True

    async def run(on_event, authorize):
        agent._authorize = authorize
        agent.ledger.given(f"{APP}.read(full=True)", desk.tree())
        agent.ledger.renew()
        agent.ledger.plan()
        monkeypatch.setattr(agent._refresher, "running", listed)
        await overlay.send("pause", task="t1")
        seen["note"] = await through_rail(rail, "Click 8", CLICK_EIGHT)
        return "done"

    overlay = Overlay(Scripted(run))
    await overlay.start()
    await overlay.until("paused")
    await asyncio.sleep(0.1)
    assert seen == {} and desk.reads == []
    await overlay.send("resume", task="t1")
    await overlay.until("done")
    assert seen["note"].startswith(STALE_IDS) and "Tree: full" in seen["note"]


# ---- the text inside a button (Windows) --------------------------------------------------------------------------

EQUALS = ("Window 0, App: \"Calculator\".\nTree: full\n0 window Calculator\n\t58 button Equals, Visual label: 59\n"
          "\t\t59 text (read-only) \ue94e\n\t85 text (read-only) Standard\n")


class Keypad(Desk):
    """Windows' Calculator, whose keys each have their text as an element of its own; ``button``: what 58 is now."""

    def __init__(self, button="button Equals, Visual label: 59"):
        super().__init__()
        self.button = button

    def tree(self):
        return EQUALS.replace("button Equals, Visual label: 59", self.button)

    async def call(self, name, inputs):
        number = element_read(inputs["code"])
        self.reads.append(inputs["code"])
        line = next((x.strip() for x in self.tree().splitlines() if x.strip().startswith(f"{number} ")), None)
        text = self.tree() if number is None else f"Element {number}:\nTree: full\n{line}\n"
        return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=text)])


async def click_on(number, desk, kind, monkeypatch, platform="win32"):
    monkeypatch.setitem(globals(), "calculator", lambda: EQUALS)
    monkeypatch.setattr("openskydive_bridge.real_agent.sys", SimpleNamespace(platform=platform))
    notes, asked, _ = await in_a_session(kind, desk, monkeypatch, [("Press =", f"{APP}.element({number}).click()")],
                                         change="never")
    assert asked == []
    return notes[0]


@pytest.mark.parametrize("kind", KINDS)
async def test_a_click_on_the_text_inside_a_button_is_told_the_button(kind, monkeypatch):
    note = await click_on(59, Keypad(), kind, monkeypatch)
    assert note is not None and note.startswith("Not run") and "element 58" in note and "Equals" in note, note


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("number", [58, 85])
async def test_the_button_itself_and_a_text_of_no_button_are_clicked(kind, number, monkeypatch):
    assert await click_on(number, Keypad(), kind, monkeypatch) is None


@pytest.mark.parametrize("line, button", [("button Plus", 58), ("button Delete", 58), ("button Send", 58),
                                          ("group Shipping", None)])
def test_the_button_around_a_text_is_found_a_risky_one_too_but_no_group(line, button):
    labels = ElementLabels()
    labels.saw(EQUALS.replace("button Equals", line))
    assert labels.around(59) == button


@pytest.mark.parametrize("kind", KINDS)
async def test_a_text_whose_button_was_another_app_s_is_clicked(kind, monkeypatch):
    # Numbers are each app's own: here 58 is no button of this app, whatever an earlier tree showed under 58.
    assert await click_on(59, Keypad("text (read-only) Total"), kind, monkeypatch) is None


@pytest.mark.parametrize("kind", KINDS)
async def test_only_windows_refuses_a_click_on_the_text_inside_a_button(kind, monkeypatch):
    assert await click_on(59, Keypad(), kind, monkeypatch, platform="darwin") is None
