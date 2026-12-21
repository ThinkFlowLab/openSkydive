"""Element numbers belong to one driver session: after a reset of the worker (a pause, a stop, a call cut at its limit)
the agent refuses a call planned before it (live_brain.SESSION_LINE), so an old number never clicks another element."""
import asyncio
import sys
import types
from types import SimpleNamespace

import pytest

from openskydive_bridge import code_loop, live_brain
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


def code(element, session):
    return f"app = computer.app(1)\napp.element({element}).click()" + live_brain.SESSION_LINE.format(session=session)


def said(out):
    return out.error or out.data["content"]


@pytest.mark.parametrize("cause", ["pause", "stop", "cut"])
async def test_a_call_planned_before_a_reset_is_refused_and_one_after_it_runs(cause, monkeypatch):
    driver = Driver()
    agent, toolkit = agent_with(driver)
    await toolkit.call("computer_use", {"title": "1", "code": code(36, 0)})
    assert driver.ran == [code(36, 0)] and agent.session == 0
    if cause == "pause":  # what reset_when_held does at a pause between calls
        await agent._worker.clear()
    elif cause == "stop":
        agent._worker.clear_soon()
        await agent._worker._soon
    else:  # a call that keeps running past the limit is cut and the worker reset
        monkeypatch.setattr(code_loop, "INPUT_CALL_LIMIT", 0.05)
        monkeypatch.setattr(code_loop, "READ_CALL_LIMIT", 0.05)
        out = await toolkit.call("computer_use", {"title": "wait", "code": "slow()" + live_brain.SESSION_LINE.format(
            session=0)})
        assert said(out).startswith("Stopped after")
    assert driver.resets == 1 and agent.session == 1
    out = await toolkit.call("computer_use", {"title": "2", "code": code(44, 0)})
    assert said(out) == live_brain.OLD_SESSION and driver.ran == [code(36, 0)]  # not clicked
    await toolkit.call("computer_use", {"title": "2", "code": code(38, 1)})
    assert driver.ran[-1] == code(38, 1)


async def test_unstamped_code_runs_as_before():
    driver = Driver()
    agent, toolkit = agent_with(driver)
    await agent._worker.reset()
    await toolkit.call("computer_use", {"title": "1", "code": "app = computer.app(1)\napp.element(3).click()"})
    assert driver.ran == ["app = computer.app(1)\napp.element(3).click()"]


async def test_the_jiuwen_agent_gives_the_brain_its_driver_session(monkeypatch):
    pytest.importorskip("computer_use_agent", reason="the jiuwen agent needs computer-use; CI installs only .[dev,mcp]")
    pytest.importorskip("openjiuwen", reason="the jiuwen agent needs openJiuwen; CI installs only .[dev,mcp]")
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    env = {live_brain.BRAIN_VARIABLE: live_brain.QWEN_OMNI, "OPENSKYDIVE_RUN_LOGS": "off", "OPENSKYDIVE_LOCATE": "off",
           "DASHSCOPE_API_KEY": "k", "DASHSCOPE_REGION": "cn-beijing", "DASHSCOPE_WORKSPACE_ID": "ws-test"}
    made = []
    real = live_brain.model
    monkeypatch.setattr(live_brain, "model", lambda e: made.append(real(e)) or made[-1])
    agent = JiuwenAgent(env)
    try:
        await agent._built()
        brain = made[0]._client.brain
        assert brain.session() == 0
        agent.session += 1  # as a reset of the worker counts it
        assert brain.session() == 1
        marks = []
        agent._run_log = type("Log", (), {"mark": lambda self, event, **f: marks.append((event, f))})()
        brain.mark("brain_point", point="click")  # the run's log, the one running when it marks
        assert marks == [("brain_point", {"point": "click"})]
    finally:
        await agent.close()


async def test_a_replaced_driver_connection_is_a_new_session():
    driver = Driver()
    agent, toolkit = agent_with(driver)
    toolkit.connection.session = object()
    await toolkit.call("computer_use", {"title": "1", "code": code(36, 0)})
    toolkit.connection = SimpleNamespace(call=driver.connection_call, session=object())  # a new driver
    out = await toolkit.call("computer_use", {"title": "2", "code": code(44, 0)})
    assert said(out) == live_brain.OLD_SESSION and agent.session == 1 and driver.ran == [code(36, 0)]
    await toolkit.call("computer_use", {"title": "2", "code": code(38, 1)})
    toolkit.connection.session = object()  # the same connection, its MCP session restarted
    out = await toolkit.call("computer_use", {"title": "×", "code": code(46, 1)})
    assert said(out) == live_brain.OLD_SESSION and agent.session == 2


async def test_a_connection_that_resets_by_itself_is_counted_once():
    # After a cancelled call jiuwen's connection resets the worker itself before the next call (_needs_reset).
    driver = Driver()
    agent, toolkit = agent_with(driver)
    toolkit.connection._needs_reset = True
    out = await toolkit.call("computer_use", {"title": "2", "code": code(44, 0)})
    assert said(out) == live_brain.OLD_SESSION and agent.session == 1
    await toolkit.call("computer_use", {"title": "2", "code": code(38, 1)})  # still pending: not counted again
    toolkit.connection._needs_reset = False
    await toolkit.call("computer_use", {"title": "×", "code": code(46, 1)})
    assert agent.session == 1 and driver.ran == [code(38, 1), code(46, 1)]
