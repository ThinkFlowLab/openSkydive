"""The driver connection starts as soon as the agent is built, not at the first task's first call.

On the Mac (2026-12-22, 7 rounds) the first task spent 0.22 s more listing the apps than every later task (0.70 s
against 0.46 s): the listing was the call that started the driver's MCP server. The agent is built ahead of the first
task (RealAgent.warm, when the bridge starts), so the connection can start then too. Starting it reads nothing and
acts on nothing: it starts the driver's local server process and asks it for its tools, no computer_use call.

On Windows it starts beside the build, which took 5.7 s of the bridge's start (2026-12-27) before the driver's 2.7 s began:
what speech or the bar asked for in that time was dropped, and the first task waited 3 s to list the apps.
"""

import asyncio
import threading

import pytest

from openskydive_bridge.driver_warm import CONNECT_AND_LIST, CONNECT_ONLY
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



# --- beside the build, on Windows ----------------------------------------------------------------------------
class Early(Connection):
    """A driver connection that records the code of each call, and its close."""

    def __init__(self, fails=False):
        super().__init__(fails)
        self.closed = 0

    async def call(self, name, arguments):
        self.calls.append(arguments.get("code", name))

    async def close(self):
        self.closed += 1


def starting(cls, *connections, platform="win32"):
    """An agent whose build waits for ``go``, then makes a toolkit as the real one does (``_refresh_apps``)."""
    left = list(connections)

    class Starting(cls):
        def __init__(self):
            super().__init__({RUN_LOGS: "off"})
            self._warmth.platform = platform
            self.go, self.fail_next, self.own = threading.Event(), False, Early()

        def _new_connection(self):
            return left.pop(0)

        def _build(self):
            assert self.go.wait(10)
            if self.fail_next:
                raise RuntimeError("build failed")
            toolkit = Toolkit(self.own)

            async def call(name, inputs):
                return None

            toolkit.call = call
            self._refresh_apps(toolkit)
            return Built()

    return Starting()


async def _until(true):
    async with asyncio.timeout(5):
        while not true():
            await asyncio.sleep(0.001)


async def _finish(agent):
    agent.go.set()
    await _built(agent)


@pytest.mark.parametrize("cls", CLASSES)
async def test_on_windows_the_agent_takes_the_connection_started_beside_its_build(cls):
    early = Early()
    agent = starting(cls, early)
    agent.warm()
    await _until(lambda: early.starts)
    assert agent._agent is None and early.calls == []  # started before the agent is there, and asked nothing
    await _finish(agent)
    assert agent._toolkit.connection is early and agent.own.starts == 0  # one driver
    assert early.closed == 0


@pytest.mark.parametrize("cls", CLASSES)
@pytest.mark.parametrize("platform", ["darwin", "linux"])
async def test_on_mac_and_linux_the_driver_still_starts_after_the_build(cls, platform):
    early = Early()
    agent = starting(cls, early, platform=platform)
    agent.warm()
    assert agent.warm_driver() is False and agent.get_ready() is False
    await asyncio.sleep(0.02)
    await _finish(agent)
    assert early.starts == 0 and agent.own.starts == 1 and agent.own.calls == []


@pytest.mark.parametrize("cls", CLASSES)
@pytest.mark.parametrize("asks, done", [
    (["warm_driver"], CONNECT_ONLY), (["get_ready"], CONNECT_AND_LIST),
    (["warm_driver", "get_ready"], CONNECT_AND_LIST), (["get_ready", "warm_driver"], CONNECT_AND_LIST)])
async def test_what_is_asked_for_before_the_driver_is_there_is_done_once_it_is(cls, asks, done):
    early = Early()
    agent = starting(cls, early)
    agent.warm()
    for ask in asks:
        assert getattr(agent, ask)() is True
    await _until(lambda: early.calls)
    assert agent._agent is None  # the build still goes on
    await _finish(agent)
    assert early.calls == [done]


@pytest.mark.parametrize("cls", CLASSES)
@pytest.mark.parametrize("ask", ["warm_driver", "get_ready"])
async def test_what_was_asked_for_is_not_done_once_private_mode_or_a_pause_began(cls, ask):
    early = Early()
    agent = starting(cls, early)
    agent.warm()
    getattr(agent, ask)(lambda: False)
    await _finish(agent)
    assert early.starts and early.calls == []


@pytest.mark.parametrize("cls", CLASSES)
async def test_a_task_given_during_the_build_has_the_driver_connected_meanwhile(cls):
    early = Early()
    agent = starting(cls, early)
    task = asyncio.ensure_future(agent.run("Do it", "c", lambda kind, data: None, _allow))
    await _until(lambda: early.calls)
    assert early.calls == [CONNECT_ONLY] and not task.done()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await _finish(agent)
    assert early.calls.count(CONNECT_ONLY) == 1  # stopped: at most reset after it, never connected again


@pytest.mark.parametrize("cls", CLASSES)
async def test_an_early_connection_that_does_not_start_leaves_the_agent_its_own(cls, caplog):
    early = Early(fails=True)
    agent = starting(cls, early)
    agent.warm()
    agent.warm_driver()
    await _until(lambda: agent._early is None)
    await _finish(agent)
    assert agent._toolkit.connection is agent.own and agent.own.starts == 1
    assert agent.own.calls == [CONNECT_ONLY]  # asked for once, and kept until there is a driver
    assert "driver missing" not in caplog.text


@pytest.mark.parametrize("cls", CLASSES)
async def test_a_build_that_fails_closes_the_early_connection_and_the_next_makes_another(cls):
    early, second = Early(), Early()
    agent = starting(cls, early, second)
    agent.fail_next = True
    agent.warm()
    await _until(lambda: agent._early_connection is early)
    await _finish(agent)
    await agent.close()
    assert early.closed == 1 and agent.warm_driver() is False
    await agent.clear()  # a stop has no driver to reset
    agent.fail_next = False
    agent.warm()
    await _built(agent)
    assert agent._toolkit.connection is second and second.starts >= 1 and second.closed == 0


@pytest.mark.parametrize("cls", CLASSES)
async def test_a_close_during_the_build_leaves_no_request_behind(cls):
    early = Early()
    agent = starting(cls, early)
    agent.warm()
    await _until(lambda: agent._early_connection is early)
    closing = asyncio.ensure_future(agent.close())
    await _finish(agent)
    await closing
    assert agent.warm_driver() is False and early.calls == []
