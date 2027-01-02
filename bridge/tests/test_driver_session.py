"""Element numbers belong to one driver session: after a reset of the worker (a pause, a stop, a call cut at its limit)
the agent refuses a call planned before it (id_ledger.py), so an old number never clicks another element."""
import asyncio
import sys
import types
from types import SimpleNamespace

import pytest

from openskydive_bridge import code_loop, live_brain
from openskydive_bridge.id_ledger import RENUMBERED_SAID, STALE_IDS
from openskydive_bridge.jiuwen_agent import JiuwenAgent, ToolkitDesktop
from openskydive_bridge.real_agent import RESET_TOOL, RealAgent


@pytest.fixture(autouse=True)
def tool_output(monkeypatch):
    """openJiuwen's ToolOutput where it is installed; a stand-in of the same shape where it is not (CI)."""
    try:
        import openjiuwen.core.foundation.tool.schema  # noqa: F401
    except ModuleNotFoundError:
        names = ["openjiuwen", "openjiuwen.core", "openjiuwen.core.foundation", "openjiuwen.core.foundation.tool",
                 "openjiuwen.core.foundation.tool.schema"]
        for name in names:
            monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
        sys.modules[names[-1]].ToolOutput = lambda **fields: SimpleNamespace(**fields)


class Driver:
    def __init__(self):
        self.ran: list[str] = []
        self.resets = 0

    async def call(self, name, inputs):
        if "slow" in inputs["code"]:
            await asyncio.sleep(5)
        self.ran.append(inputs["code"])
        return SimpleNamespace(data={"content": "Action [dispatched]"}, error=None, success=True)

    async def connection_call(self, name, inputs):
        assert name == RESET_TOOL
        self.resets += 1
        return SimpleNamespace(isError=False)


def agent_with(driver):
    agent = RealAgent({})
    toolkit = SimpleNamespace(call=driver.call, connection=SimpleNamespace(call=driver.connection_call))
    agent._refresh_apps(toolkit)
    return agent, toolkit


def code(element):
    return f"app = computer.app(1)\napp.element({element}).click()"


def said(out):
    return out.error or out.data["content"]


def read_given(agent):
    """A whole read of app 1 given to the model in the driver session now, before its next reply (id_ledger)."""
    agent.ledger.given('app = computer.app(1)\napp.read(view="both", full=True)', "Window 0\nTree: full\n36 button 5")
    agent.ledger.plan()


@pytest.mark.parametrize("cause", ["pause", "stop", "cut"])
async def test_a_call_planned_before_a_reset_is_refused_and_one_after_it_runs(cause, monkeypatch):
    driver = Driver()
    agent, toolkit = agent_with(driver)
    read_given(agent)
    await toolkit.call("computer_use", {"title": "1", "code": code(36)})
    assert driver.ran == [code(36)] and agent.session == 0
    if cause == "pause":  # what reset_when_held does at a pause between calls
        await agent._worker.clear()
    elif cause == "stop":
        agent._worker.clear_soon()
        await agent._worker._soon
    else:  # a call that keeps running past the limit is cut and the worker reset
        monkeypatch.setattr(code_loop, "INPUT_CALL_LIMIT", 0.05)
        monkeypatch.setattr(code_loop, "READ_CALL_LIMIT", 0.05)
        out = await toolkit.call("computer_use", {"title": "wait", "code": "slow()"})
        assert said(out).startswith("Stopped after")
    assert driver.resets == 1 and agent.session == 1
    out = await toolkit.call("computer_use", {"title": "2", "code": code(44)})
    assert said(out) == STALE_IDS and driver.ran == [code(36)]  # not clicked
    read_given(agent)
    await toolkit.call("computer_use", {"title": "2", "code": code(38)})
    assert driver.ran[-1] == code(38)


@pytest.mark.parametrize("platform, live, cut", [
    ("linux", True, False), ("darwin", True, True), ("win32", True, True), ("linux", False, True)])
async def test_only_a_live_brains_input_has_the_longer_limit(platform, live, cut, monkeypatch):
    class Slow(Driver):
        async def call(self, name, inputs):
            await asyncio.sleep(0.2)
            return await super().call(name, inputs)

    driver = Slow()
    agent, _ = agent_with(driver)
    agent._brain = object() if live else None
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(code_loop, "INPUT_CALL_LIMIT", 0.05)
    out = await agent._limited_call(driver.call, "computer_use", {"title": "1", "code": "computer.app(1).press_key('a')"})
    assert out.success is not cut and driver.resets == cut


@pytest.mark.parametrize("behind", ["It stayed behind.", None])
async def test_the_result_says_that_the_app_stayed_behind_and_only_the_models_own(behind):
    driver = Driver()
    agent, toolkit = agent_with(driver)
    said_once = [behind]

    async def authorize(title, code):
        return None

    authorize.not_in_front = lambda code: said_once.pop() if said_once else None
    agent._authorize = authorize
    step = {"title": "1", "code": "computer.app(1).activate()"}
    await agent._limited_call(driver.call, "computer_use", step, plan_step=True)
    assert said_once == [behind]  # a plan's step: its report says so
    out = await toolkit.call("computer_use", step)
    # After the result: whether a step failed is read from how its result begins.
    assert said(out) == "Action [dispatched]" + ("\n\nIt stayed behind." if behind else "")


@pytest.mark.parametrize(("receipt", "warned"), [
    ("Whether the password field took every character cannot be told. Look at the field before you submit it.", True),
    ("The password field took every character.", False),
])
async def test_a_password_that_may_not_have_reached_a_window_behind_is_left_to_the_user(receipt, warned):
    class Typing(Driver):
        async def call(self, name, inputs):
            out = await super().call(name, inputs)
            out.data["content"] = f"Action [dispatched]: #1 Window 1 / Element 5 / insert. Dispatched the addressed keyboard messages. {receipt}"
            return out

    agent, toolkit = agent_with(Typing())

    async def authorize(title, code):
        return None

    authorize.not_in_front = lambda code: "It stayed behind."
    agent._authorize = authorize
    out = said(await toolkit.call("computer_use", {"title": "1", "code": "computer.app(1).activate()"}))
    assert "It stayed behind." in out and ("Do not submit it" in out) is warned


@pytest.mark.parametrize("plan_step", [True, False])
async def test_the_authorizer_gets_the_result_of_each_step_and_of_a_plans_too(plan_step):
    driver = Driver()
    agent, _ = agent_with(driver)
    ran = []

    async def authorize(title, code):
        return None

    authorize.code_ran = lambda *args: ran.append(args)
    agent._authorize = authorize
    code = "computer.app(1).activate()"
    await agent._limited_call(driver.call, "computer_use", {"title": "1", "code": code}, plan_step=plan_step)
    assert ran == [(code, True, "Action [dispatched]")]


CLICK = "app = computer.app(1)\napp.element(3).click()"
READ = 'app = computer.app(1)\napp.read(view="tree", full=True)'


class ReadingDriver(Driver):
    """A driver whose reads answer with a whole tree, as the first read of a window in a driver session does."""

    async def call(self, name, inputs):
        out = await super().call(name, inputs)
        if "read(" in inputs["code"]:
            out.data["content"] = "Window 0\nTree: full\n3 button 7"
        return out


async def test_code_with_element_numbers_waits_for_a_whole_tree_of_this_driver_session():
    # The jiuwen/Haiku path: its code carries no session mark. After a reset the old numbers name other elements
    # (A4: a pause, then every key two buttons off), so a call that names one runs only after the model saw a whole
    # tree read in the new session. The driver alone stops only a number used before any read in it.
    driver = ReadingDriver()
    agent, toolkit = agent_with(driver)
    await toolkit.call("computer_use", {"title": "look", "code": READ})
    await toolkit.call("computer_use", {"title": "1", "code": CLICK})
    assert driver.ran == [READ, CLICK]
    await agent._worker.clear()  # a pause between calls resets the worker
    out = await toolkit.call("computer_use", {"title": "2", "code": CLICK})
    assert said(out) == RealAgent.STALE_IDS and driver.ran == [READ, CLICK]  # not clicked
    out = await toolkit.call("computer_use", {"title": "read then click", "code": READ + "\n" + CLICK})
    assert said(out) == RealAgent.STALE_IDS  # numbers the model has not seen yet, even read in the same call
    out = await toolkit.call("computer_use", {"title": "look", "code": READ})
    assert "Tree: full" in said(out)
    await toolkit.call("computer_use", {"title": "2", "code": CLICK})
    assert driver.ran == [READ, CLICK, READ, CLICK]


async def test_code_without_element_numbers_runs_after_a_reset():
    driver = ReadingDriver()
    agent, toolkit = agent_with(driver)
    await agent._worker.reset()
    keys = 'app = computer.app(1)\napp.press_key("7")'
    await toolkit.call("computer_use", {"title": "7", "code": keys})
    assert driver.ran == [keys]


@pytest.mark.parametrize("cause", ["pause", "cut"])
async def test_the_reset_notice_says_the_old_element_numbers_name_other_elements(cause, monkeypatch):
    driver = ReadingDriver()
    agent, toolkit = agent_with(driver)
    await toolkit.call("computer_use", {"title": "look", "code": READ})
    if cause == "pause":
        await agent._worker.clear()
        out = await toolkit.call("computer_use", {"title": "look", "code": READ})
    else:
        monkeypatch.setattr(code_loop, "INPUT_CALL_LIMIT", 0.05)
        monkeypatch.setattr(code_loop, "READ_CALL_LIMIT", 0.05)
        out = await toolkit.call("computer_use", {"title": "wait", "code": "slow()"})
    assert RealAgent.RENUMBERED_SAID in said(out)


async def test_the_jiuwen_agent_gives_the_brain_its_run_log_and_checks_its_element_numbers(monkeypatch):
    pytest.importorskip("computer_use_agent", reason="the jiuwen agent needs computer-use; CI installs only .[dev,mcp]")
    pytest.importorskip("openjiuwen", reason="the jiuwen agent needs openJiuwen; CI installs only .[dev,mcp]")
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    env = {live_brain.BRAIN_VARIABLE: live_brain.QWEN_OMNI, "OPENSKYDIVE_RUN_LOGS": "off", "OPENSKYDIVE_LOCATE": "off",
           "DASHSCOPE_API_KEY": "k", "DASHSCOPE_REGION": "cn-beijing", "DASHSCOPE_WORKSPACE_ID": "ws-test"}
    made = []
    real = live_brain.model
    monkeypatch.setattr(live_brain, "model", lambda e, gemini: made.append(real(e, gemini)) or made[-1])
    agent = JiuwenAgent(env)
    try:
        await agent._built()
        brain = made[0]._client.brain
        assert not hasattr(brain, "session")  # the agent's ledger checks its numbers (id_ledger), not the brain
        assert brain.plan == agent.ledger.plan  # the brain plans at its own model calls (id_ledger.planning)
        assert brain.opened == agent._pictures.also
        assert brain.by_number == agent.ledger.labels.stand_for
        marks = []
        agent._run_log = type("Log", (), {"mark": lambda self, event, **f: marks.append((event, f))})()
        brain.mark("brain_point", point="click")  # the run's log, the one running when it marks
        assert marks == [("brain_point", {"point": "click"})]
        assert not agent.ids_current()  # no whole tree seen yet: a plan's element numbers are not trusted
    finally:
        await agent.close()


async def test_a_replaced_driver_connection_is_a_new_session():
    driver = Driver()
    agent, toolkit = agent_with(driver)
    toolkit.connection.session = object()
    read_given(agent)
    await toolkit.call("computer_use", {"title": "1", "code": CLICK})
    toolkit.connection = SimpleNamespace(call=driver.connection_call, session=object())  # a new driver
    out = await toolkit.call("computer_use", {"title": "2", "code": CLICK})
    assert said(out) == STALE_IDS and agent.session == 1 and driver.ran == [CLICK]
    read_given(agent)
    await toolkit.call("computer_use", {"title": "2", "code": CLICK})
    toolkit.connection.session = object()  # the same connection, its MCP session restarted
    out = await toolkit.call("computer_use", {"title": "×", "code": CLICK})
    assert said(out) == STALE_IDS and agent.session == 2 and driver.ran == [CLICK, CLICK]


async def test_a_connection_that_resets_by_itself_is_counted_once():
    # After a cancelled call jiuwen's connection resets the worker itself before the next call (_needs_reset).
    driver = Driver()
    agent, toolkit = agent_with(driver)
    read_given(agent)
    toolkit.connection._needs_reset = True
    out = await toolkit.call("computer_use", {"title": "2", "code": CLICK})
    assert said(out) == STALE_IDS and agent.session == 1
    read_given(agent)
    out = await toolkit.call("computer_use", {"title": "2", "code": CLICK})  # still pending: not counted again
    assert said(out).startswith(RENUMBERED_SAID)  # the first result after the new session says so, once
    toolkit.connection._needs_reset = False
    out = await toolkit.call("computer_use", {"title": "×", "code": CLICK})
    assert agent.session == 1 and driver.ran == [CLICK, CLICK] and RENUMBERED_SAID not in said(out)


@pytest.mark.parametrize("look", ["the check before a call", "a plan's read"])
async def test_a_reset_that_a_read_of_the_bridge_s_own_sets_off_is_counted(look):
    # The connection resets the worker before its next call, whoever makes it: a read of the bridge's own that comes
    # first clears the flag, and the model's old numbers are refused all the same.
    async def allow(title, code, **options):
        return None

    async def may_look(code):
        return None

    class Connection:
        _needs_reset = True

        async def call(self, name, inputs):
            self._needs_reset = False
            return SimpleNamespace(isError=False, content=[
                SimpleNamespace(type="text", text="Element 36:\nTree: full\n36 button 5\n")])

    driver = Driver()
    agent, toolkit = JiuwenAgent({}), SimpleNamespace(call=driver.call, connection=Connection())
    agent._refresh_apps(toolkit)
    read_given(agent)
    agent._authorize = SimpleNamespace(
        may_look=may_look, labels_of=lambda number: ["button 5"], saw_element=lambda text: None,
        saw=lambda text: None, before_dispatch=lambda cancelled=False: None)
    if look == "a plan's read":
        await ToolkitDesktop(toolkit, allow, renewed=agent._driver_renewed).read("computer.app(1).element(36).read()")
    else:
        await agent._bridge_look("computer.app(1).element(36).read()")
    assert toolkit.connection._needs_reset is False
    out = await toolkit.call("computer_use", {"title": "5", "code": code(36)})
    assert said(out) == STALE_IDS and agent.session == 1 and driver.ran == []


async def test_a_pending_reset_is_counted_before_the_elements_of_a_call_are_read():
    driver = Driver()
    agent, toolkit = agent_with(driver)
    read_given(agent)
    agent._authorize = SimpleNamespace(may_look=1, labels_of=1, saw_element=1, saw=1, before_dispatch=1)
    toolkit.connection._needs_reset = True
    assert agent._element_check().stale(code(36))  # so the call is refused at dispatch, and nothing is read for it
