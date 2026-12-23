"""The Esc the bridge holds for a run_plan step that presses keys is given back when that step is not sent.

The bridge holds Esc for a step that presses keys (Authorizer: ``keys.hold()`` after the yes); it is given back
when the call's result arrives (run.py, CALL_ENDED), when ``before_dispatch`` refuses it, or when the run ends.
A run_plan step can still not be sent after the yes (ToolkitDesktop.act): its ``ready`` raises (the element
changed while it was asked about, no picture for region_change, a timeout, a stop) or a pause or a new instruction
came. No call, so no result: Esc must be given back then, not at the next call or the end of the run, since Esc
is the user's stop key. A step that is sent keeps Esc until its call has ended.
"""

import asyncio
from types import SimpleNamespace

import pytest

from openskydive_bridge.jiuwen_agent import JiuwenAgent, ToolkitDesktop
from openskydive_bridge.plan_runner import HELD, PlanRun, _Stop

from .driver_delivery import element_read, element_reply
from .driver_fixtures import calculator
from .test_session import Overlay, Scripted, event

KEY_STEP = {"kind": "key", "title": "Press Return on 8", "element": 10, "label": "8", "text": "enter",
            "expect": {"kind": "none"}}
CLICK_STEP = {"kind": "click", "title": "Press 8", "element": 10, "label": "8", "expect": {"kind": "none"}}


def toolkit(state):
    """The driver: element 10 shows "button 8", or "button Pay +¥30" once ``state["changed"]``; a step's call
    emits its tool events as the toolkit does, and notes whether Esc was held while it ran."""

    class Connection:
        async def call(self, name, inputs):
            code = inputs["code"]
            tree = calculator()
            if state["changed"]:
                tree = tree.replace("10 button 8 ", "10 button Pay +¥30 ")
            number = element_read(code)
            if number is not None:
                text = element_reply(tree, number)
            elif code.startswith("print(computer.list_windows("):
                text = "app=0 window=0 '计算器' (background app)"
            else:
                text = tree
            return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=text)])

    async def call(name, inputs):
        state["dispatched"].append(inputs["code"])
        state["on_event"]("tool_call", {"name": "computer_use", "arguments": inputs})
        await asyncio.sleep(0.05)
        state["keys_while_running"] = [e.fields.get("active") for e in state["overlay"].of("keys")]
        state["on_event"]("tool_result", {"name": "computer_use", "result": {}})
        return SimpleNamespace(success=True, data={"content": "ok"}, error=None)

    return SimpleNamespace(connection=Connection(), call=call)


async def run_plan_in_a_session(step, *, change_after_yes):
    """A run_plan of one step through a real Session and Authorizer, then the model's next turn (0.3 s)."""
    state = {"changed": False, "dispatched": [], "keys_while_running": None}
    seen = {}

    async def run(on_event, authorize):
        state["on_event"] = on_event
        agent = JiuwenAgent({})
        agent._authorize = authorize

        async def allowing(title, code, risky=False):
            note = await authorize(title, code, risky=risky)
            if note is None and change_after_yes and ".element(10).read(" not in code and ".element(10)." in code:
                # the yes to the step itself, not to one of the plan's reads
                state["changed"] = True
            return note

        desktop = ToolkitDesktop(toolkit(state), allowing, saw=authorize.saw, look=agent._looked,
                                 undispatched=agent._not_dispatched)
        outcome = await PlanRun(desktop)({"app": "Calculator", "steps": [step]})
        seen["text"] = outcome.text
        await asyncio.sleep(0.3)  # the model's next turn: thinking, before any call of its own
        seen["keys_next_turn"] = [e.fields.get("active") for e in overlay.of("keys")]
        return "done"

    # No question (confirmations off); the app never says Esc is free, so the yes takes keys_timeout (> 0.2 s)
    # and ready reads the element again.
    overlay = Overlay(Scripted(run), confirm=False, keys_timeout=0.3)
    state["overlay"] = overlay
    await overlay.start()
    await overlay.until("done")
    return state, seen, overlay


async def test_esc_held_for_a_key_step_stopped_by_ready_is_given_back_before_the_model_s_next_turn():
    state, seen, overlay = await run_plan_in_a_session(KEY_STEP, change_after_yes=True)
    assert state["dispatched"] == [], "the step must not run"
    assert "1. Press Return on 8 -> not run" in seen["text"] and "Pay +¥30" in seen["text"], seen["text"]
    assert seen["keys_next_turn"] == [True, False], seen["keys_next_turn"]
    assert overlay.of("keys")[-1] == event("keys", active=False)


async def test_esc_held_for_a_key_step_that_runs_is_given_back_only_after_its_call_ended():
    state, seen, overlay = await run_plan_in_a_session(KEY_STEP, change_after_yes=False)
    assert len(state["dispatched"]) == 1 and "press_key" in state["dispatched"][0]
    assert state["keys_while_running"] == [True], "Esc given back while the step still ran"
    assert seen["keys_next_turn"] == [True, False]


async def test_a_click_step_never_touches_esc_whether_or_not_it_is_sent():
    for change in (False, True):
        state, seen, overlay = await run_plan_in_a_session(CLICK_STEP, change_after_yes=change)
        # (A quick yes with no question is not looked at again: whether it ran after the change is not the point.)
        assert overlay.of("keys") == [], (change, overlay.of("keys"))


# ---- each way ToolkitDesktop.act can end after the yes without sending the step --------------------------------

class Ran:
    def __init__(self, log):
        self.log = log

    async def call(self, name, inputs):
        self.log.append("call")
        return SimpleNamespace(success=True, data={"content": "ok"}, error=None)


def desktop(log, *, note=None, pause_when=None, steer_when=None):
    """``pause_when`` / ``steer_when``: "asked" (while the bridge asked) or "ready" (while ready ran)."""
    holds, steered = [0], [False]

    async def authorize(title, code, risky=False):
        log.append("asked")
        holds[0] += pause_when == "asked"
        steered[0] = steer_when == "asked"
        return note

    def undispatched():
        log.append("given back")

    made = ToolkitDesktop(Ran(log), authorize, holds=lambda: holds[0], steered=lambda: steered[0],
                          undispatched=undispatched)
    return made, holds, steered


@pytest.mark.parametrize("raised", [_Stop("not run: element 10 now shows 'Pay'"), TimeoutError(),
                                    asyncio.CancelledError(), RuntimeError("no picture")])
async def test_ready_raising_after_the_yes_gives_the_step_back(raised):
    log = []
    made, _, _ = desktop(log)

    async def ready():
        log.append("ready")
        raise raised

    with pytest.raises(type(raised)):
        await made.act("Press", "app.element(10).press_key('enter')", ready=ready)
    assert log == ["asked", "ready", "given back"]


@pytest.mark.parametrize("when", ["asked", "ready"])
@pytest.mark.parametrize("what", ["pause", "steer"])
async def test_a_pause_or_new_instruction_after_the_yes_gives_the_step_back(when, what):
    log = []
    made, holds, steered = desktop(log, **({"pause_when": when} if what == "pause" else {"steer_when": when}))

    async def ready():
        log.append("ready")
        if when == "ready":
            if what == "pause":
                holds[0] += 1
            else:
                steered[0] = True

    assert await made.act("Press", "app.element(10).press_key('enter')", ready=ready) is HELD
    assert log[-1] == "given back" and "call" not in log
    assert log.count("given back") == 1


async def test_a_step_that_is_sent_or_refused_is_not_given_back_here():
    log = []
    made, _, _ = desktop(log)

    async def ready():
        log.append("ready")

    await made.act("Press", "app.element(10).press_key('enter')", ready=ready)
    assert log == ["asked", "ready", "call"]  # its call's result gives Esc back (run.py), not act
    log.clear()
    refused, _, _ = desktop(log, note="Not run: Skip")
    assert await refused.act("Press", "app.element(10).press_key('enter')", ready=ready) == "Not run: Skip"
    assert log == ["asked"]  # a refusal is the Authorizer's own: it gave Esc back itself if it held it


async def test_the_agent_gives_a_step_back_through_the_authorizer_s_before_dispatch():
    calls = []
    agent = JiuwenAgent({})
    agent._authorize = SimpleNamespace(before_dispatch=lambda **kwargs: calls.append(kwargs))
    agent._not_dispatched()
    assert calls == [{"cancelled": True}]
    agent._authorize = lambda title, code: None  # a stand-in with no accounting: nothing to give back
    agent._not_dispatched()
