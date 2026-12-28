"""One chord on the person's keyboard, for one call: only Instant's own step names it (driver patch 0063).

It is a word of the bridge's beside the call. These tests try to say it from where others write: a model's tool call, a
plan's step, another agent's step and the MCP server's tools.
"""

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from openskydive_bridge import driver_patches
from openskydive_bridge.driver import Driving
from openskydive_bridge.plan_steps import InvalidStep, read_step
from openskydive_bridge.protocol import Command
from openskydive_bridge.real_desktop import ComputerUseDesktop
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.session import Session

CODE = 'computer.app("Google Chrome").press_key("ctrl+w", window=1)'
NAMES = ("real_keys", "_real_keys", "realKeys", "computer-use-real-keys", "_meta", "meta", "_front_keys", "front_keys")


def value_of(name):
    return {"computer-use-real-keys": "ctrl+w"} if "meta" in name else "ctrl+w"


@pytest.mark.driver_patches
@pytest.mark.parametrize("platform, revision, offered", [
    ("win32", None, False), ("win32", 0, False), ("win32", 1, True), ("darwin", 1, False), ("linux", 1, False)])
def test_only_a_windows_driver_with_the_patch_s_file_is_told(tmp_path, monkeypatch, platform, revision, offered):
    (tmp_path / "session").mkdir()
    if revision is not None:
        (tmp_path / "session" / "real_keys.py").write_text(f'"""x"""\nREVISION = {revision}\n')
    monkeypatch.setattr(driver_patches, "_find", lambda name: SimpleNamespace(submodule_search_locations=[tmp_path]))
    monkeypatch.setattr(driver_patches.sys, "platform", platform)
    assert driver_patches.offers_real_keys() is offered
    assert driver_patches.offers_front_keys() is False  # that came with patch 0069, revision 2
    if revision is not None:
        (tmp_path / "session" / "real_keys.py").write_text('"""x"""\nREVISION = 2\n')
        assert driver_patches.offers_front_keys() is (platform == "win32")


async def test_the_desktop_gives_the_chord_with_that_call_only():
    """Beside the tool's arguments, where nothing that a model or another agent writes gets to."""
    sent = []

    class Connection:
        async def call(self, name, arguments, **allowed):
            sent.append((name, arguments, allowed))
            return SimpleNamespace(model_dump=lambda **_: {"content": [], "isError": False})

    desktop = ComputerUseDesktop()
    desktop._connection = Connection()
    await desktop.call("Next tab", CODE, real_keys="ctrl+w")
    await desktop.call("Next tab", CODE)
    arguments = {"title": "Next tab", "code": CODE}
    assert sent == [("computer_use", arguments, {"real_keys": "ctrl+w"}), ("computer_use", arguments, {})]


@pytest.mark.parametrize("offered", (True, False))
async def test_the_desktop_says_which_call_may_press_an_app_s_keys(monkeypatch, offered):
    sent = []

    class Connection:
        async def call(self, name, arguments):
            sent.append(arguments)
            return SimpleNamespace(model_dump=lambda **_: {"content": [], "isError": False})

    monkeypatch.setattr(driver_patches, "offers_front_keys", lambda: offered)
    desktop = ComputerUseDesktop()
    desktop._connection = Connection()
    await desktop.call("Close", CODE, front_keys=True)
    await desktop.call("Close", CODE)
    arguments = {"title": "Close", "code": CODE}
    assert sent == [{**arguments, "_front_keys": True} if offered else arguments, arguments]


class Yes:
    """Allows every step, and says whether its keys may be pressed on the keyboard for an app in front."""

    def __init__(self, front):
        self.front = front

    async def __call__(self, title, code, **options):
        return None

    def front_keys(self, code):
        return self.front


@pytest.mark.parametrize("front", (True, False, {"chord": "ctrl+w", "window": "17:33"}))
async def test_a_step_run_without_a_model_says_it_when_its_mode_allows_it(front):
    from openskydive_bridge.code_loop import Worker
    from openskydive_bridge.driver import run_step

    desktop = Desktop()
    await run_step(desktop, Worker(), "Close", CODE, lambda kind, data: None, Yes(front))
    assert desktop.calls == [("Close", CODE, {"front_keys": front} if front else {})]


async def test_the_demo_s_desktop_takes_the_word():
    from openskydive_bridge.code_loop import Worker
    from openskydive_bridge.driver import run_step
    from openskydive_bridge.fake_agent import DemoDesktop

    said = []
    await run_step(DemoDesktop(), Worker(), "Close", CODE, lambda kind, data: said.append((kind, repr(data))), Yes(True))
    assert any(kind == "tool_result" and "nothing was clicked" in data for kind, data in said)


@pytest.mark.parametrize("kind", ("jiuwen", "classic"))
@pytest.mark.parametrize("front", (True, False, {"chord": "ctrl+w", "window": "17:33"}))
async def test_a_model_s_step_says_it_when_its_mode_allows_it(monkeypatch, kind, front):
    """Not when the model writes it: that word is dropped."""
    pytest.importorskip("openjiuwen")
    from .test_call_target_check import Desk, agent_with_rail

    sent = []

    class Recorded(Desk):
        async def dispatch(self, tool, inputs):
            sent.append(dict(inputs))
            return SimpleNamespace(success=True, data={"content": "ok"}, error=None)

    monkeypatch.setattr(driver_patches, "offers_element_baseline", lambda: False)
    monkeypatch.setattr(driver_patches, "offers_front_keys", lambda: True)
    agent, _ = agent_with_rail(kind, Recorded(), monkeypatch)
    agent._authorize = Yes(front)
    arguments = {"title": "Close", "code": CODE}
    await agent._toolkit.call("computer_use", {**arguments, "_front_keys": True})
    assert sent == [{**arguments, "_front_keys": front} if front else arguments]


class Desktop:
    def __init__(self):
        self.calls = []

    def turn(self):
        return nullcontext()

    async def call(self, title, code, **allowed):
        self.calls.append((title, code, allowed))
        return {"content": [], "isError": False}

    async def close(self):
        pass


@pytest.mark.parametrize("name", NAMES)
async def test_another_agent_s_step_cannot_say_it(name):
    desktop, answers = Desktop(), []
    session = Session(SimpleNamespace(), lambda _: None, confirm=False, driving=Driving(desktop, answers.append), scope=EveryApp())
    await session.handle(Command("drive", {"task": "t", "text": "tidy up", "mode": "act"}))
    step = {"task": "t", "id": "1", "title": "Look", "code": 'computer.app("Google Chrome").read()', name: value_of(name)}
    await session.handle(Command("step", step))
    async with asyncio.timeout(3):
        while not answers:
            await asyncio.sleep(0.01)
    assert desktop.calls == [("Look", step["code"], {})]
    await session.close()


@pytest.mark.parametrize("name", NAMES)
async def test_the_mcp_server_s_tools_cannot_say_it(name):
    pytest.importorskip("mcp")
    from .fake_app import FakeApp, until
    from .test_mcp_server import driving

    async with FakeApp() as app:
        server, _ = await driving(app)
        acting = asyncio.create_task(server.call_tool("act", {"title": "Close", "code": CODE, name: value_of(name)}))
        try:
            await until(lambda: app.steps() or acting.done())
            for step in app.steps():
                assert "real" not in repr(step).replace(CODE, ""), step
                await app.answer_step(step[0])
        finally:
            acting.cancel()
            await asyncio.gather(acting, return_exceptions=True)


@pytest.mark.parametrize("kind", ("jiuwen", "classic"))
@pytest.mark.parametrize("name", NAMES)
async def test_a_model_s_tool_call_cannot_say_it(monkeypatch, kind, name):
    """What it adds stays an argument of the tool, which the driver's schema does not take."""
    pytest.importorskip("openjiuwen")
    from .test_call_target_check import Desk, agent_with_rail

    sent = []

    class Recorded(Desk):
        async def dispatch(self, tool, inputs, **allowed):
            sent.append((dict(inputs), allowed))
            return SimpleNamespace(success=True, data={"content": "ok"}, error=None)

    monkeypatch.setattr(driver_patches, "offers_element_baseline", lambda: False)
    agent, _ = agent_with_rail(kind, Recorded(), monkeypatch)

    async def authorize(title, code, **options):
        return None

    agent._authorize = authorize
    await agent._toolkit.call("computer_use", {"title": "Close", "code": CODE, name: value_of(name)})
    assert len(sent) == 1 and sent[0][1] == {}


@pytest.mark.parametrize("name", NAMES)
def test_a_plan_s_step_cannot_say_it(name):
    with pytest.raises(InvalidStep, match="unknown fields.*" + name):
        read_step({"kind": "key", "key": "ctrl+w", "title": "Close", name: value_of(name)}, None)
