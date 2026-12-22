"""The driver connection starts as soon as the agent is built, not at the first task's first call.

On the Mac (Cloud voice, 2026-12-22, 7 rounds) the first task after voice turned on spent 0.22 s more listing the apps
than every later task (0.70 s against 0.46 s): the listing was the call that started the driver's MCP server. The agent
is built when voice turns on (RealAgent.warm), so the connection can start then too. Starting it reads nothing and
acts on nothing: it starts the driver's local server process and asks it for its tools, no computer_use call.
"""

import asyncio

import pytest

from openskydive_bridge.jiuwen_agent import JiuwenAgent
from openskydive_bridge.real_agent import RealAgent
from openskydive_bridge.run_log import VARIABLE as RUN_LOGS

from .test_build_off_loop import Built


class Connection:
    def __init__(self, fails=False):
        self.starts = 0
        self.calls = []
        self._fails = fails

    async def start(self):
        self.starts += 1
        await asyncio.sleep(0)
        if self._fails:
            raise RuntimeError("driver missing")

    async def call(self, name, arguments):
        self.calls.append(name)


class Toolkit:
    def __init__(self, connection):
        self.connection = connection


def built_with(cls, connection):
    """``cls`` whose build leaves a toolkit with ``connection``, as the real build does (``_refresh_apps``)."""

    class WithToolkit(cls):
        def __init__(self):
            super().__init__({RUN_LOGS: "off"})
            self.fail_next = False

        def _build(self):
            if self.fail_next:
                raise RuntimeError("build failed")
            self._toolkit = Toolkit(connection)
            return Built()

    return WithToolkit


CLASSES = [RealAgent, JiuwenAgent]


async def _built(agent):
    for _ in range(200):
        if agent._building is None:
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.01)  # the start scheduled when the build ended


@pytest.mark.parametrize("cls", CLASSES)
async def test_the_connection_starts_once_the_warm_build_ends_and_nothing_is_called(cls):
    connection = Connection()
    agent = built_with(cls, connection)()
    agent.warm()
    await _built(agent)
    assert agent._agent is not None
    assert connection.starts == 1
    assert connection.calls == []  # no listing, no read, no reset: only the server started


@pytest.mark.parametrize("cls", CLASSES)
async def test_a_connection_that_fails_to_start_is_left_to_the_first_call(cls, caplog):
    connection = Connection(fails=True)
    agent = built_with(cls, connection)()
    agent.warm()
    await _built(agent)
    assert connection.starts == 1 and agent._agent is not None
    assert "driver missing" not in caplog.text  # the type only: an error's words can carry a path
    assert await agent.run("Do it", "c", lambda kind, data: None, _allow) == "Done."


@pytest.mark.parametrize("cls", CLASSES)
async def test_a_build_that_fails_starts_no_connection(cls):
    connection = Connection()
    agent = built_with(cls, connection)()
    agent.fail_next = True
    agent.warm()
    await _built(agent)
    assert agent._agent is None and connection.starts == 0


@pytest.mark.parametrize("cls", CLASSES)
async def test_an_agent_without_a_toolkit_connection_builds_as_before(cls):
    class Plain(cls):
        def __init__(self):
            super().__init__({RUN_LOGS: "off"})

        def _build(self):
            return Built()

    agent = Plain()
    agent.warm()
    await _built(agent)
    assert agent._agent is not None


async def _allow(title, code):
    return None

