import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time
import venv
from contextlib import suppress

import pytest

from openskydive_bridge.code_loop import RESET_WAIT
from openskydive_bridge.fake_agent import FakeAgent
from openskydive_bridge.jiuwen_agent import ABORT_WAIT
from openskydive_bridge.server import LET_GO_SECONDS, end_within, let_go_within, serve
from openskydive_bridge.protocol import parse_command
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.session import Session

START = '{"dir":"command","type":"start","task":"t1","text":"Export this report as a PDF","mode":"act"}\n'
EOF_LINE = ""


class Pipe:
    """Lines arriving over time, as they do on stdin; an empty line is the end."""

    def __init__(self):
        self._lines = asyncio.Queue()

    def write(self, line):
        self._lines.put_nowait(line)

    async def read_line(self):
        return await self._lines.get()


async def serving(agent):
    pipe, events = Pipe(), []
    session = Session(agent, events.append, scope=EveryApp())
    return pipe, events, asyncio.create_task(serve(pipe.read_line, session))


async def until(condition):
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0.001)


async def test_a_command_line_is_carried_out():
    pipe, events, server = await serving(FakeAgent([("Reading the window", "app.read()")]))
    pipe.write(START)
    await until(lambda: events and events[-1].type == "done")
    pipe.write(EOF_LINE)
    await server


async def test_lines_that_are_not_commands_are_skipped():
    pipe, events, server = await serving(FakeAgent([]))
    for line in ("not json\n", "\n", '{"dir":"command","type":"teleport"}\n', START):
        pipe.write(line)
    await until(lambda: events and events[-1].type == "done")
    pipe.write(EOF_LINE)
    await server
    assert [e.type for e in events] == ["thinking", "done"]


async def test_a_skipped_line_is_logged_without_its_contents(caplog):
    pipe, events, server = await serving(FakeAgent([]))
    pipe.write('{"secret":"hunter2"}\n')
    pipe.write(EOF_LINE)
    await server
    assert "Ignored" in caplog.text and "hunter2" not in caplog.text


async def test_the_end_of_input_stops_a_running_task_and_returns():
    pipe, events, server = await serving(FakeAgent([("Reading the window", "app.read()")], step_delay=30))
    pipe.write(START)
    await until(lambda: len(events) == 2)
    pipe.write(EOF_LINE)
    await asyncio.wait_for(server, 2)
    assert events[-1].type == "stopped"


async def test_a_command_that_blows_up_does_not_end_the_bridge(caplog):
    class Broken:
        handled = 0

        def arrived(self, command):
            raise RuntimeError("boom")

        async def handle(self, command):
            self.handled += 1
            raise RuntimeError("boom")

        async def close(self):
            pass

    pipe, session = Pipe(), Broken()
    for line in (START, START, EOF_LINE):
        pipe.write(line)
    await serve(pipe.read_line, session)
    assert session.handled == 2 and "RuntimeError" in caplog.text


class Stuck:
    """A session whose running task does not let go when the app goes away (seen on Windows: a task killed while
    it asked for a confirmation kept going and its close never returned, so the bridge outlived the app)."""

    def arrived(self, command):
        pass

    async def handle(self, command):
        pass

    async def close(self):
        await asyncio.Event().wait()


async def test_the_end_of_input_arranges_the_bridges_end_even_when_the_session_does_not_let_go():
    pipe, ended = Pipe(), asyncio.Event()
    server = asyncio.create_task(serve(pipe.read_line, Stuck(), on_input_end=ended.set))
    pipe.write(START)
    pipe.write(EOF_LINE)
    await asyncio.wait_for(ended.wait(), 2)
    assert not server.done()  # still closing: what on_input_end arranged has to end the process
    server.cancel()


async def test_a_command_line_does_not_arrange_the_bridges_end():
    pipe, ended = Pipe(), []
    server = asyncio.create_task(serve(pipe.read_line, Stuck(), on_input_end=lambda: ended.append(1)))
    pipe.write(START)
    await asyncio.sleep(0.05)
    assert ended == []
    server.cancel()


def test_end_within_ends_the_process_when_closing_takes_too_long(caplog):
    exited = threading.Event()
    end_within(0.05, exit=lambda code: exited.set())
    assert exited.wait(2)
    assert "did not end within" in caplog.text


def test_end_within_leaves_a_close_that_finished_alone():
    exited = threading.Event()
    timer = end_within(0.05, exit=lambda code: exited.set())
    timer.cancel()
    assert not exited.wait(0.2)


class Holds:
    """An agent that ignores its cancellation until ``let_go`` is set, 5 s at most."""

    def __init__(self):
        self.let_go = asyncio.Event()

    async def run(self, query, conversation_id, emit, authorize):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            async with asyncio.timeout(5):
                await self.let_go.wait()
            raise


async def test_a_request_that_waits_for_a_run_to_end_does_not_begin_once_the_app_has_gone():
    agent, events = Holds(), []
    session = Session(agent, events.append, scope=EveryApp())
    await session.handle(parse_command(START))
    await asyncio.sleep(0.01)
    waiting = asyncio.create_task(session.handle(parse_command(START.replace("t1", "t2"))))
    await until(lambda: events[-1].type == "stopped")
    session.input_ended()
    agent.let_go.set()
    await waiting
    assert [(e.type, e.fields["task"]) for e in events] == [("thinking", "t1"), ("stopped", "t1")]


# Starts a driver's stand-in that reads no input, in a process group of its own. It has started an app (a sleep) and a
# worker on this Python. All three end by themselves after 20 s. Then it leaves, as end_within does.
LEAVES = """
import subprocess, sys
from openskydive_bridge import server
server.ORPHAN_SECONDS = 1
driver = 'sleep 20 & echo $!; "$0" -c "import time; time.sleep(20)" $1 & echo $!; wait'
deaf = subprocess.Popen(["/bin/sh", "-c", driver, *(sys.argv[1:] or [sys.executable])], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True, text=True)
print(deaf.stdout.readline().strip(), deaf.stdout.readline().strip(), deaf.pid, flush=True)
server.leave(1)
"""


def _runs(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.skipif(sys.platform == "win32", reason="on Windows the driver runs in a job that ends with the bridge")
@pytest.mark.parametrize("locale", ["C", "zh_CN.UTF-8"])  # ps writes the start of a process in the user's language
def test_a_driver_that_reads_no_input_ends_with_the_bridge_and_the_app_it_opened_stays(locale):
    _leaves(locale, LEAVES)


@pytest.mark.skipif(sys.platform == "win32", reason="on Windows the driver runs in a job that ends with the bridge")
@pytest.mark.parametrize("in_a_venv", [True, False])
def test_the_worker_of_a_driver_in_another_python_ends_with_the_bridge_too(tmp_path, in_a_venv):
    if not in_a_venv and sys.prefix == sys.base_prefix:
        pytest.skip("this Python is not in a venv: there is no other one outside a venv")
    python, argument = os.path.realpath(sys.executable), "-m computer_use_mcp.runtime"
    if in_a_venv:
        venv.create(tmp_path / "driver", with_pip=False)
        python, argument = str(tmp_path / "driver/bin/python"), ""
    asked = """
from openskydive_bridge import driver_patches
driver_patches.REQUIRED = {}
driver_patches._asked(sys.argv[1])
"""
    _leaves("C", LEAVES.replace("server.ORPHAN_SECONDS = 1\n", "server.ORPHAN_SECONDS = 1\n" + asked), python, argument)


def _leaves(locale, program, *driver):
    bridge = subprocess.Popen([sys.executable, "-c", program, *driver], stdout=subprocess.PIPE, text=True, start_new_session=True,
                              env={**os.environ, "LC_ALL": locale})
    app, *own = (int(pid) for pid in bridge.communicate(timeout=15)[0].split())
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(bridge.pid, signal.SIGKILL)  # as the app does once the bridge has ended (kill_tree)
    try:
        assert bridge.returncode == 1
        assert len(own) == 2 and all(map(_runs, own))  # they get their time to end by themselves
        overdue = time.monotonic() + 8
        while any(map(_runs, own)) and time.monotonic() < overdue:
            time.sleep(0.05)
        assert not any(map(_runs, own))
        assert _runs(app)
    finally:
        os.kill(app, signal.SIGKILL)


def test_the_bridge_leaves_also_when_it_cannot_look_for_what_it_started():
    program = "import os; from openskydive_bridge import server; os.environ['PATH'] = ''; server.leave(1)"
    assert subprocess.run([sys.executable, "-c", program], capture_output=True, timeout=15).returncode == 1


def test_a_run_that_does_not_let_go_ends_the_process_and_says_why():
    order, exited = [], threading.Event()
    let_go_within(0.05, lambda: order.append("why"), exit=lambda code: (order.append(code), exited.set()))
    assert exited.wait(2)
    assert order == ["why", 1]


def test_the_process_ends_also_when_saying_why_does_not_return():
    exited, blocked = threading.Event(), threading.Event()
    let_go_within(0.05, lambda: blocked.wait(5), exit=lambda code: exited.set())
    assert exited.wait(3)
    blocked.set()


def test_a_run_that_lets_go_in_time_leaves_the_process_alone():
    exited = threading.Event()
    let_go_within(0.05, lambda: None, exit=lambda code: exited.set())()
    assert not exited.wait(0.3)


def test_the_clean_ups_with_limits_of_their_own_end_well_before_the_run_counts_as_stuck():
    assert LET_GO_SECONDS >= RESET_WAIT + ABORT_WAIT + 4  # margin for a slow computer


async def test_the_limit_runs_from_the_end_of_a_run_until_its_agent_has_let_go():
    agent, limits, events = Holds(), [], []

    def ending():
        limits.append("runs")
        return lambda: limits.append("over")

    session = Session(agent, events.append, scope=EveryApp(), on_run_ending=ending)
    await session.handle(parse_command(START))
    await asyncio.sleep(0.01)
    assert limits == []
    stopping = asyncio.create_task(session.handle(parse_command('{"dir":"command","type":"stop","task":"t1"}')))
    await until(lambda: events[-1].type == "stopped")  # said at once
    assert limits == ["runs"] and not stopping.done()
    agent.let_go.set()
    await stopping
    assert limits == ["runs", "over"]
