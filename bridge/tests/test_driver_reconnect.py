"""The driver's server process ends while the bridge runs on: the next call starts a new one.

The computer-use library's connection is started once and does not notice that its server ended, so before this every
later call failed at once ("ClosedResourceError") until openSkydive was started again.

The real connection against a stand-in MCP server that touches no desktop; it writes down each call it gets. Needs the
computer-use agent (not installed in CI, which runs the bridge alone). Only processes started here are ended.
"""

import asyncio
import os
import signal
import sys
from types import SimpleNamespace

import pytest

from openskydive_bridge import driver_patches, jiuwen_agent, real_desktop
from openskydive_bridge.real_agent import RealAgent

pytest.importorskip("computer_use_agent.connection")

SERVER = r'''
import os, sys
import anyio
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

server = Server("ends")

def note(line):
    with open(sys.argv[1], "a", encoding="utf-8") as f:
        f.write(f"{os.getpid()} {line}\n")

@server.list_tools()
async def tools():
    schema = {"type": "object"}
    return [types.Tool(name=n, inputSchema=schema) for n in ("computer_use", "computer_use_reset")]

@server.call_tool()
async def call(name, arguments):
    code = arguments.get("code", name)
    note(code)
    if code == "end":
        os._exit(3)
    return [types.TextContent(type="text", text="done")]

async def main():
    note("started")
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())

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
        return [line.split(" ", 1) for line in self.log.read_text(encoding="utf-8").splitlines()]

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
    made.call = lambda name, inputs: made.connection.call(name, inputs)
    RealAgent({})._refresh_apps(made)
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
