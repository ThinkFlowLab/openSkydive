"""What the bridge tells a driver with patch 0009 (scripts/computer-use-patches) about each computer_use call.

The driver keeps, for each element number, what the model last saw of it, and refuses an action on it by number when its
role or name has changed since. Only reads whose output reaches the model (calls marked "model") or that the gate judged
(the bridge's read of an element just before the question, and run_plan's confirmation of a step's element: "judged")
may set that. Every other read of the bridge's own goes unmarked: a forgotten mark gives a refusal, never a wrong yes.
"""

from types import SimpleNamespace

import pytest

from openskydive_bridge import driver_patches
from openskydive_bridge.plan_runner import PlanRun

from .test_call_target_check import CLICK_EIGHT, Desk, in_a_session
from .test_plan_runner import instant
from .test_plan_target_check import Changing, steps

pytest.importorskip("openjiuwen")

KINDS = ["jiuwen", "classic"]


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_element_baseline", lambda: True)


# ---- whether the driver has it, and its switch ---------------------------------------------------------------------

@pytest.mark.driver_patches
@pytest.mark.parametrize("revision, offered", [(None, False), (0, False), (1, True)])
def test_the_driver_offers_it_only_with_the_patch_s_file(tmp_path, monkeypatch, revision, offered):
    (tmp_path / "session").mkdir()
    if revision is not None:
        (tmp_path / "session" / "element_baseline.py").write_text(f'"""x"""\nREVISION = {revision}\n')
    monkeypatch.setattr(driver_patches, "_find", lambda name: SimpleNamespace(submodule_search_locations=[tmp_path]))
    assert driver_patches.offers_element_baseline() is offered


@pytest.mark.parametrize("offered", [True, False])
def test_the_driver_is_switched_on_only_where_it_has_the_patch(monkeypatch, offered):
    from openskydive_bridge.real_agent import RealAgent

    monkeypatch.setattr(driver_patches, "offers_element_baseline", lambda: offered)
    env = RealAgent({})._config().mcp_config().env
    assert (env.get("COMPUTER_USE_ELEMENT_BASELINE") == "1") is offered


# ---- the model's calls ---------------------------------------------------------------------------------------------

class Marks(Desk):
    """Desk, recording each call's code and mark, sent by the bridge itself or for the model."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.marks: list[tuple[str, str | None]] = []

    async def call(self, name, inputs):
        self.marks.append((inputs["code"], inputs.get("_baseline")))
        return await super().call(name, inputs)

    async def dispatch(self, name, inputs):
        self.marks.append((inputs["code"], inputs.get("_baseline")))
        return SimpleNamespace(success=True, data={"content": "ok"}, error=None)


def agent_of(kind, desk, monkeypatch):
    from .test_call_target_check import agent_with_rail

    agent, _ = agent_with_rail(kind, desk, monkeypatch)
    return agent


@pytest.mark.parametrize("kind", KINDS)
async def test_a_model_call_is_marked_and_a_mark_of_its_own_is_dropped(kind, monkeypatch, patched):
    desk = Marks()
    agent = agent_of(kind, desk, monkeypatch)
    await agent._toolkit.call("computer_use", {"title": "Read", "code": 'computer.app("A").read()'})
    await agent._toolkit.call("computer_use", {"title": "Read", "code": "x = 1", "_baseline": "judged"})
    assert desk.marks == [('computer.app("A").read()', "model"), ("x = 1", "model")]


@pytest.mark.parametrize("kind", KINDS)
async def test_without_the_patch_nothing_is_marked(kind, monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_element_baseline", lambda: False)
    desk = Marks()
    agent = agent_of(kind, desk, monkeypatch)
    await agent._toolkit.call("computer_use", {"title": "Read", "code": "x = 1", "_baseline": "judged"})
    assert desk.marks == [("x = 1", None)]


async def test_the_opening_s_own_read_held_from_the_model_is_not_marked(monkeypatch, patched):
    from .test_call_target_check import agent_with_rail

    desk = Marks()
    agent, _ = agent_with_rail("jiuwen", desk, monkeypatch)
    agent._opening.look_first("Notes")
    ((_, _, arguments),) = [call for call in agent._opening.take() if call[1] == "computer_use"]
    await agent._toolkit.call("computer_use", arguments)
    assert desk.marks == [(arguments["code"], None)]


# ---- the bridge's own reads ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
async def test_only_the_element_read_before_the_question_is_judged(kind, monkeypatch, patched):
    desk = Marks("button 8")
    await in_a_session(kind, desk, monkeypatch, [("Click 8", CLICK_EIGHT)], change="never")
    assert desk.marks == [('computer.app("计算器").element(10).read()', "judged")]


@pytest.mark.parametrize("kind", KINDS)
async def test_the_read_after_a_slow_yes_and_the_whole_tree_fallback_are_not_marked(kind, monkeypatch, patched):
    desk = Marks("button 8")
    await in_a_session(kind, desk, monkeypatch, [("Click 8 and pay", CLICK_EIGHT)], change="never", answer=True)
    assert [mark for _, mark in desk.marks] == ["judged", None], desk.marks
    failing = Marks("button 8", element_fails=True)
    await in_a_session(kind, failing, monkeypatch, [("Click 8", CLICK_EIGHT)], change="never")
    assert [mark for _, mark in failing.marks] == ["judged", None], failing.marks


@pytest.mark.parametrize("kind", KINDS)
async def test_without_the_patch_the_bridge_s_reads_are_not_marked(kind, monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_element_baseline", lambda: False)
    desk = Marks("button 8")
    await in_a_session(kind, desk, monkeypatch, [("Click 8", CLICK_EIGHT)], change="never")
    assert [mark for _, mark in desk.marks] == [None]


class Judging(Changing):
    """The run_plan desktop, with a look of the bridge's own and one the gate judges."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.marked: list[tuple[str, bool]] = []

    async def look(self, code: str):
        self.marked.append((code, False))
        return await self.read(code)

    async def judged_look(self, code: str):
        self.marked.append((code, True))
        return await self.read(code)


async def test_run_plan_s_confirmation_of_a_step_s_element_is_judged_and_its_recheck_is_not():
    desktop = Judging("never", None)
    await PlanRun(desktop, sleep=instant)(steps(eight_risky=True))
    element = [(code, judged) for code, judged in desktop.marked if ".element(" in code]
    assert element == [('computer.app("Calculator").element(9).read()', True),
                       ('computer.app("Calculator").element(10).read()', True),
                       ('computer.app("Calculator").element(10).read()', False)], desktop.marked
    assert all(not judged for code, judged in desktop.marked if ".element(" not in code)


async def test_run_plan_s_judged_look_is_marked_on_the_driver_and_its_other_looks_are_not(monkeypatch, patched):
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    sent = []

    async def call(name, inputs):
        sent.append(inputs.get("_baseline"))
        return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text="Element 9:\nTree: full\n")])

    agent = JiuwenAgent({})

    async def gate(title, code):
        return None

    agent._looked = gate
    agent._gated = gate
    desktop = agent._toolkit_desktop(SimpleNamespace(connection=SimpleNamespace(call=call), call=call))
    await desktop.judged_look('computer.app("A").element(9).read()')
    await desktop.look('computer.app("A").element(9).read()')
    await desktop.look('computer.app("A").read()')
    assert sent == ["judged", None, None]


# ---- reads whose text the model may not get: a live brain's own looks, the outcome's readback ----------------------

def live_brain_agent(monkeypatch, *replies):
    """The jiuwen agent with a live brain in an early task, the person still speaking (test_opening_live)."""
    import asyncio

    from .test_live_brain import gemini

    desk = Marks()
    agent = agent_of("jiuwen", desk, monkeypatch)
    b = gemini([*replies], start=True)
    b.front = lambda: "Mail"
    agent._brain = b

    def run(call):
        before = len(desk.marks)
        asyncio.run(agent._toolkit.call("computer_use", call["args"]))
        return [mark for code, mark in desk.marks[before:] if code == call["args"]["code"]]

    return b, desk, run


def test_a_live_brain_s_own_look_kept_back_while_the_person_speaks_is_not_marked(monkeypatch, patched):
    from openskydive_bridge.early_speech import SPEAKING
    from openskydive_bridge.live_brain import KEPT_BACK

    from .test_live_brain import act, png, result
    from .test_live_brain_early import hear, listened
    from .test_opening_live import LISTED, TREE, started, told

    b, desk, run = live_brain_agent(monkeypatch, [act(1, "listen")])
    history = started("IN THE MAIL")
    apps = hear(b, history).calls[0]
    assert run(apps) == [None]
    history += result(apps["id"], LISTED)
    look = hear(b, history).calls[0]
    assert run(look) == [None]  # the driver must not take this tree as what the model saw
    history += result(look["id"], TREE, png(10, 10))
    listen = hear(b, history).calls[0]
    assert listen["name"] == "listen"
    history += listened(listen["id"], SPEAKING.format(words="IN THE MAIL WINDOW OPEN THE"))
    assert hear(b, history).calls[0]["name"] == "listen"
    assert KEPT_BACK.format(app=2) in told() and "Newsletters" not in told()  # the model never got that tree


def test_a_live_brain_s_own_look_is_not_marked_and_the_model_s_own_look_is(monkeypatch, patched):
    from openskydive_bridge.early_speech import FINISHED

    from .test_live_brain import act, png, result
    from .test_live_brain_early import hear, listened
    from .test_opening_live import LISTED, TREE, started

    b, desk, run = live_brain_agent(monkeypatch, [act(1, "look", app=2)], [act(2, "finish", answer="Done")])
    history = started("IN THE MAIL")
    apps = hear(b, history).calls[0]
    history += result(apps["id"], LISTED)
    look = hear(b, history).calls[0]
    history += result(look["id"], TREE, png(10, 10))
    listen = hear(b, history).calls[0]
    history += listened(listen["id"], FINISHED.format(words="IN THE MAIL WINDOW OPEN NEWSLETTERS"))
    model_look = hear(b, history).calls[0]
    assert model_look["id"] not in b._own and "read(" in model_look["args"]["code"]
    assert run(model_look) == ["model"]


@pytest.mark.parametrize("kind", KINDS)
async def test_the_outcome_s_readback_is_not_marked(kind, monkeypatch, patched):
    desk = Marks()
    agent = agent_of(kind, desk, monkeypatch)
    seen = []

    async def may_look(code):
        return None

    outcome = SimpleNamespace(shared_app="Notes", needs_readback=lambda: True, saw=lambda text, final: seen.append(final))
    agent._authorize = SimpleNamespace(outcome=outcome, may_look=may_look)
    await agent._verify_outcome()
    assert seen == [True]
    assert [(code, mark) for code, mark in desk.marks if "Notes" in code] == [
        ("computer.app('Notes').read(view='tree', full=True)", None)]


# ---- the first look of the performance work (first_look.py, open_first.py) -----------------------------------------

async def test_the_first_look_given_to_the_model_is_marked(patched):
    from .test_open_first import Toolkit, act, agent_with, authorizing

    toolkit, sent = Toolkit(read="Tree: full\n0 text area"), []
    agent = agent_with(toolkit, sent)
    await agent.run(act("In Notes, add a line"), "c", lambda kind, data: None, authorizing([], words="In Notes, add a line"))
    assert agent.given is not None  # the model got the read as its own call's reply
    assert [call.get("_baseline") for call in toolkit.calls] == ["model"]


async def test_an_open_that_was_the_whole_request_is_not_marked(patched):
    """Its read never reaches the model (no model call; a follow-up gets only what was done): it may not become what
    the driver compares an element with."""
    from .test_open_first import Hints, Toolkit, act, agent_with, authorizing

    toolkit, sent, hints = Toolkit(), [], Hints()
    hints.remember("打开计算器", "计算器", True)
    agent = agent_with(toolkit, sent, hints=hints)
    await agent.run(act("打开计算器"), "c", lambda kind, data: None, authorizing([], words="打开计算器"))
    assert sent == [] and agent.given is None
    assert [call.get("_baseline") for call in toolkit.calls] == [None]


async def test_an_open_that_was_the_whole_request_gives_a_later_turn_no_numbers_and_no_handle(patched):
    """The model never got that read (only that the app was opened): a steer in the same task ("press 7") may not use
    its element numbers, nor the handle its code bound, as if the model had seen them."""
    from openskydive_bridge.app_bindings import UNKNOWN

    from .test_open_first import Hints, Toolkit, act, agent_with, authorizing

    toolkit, sent, hints = Toolkit(), [], Hints()
    hints.remember("打开计算器", "计算器", True)
    agent = agent_with(toolkit, sent, hints=hints)
    agent._task_going = True  # the task goes on: its worker, and the names in it, stay
    await agent.run(act("打开计算器"), "c", lambda kind, data: None, authorizing([], words="打开计算器"))
    assert sent == [] and agent.given is None
    assert agent.ledger.stale("app.element(0).click()")
    assert agent.ledger.stale('computer.app("计算器").element(0).click()')
    assert agent._bindings.names(agent.session).get("app") is UNKNOWN
