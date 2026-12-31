"""The driver's server process ends while the bridge runs on: the next call starts a new one.

The computer-use library's connection is started once and does not notice that its server ended, so before this every
later call failed at once ("ClosedResourceError") until openSkydive was started again.

The real connection against a stand-in MCP server that touches no desktop; it writes down each call it gets. Needs the
computer-use agent (not installed in CI, which runs the bridge alone). Only processes started here are ended.
"""

import ast
import asyncio
import contextvars
import os
import signal
import sys
import time
from types import SimpleNamespace

import pytest

from openskydive_bridge import driver_connection, driver_leftovers, driver_patches, jiuwen_agent, real_desktop
from openskydive_bridge.code_loop import Worker
from openskydive_bridge.driver import run_step
from openskydive_bridge.driver_connection import BEGAN_ANEW, FORGET, RESET_TOOL, DriverConnection, kept
from openskydive_bridge.id_ledger import STALE_IDS
from openskydive_bridge.messages import Message
from openskydive_bridge.openjiuwen_shapes import AgentFailed
from openskydive_bridge.real_agent import RealAgent
from .test_driver_session import CLICK, read_given, said, tool_output  # noqa: F401 - a fixture
from .test_plan_runner import Calculator, plan, press, runner

pytest.importorskip("computer_use_agent.connection")

SERVER = r'''
import os, subprocess, sys
import anyio
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

server = Server("ends")

def note(line):
    with open(sys.argv[1], "a", encoding="utf-8") as f:
        f.write(f"{os.getpid()} {line!r}\n")

@server.list_tools()
async def tools():
    schema = {"type": "object"}
    return [types.Tool(name=n, inputSchema=schema) for n in ("computer_use", "computer_use_reset")]

@server.call_tool()
async def call(name, arguments):
    code = arguments.get("code", name)
    meta = server.request_context.meta
    scope = meta and (meta.model_extra or {}).get("computer-use-activity-scope")
    note("turn ended" if scope and scope.get("end") else code)
    if code.endswith("end"):
        os._exit(3)
    apart = dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.DEVNULL)  # the server's own pipes end with it
    if code == "busy worker":  # as the driver's: a process group of its own, which knows nothing of the server's end
        worker = "import sys, time\nwhile True:\n    open(sys.argv[1], 'a').write('.')\n    time.sleep(0.02)"
        subprocess.Popen([sys.executable, "-c", worker, sys.argv[1] + ".beats", "computer_use_mcp.runtime"],
                         start_new_session=True, **apart)
    if code == "open app":
        app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True,
                               **apart)
        return [types.TextContent(type="text", text=str(app.pid))]
    return [types.TextContent(type="text", text="done")]

async def main():
    note("started")
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options(
            experimental_capabilities={"computer-use-activity-scope": {"version": 1}}))

anyio.run(main)
'''


class Servers:
    """What the stand-in servers of one test wrote down."""

    def __init__(self, folder):
        self.script, self.log = folder / "server.py", folder / "calls"
        self.script.write_text(SERVER, encoding="utf-8")

    def config(self):
        from computer_use_agent.config import McpConfig

        return McpConfig(command=sys.executable, args=(str(self.script), str(self.log)))

    def lines(self):
        return [(pid, ast.literal_eval(what)) for pid, what in (line.split(" ", 1)
                                                         for line in self.log.read_text(encoding="utf-8").splitlines())]

    def started(self):
        return [int(pid) for pid, what in self.lines() if what == "started"]

    def got(self, code):
        return sum(what == code for _, what in self.lines())


@pytest.fixture
def servers(tmp_path):
    return Servers(tmp_path)


@pytest.fixture
async def desktop(servers, monkeypatch):
    """The other agents' desktop (Instant, undo, an agent over MCP), its driver the stand-in."""
    from computer_use_agent.connection import McpConnection

    config = SimpleNamespace(mcp_config=servers.config)
    monkeypatch.setattr(real_desktop, "_library", lambda: (lambda **options: config, McpConnection))
    monkeypatch.setattr(driver_patches, "require", lambda: None)
    monkeypatch.setattr(driver_patches, "with_driver_python", lambda given: given)
    monkeypatch.setattr(jiuwen_agent, "with_driver_env", lambda given, env: given)
    made = real_desktop.ComputerUseDesktop()
    yield made
    await made.close()


@pytest.fixture
async def toolkit(servers):
    """The bridge's own agent's toolkit, as its build leaves it (``_refresh_apps``)."""
    from computer_use_agent.connection import McpConnection

    connection = McpConnection(servers.config())
    made = SimpleNamespace(connection=connection)

    async def call(name, inputs):  # as the library's own toolkit
        result = await made.connection.call(name, inputs)
        text = result.content[0].text
        return SimpleNamespace(success=not result.isError, data={"content": text}, error=text if result.isError else None)

    made.call, made.plain, made.agent = call, call, jiuwen_agent.JiuwenAgent({})
    made.agent._refresh_apps(made)
    yield made
    await made.connection.close()


async def _server_ends(servers):
    """End the stand-in this test started, between calls, and let the bridge's reader see it."""
    os.kill(servers.started()[-1], signal.SIGTERM)
    await asyncio.sleep(0.5)


async def test_another_agents_task_goes_on_after_the_server_ended_between_calls(desktop, servers):
    await desktop.call("Look", "first")
    await _server_ends(servers)
    assert (await desktop.call("Look", "second"))["isError"] is False
    assert len(servers.started()) == 2 and servers.got("second") == 1


async def test_another_agents_task_goes_on_after_the_server_ended_in_a_call(desktop, servers):
    with pytest.raises(Exception):
        await desktop.call("Act", "end")
    assert (await desktop.call("Look", "second"))["isError"] is False
    assert servers.got("end") == 1  # its effect is unknown: never sent again
    assert len(servers.started()) == 2


async def test_the_agents_next_call_goes_on_after_the_server_ended_between_calls(toolkit, servers):
    await toolkit.connection.call("computer_use", {"code": "first"})
    await _server_ends(servers)
    assert (await toolkit.connection.call("computer_use", {"code": "second"})).isError is False
    assert len(servers.started()) == 2 and servers.got("second") == 1


async def test_the_agents_next_call_goes_on_after_the_server_ended_in_a_call(toolkit, servers):
    with pytest.raises(Exception):
        await toolkit.connection.call("computer_use", {"code": "end"})
    assert (await toolkit.connection.call("computer_use", {"code": "second"})).isError is False
    assert servers.got("end") == 1 and len(servers.started()) == 2


async def _gives(connection, code):
    return await connection.call("computer_use", {"code": code})


async def test_the_library_shows_that_its_server_ended(servers):
    """``_ended`` reads the library's own streams: a library that changed them has to fail here."""
    from computer_use_agent.connection import McpConnection

    connection = McpConnection(servers.config())
    try:
        assert not driver_connection._ended(connection)
        await connection.start()
        streams = connection.session._write_stream.stream.statistics()
        assert (streams.open_send_streams, streams.open_receive_streams) == (1, 1)
        assert not driver_connection._ended(connection)
        await _server_ends(servers)
        assert driver_connection._ended(connection) and not connection._task.done()
    finally:
        await connection.close()


async def test_the_step_the_server_ended_in_is_said_to_be_unknown(desktop, toolkit, servers):
    for call in (desktop.call("Act", "end"), _gives(toolkit.connection, "end")):
        with pytest.raises(AgentFailed) as failed:
            await call
        assert failed.value.args[0].code == "failed.driverEnded"
    assert servers.got("end") == 2  # one each


async def test_a_call_right_after_the_server_was_killed_runs_once_at_most(toolkit, servers):
    await _gives(toolkit.connection, "first")
    os.kill(servers.started()[-1], signal.SIGTERM)
    try:
        await _gives(toolkit.connection, "second")
    except AgentFailed as failed:
        assert failed.args[0].code == "failed.driverEnded" and servers.got("second") == 0
    else:
        assert servers.got("second") == 1
    assert (await _gives(toolkit.connection, "third")).isError is False
    assert servers.got("third") == 1


async def test_no_way_to_the_driver_runs_a_call_of_unknown_outcome_again(toolkit, desktop, servers):
    step = CLICK + "  # end"
    read_given(toolkit.agent)
    with pytest.raises(AgentFailed):  # the model's own call: the time limits (code_loop) and restart.py's Refresher
        await toolkit.call("computer_use", {"title": "Press 3", "code": step})
    assert servers.got(step) == 1

    async def allow(title, code, **options):
        return None

    toolkit.agent._authorize = allow
    real = toolkit.agent._toolkit_desktop(toolkit, toolkit.plain)

    class OnTheDriver(Calculator):  # reads as the calculator, a plan's own way to act
        async def act(self, title, code, **options):
            return await real.act(title, code + "  # end", **options)

    outcome = await runner(OnTheDriver())(plan(press(9, "7"), press(10, "8")))
    assert not outcome.complete and "may or may not have run" in outcome.text
    assert sum("element(9)" in what for _, what in servers.lines()) == 1
    assert not any("element(10)" in what for _, what in servers.lines())

    with pytest.raises(AgentFailed):  # Instant's, undo's and another agent's steps
        await run_step(desktop, Worker(desktop.reset), "Press 4", CLICK + "  # 4 end", lambda kind, data: None, allow)
    assert servers.got(CLICK + "  # 4 end") == 1


async def test_a_call_left_over_from_an_ended_turn_is_refused_on_the_next_connection(toolkit, servers):
    connection, late = toolkit.connection, None
    async with connection.activity_turn() as turn:
        await turn.run(_gives(connection, "first"))

        async def leave():
            return contextvars.copy_context()

        late = await turn.run(leave())
    await _server_ends(servers)
    refused = await asyncio.create_task(_gives(connection, "late"), context=late)
    assert refused.isError and len(servers.started()) == 1  # and starts no driver for it
    await _gives(connection, "second")
    assert (await asyncio.create_task(_gives(connection, "late"), context=late)).isError and servers.got("late") == 0


async def test_a_turn_ends_on_the_connection_it_was_last_used_on(toolkit, servers):
    connection = toolkit.connection
    async with connection.activity_turn() as turn:
        await turn.run(_gives(connection, "first"))
        await _server_ends(servers)
        await turn.run(_gives(connection, "second"))
    ended = [int(pid) for pid, what in servers.lines() if what == "turn ended"]
    assert ended == [servers.started()[1]] and not turn.cleanup.isError


async def test_the_end_of_a_turn_starts_no_server(toolkit, servers):
    async with toolkit.connection.activity_turn() as turn:
        await turn.run(_gives(toolkit.connection, "first"))
        await _server_ends(servers)
    assert len(servers.started()) == 1


async def test_after_a_stop_a_reset_closes_the_ended_connection_and_starts_none(toolkit, desktop, servers):
    for start, reset in ((lambda: _gives(toolkit.connection, "first"), toolkit.agent._worker.clear),
                         (lambda: desktop.call("Look", "first"), Worker(desktop.reset).clear)):
        await start()
        before = len(servers.started())
        await _server_ends(servers)
        await reset()
        await reset()
        assert len(servers.started()) == before
    assert not toolkit.agent._worker.unconfirmed
    assert not (await toolkit.connection.call("computer_use", {FORGET: ["shown"]})).isError
    assert len(servers.started()) == 2 and servers.got(RESET_TOOL) == 0


async def test_callers_that_come_or_leave_while_a_server_is_replaced_get_one_new_server(toolkit, servers, monkeypatch):
    connection, looking, go = toolkit.connection, asyncio.Event(), asyncio.Event()

    async def slowly(mark, clean):
        looking.set()
        await go.wait()
        return True

    monkeypatch.setattr(driver_leftovers, "gone", slowly)
    await _gives(connection, "first")
    await _server_ends(servers)
    with pytest.raises(TimeoutError):  # a read's short limit
        await asyncio.wait_for(_gives(connection, "read"), 0.2)
    assert looking.is_set()
    stopped = asyncio.create_task(_gives(connection, "stopped"))
    await asyncio.sleep(0.05)
    began = time.monotonic()
    stopped.cancel()
    await asyncio.gather(stopped, return_exceptions=True)
    assert time.monotonic() - began < 0.1 and stopped.cancelled()  # a stop does not wait for it
    others = [asyncio.create_task(_gives(connection, name)) for name in ("a", "b", "c")]
    await asyncio.sleep(0.05)
    assert len(servers.started()) == 1
    go.set()
    assert not any(result.isError for result in await asyncio.gather(*others))
    assert len(servers.started()) == 2
    assert [servers.got(name) for name in ("read", "stopped", "a", "b", "c")] == [0, 0, 1, 1, 1]


async def test_nothing_starts_once_closed(toolkit, desktop, servers):
    await _gives(toolkit.connection, "first")
    await desktop.call("Look", "first")
    await _server_ends(servers)
    os.kill(servers.started()[0], signal.SIGTERM)
    await toolkit.connection.close()
    await desktop.close()
    for late in (_gives(toolkit.connection, "late"), toolkit.connection.start(), desktop.call("Look", "late"),
                 desktop.reset()):
        with pytest.raises(RuntimeError, match="closed"):
            await late
    assert len(servers.started()) == 2


async def test_closing_while_a_server_is_replaced_starts_none(toolkit, servers, monkeypatch):
    looking, go = asyncio.Event(), asyncio.Event()

    async def slowly(mark, clean):
        looking.set()
        await go.wait()
        return True

    monkeypatch.setattr(driver_leftovers, "gone", slowly)
    await _gives(toolkit.connection, "first")
    await _server_ends(servers)
    calling = asyncio.create_task(_gives(toolkit.connection, "second"))
    await looking.wait()
    closing = asyncio.create_task(toolkit.connection.close())
    await asyncio.sleep(0)
    go.set()
    await closing
    with pytest.raises(RuntimeError, match="closed"):
        await calling
    assert len(servers.started()) == 1


async def test_no_server_starts_while_the_old_worker_may_run(toolkit, servers, monkeypatch):
    sure = False

    async def gone(mark, clean):
        return sure

    monkeypatch.setattr(driver_leftovers, "gone", gone)
    await _gives(toolkit.connection, "first")
    await _server_ends(servers)
    for _ in range(2):
        with pytest.raises(AgentFailed) as failed:
            await _gives(toolkit.connection, "second")
        assert failed.value.args[0].code == "failed.driverLeftBehind"
    await toolkit.agent._worker.clear()
    assert toolkit.agent._worker.unconfirmed and len(servers.started()) == 1
    sure = True
    assert not (await _gives(toolkit.connection, "second")).isError and len(servers.started()) == 2


async def test_a_driver_that_cannot_start_again_is_said_so_and_tried_again(servers):
    from computer_use_agent.connection import McpConnection

    connection = kept(McpConnection(servers.config()))
    try:
        await _gives(connection, "first")
        kept_script = servers.script.read_text(encoding="utf-8")
        servers.script.write_text("raise SystemExit(1)", encoding="utf-8")
        await _server_ends(servers)
        for _ in range(2):
            with pytest.raises(AgentFailed) as failed:
                await _gives(connection, "second")
            assert failed.value.args[0].code == "failed.driverNotRestarted"
        servers.script.write_text(kept_script, encoding="utf-8")
        assert not (await _gives(connection, "second")).isError and servers.got("second") == 1
    finally:
        await connection.close()


@pytest.mark.parametrize("reset_due", [False, True])
async def test_an_ended_server_is_one_new_driver_session(toolkit, servers, reset_due):
    agent, call = toolkit.agent, lambda code: toolkit.call("computer_use", {"title": "Press 3", "code": code})
    read_given(agent)
    await call(CLICK)
    assert agent.session == 0 and servers.got(CLICK) == 1
    toolkit.connection._inner._needs_reset = reset_due  # both at once: after a cancelled call, before the next
    await _server_ends(servers)
    assert said(await call(CLICK)) == STALE_IDS  # its number is the ended worker's
    assert agent.session == 1 and len(servers.started()) == 1
    assert (await call("print(1)")).success and len(servers.started()) == 2
    read_given(agent)
    assert (await call(CLICK)).success
    assert agent.session == 1 and servers.got(CLICK) == 2


async def test_a_call_checked_for_the_ended_server_is_not_run_on_the_next(toolkit, servers):
    """The server ends between the check of a call's numbers and its sending."""
    connection = toolkit.connection
    await _gives(connection, "first")
    connection.seen()
    await _server_ends(servers)
    refused = await _gives(connection, "checked before")
    assert refused.isError and refused.content[0].text == BEGAN_ANEW
    assert len(servers.started()) == 1 and servers.got("checked before") == 0
    connection.seen()
    assert not (await _gives(connection, "checked again")).isError


def test_only_the_librarys_own_connection_is_kept(servers):
    from computer_use_agent.connection import McpConnection

    other = SimpleNamespace(call=None)
    assert kept(other) is other
    connection = kept(McpConnection(servers.config()))
    assert isinstance(connection, DriverConnection) and kept(connection) is connection
    for code in ("driverEnded", "driverNotRestarted", "driverLeftBehind"):
        assert Message(f"failed.{code}")


def _beats(servers):
    path = servers.log.with_name(servers.log.name + ".beats")
    return path.stat().st_size if path.exists() else 0


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends the worker with its server (a job)")
@pytest.mark.parametrize("then", ["call", "reset", "close"])
async def test_a_busy_worker_left_by_the_ended_server_is_ended_and_an_opened_app_is_not(toolkit, servers, then):
    connection = toolkit.connection
    app = int((await _gives(connection, "open app")).content[0].text)
    await _gives(connection, "busy worker")
    try:
        await asyncio.sleep(0.5)
        await _server_ends(servers)
        before = _beats(servers)
        await asyncio.sleep(0.2)
        assert _beats(servers) > before  # it goes on without its server
        if then == "call":
            assert not (await _gives(connection, "second")).isError
        elif then == "reset":
            assert not (await connection.call(RESET_TOOL, {})).isError
        else:
            await connection.close()
        after = _beats(servers)
        await asyncio.sleep(0.3)
        assert _beats(servers) == after
        os.kill(app, 0)
    finally:
        os.kill(app, signal.SIGKILL)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends the worker with its server (a job)")
async def test_processes_that_cannot_be_told_apart_leave_the_old_worker_in_doubt(monkeypatch):
    monkeypatch.setattr(driver_leftovers, "_marked", lambda mark: {})
    assert not await driver_leftovers.gone("mark", clean=True)
