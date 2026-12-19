"""The run option `agent` (jiuwen or classic), end to end through the adapter's own files, and the bindings the
standard path places only for the jiuwen agent (std_bridge.port_driver_timeout, std_bridge.jiuwen_env). Runs against
this checkout's product tree (bridge/openskydive_bridge); no desktop, port or model."""
import ast
import asyncio
import os
import sys
import tempfile
import types
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "standard"), str(ROOT), str(ROOT / "transport"), str(ROOT.parents[1] / "bridge")]
import std_bridge  # noqa: E402
import std_common  # noqa: E402
import portable_session as ps  # noqa: E402
import acp_agent  # noqa: E402
from openskydive_bridge import agent_choice, jiuwen_agent, locate_model, run_log  # noqa: E402
from openskydive_bridge.jiuwen_agent import JiuwenAgent, ToolkitDesktop  # noqa: E402
from openskydive_bridge.real_agent import RealAgent  # noqa: E402


def run(coro):
    return asyncio.run(coro)


class Choice(unittest.TestCase):
    def test_the_two_names_are_the_products_own(self):
        """The adapter's two values are exactly what the product's agent_choice names, and select the same class."""
        self.assertEqual(set(ps.AGENTS), {agent_choice.CHOICE, agent_choice.CLASSIC})
        self.assertEqual(ps.AGENTS, acp_agent.AGENTS)
        self.assertIs(std_bridge.chosen_agent({"OPENSKYDIVE_AGENT": "jiuwen"}), JiuwenAgent)
        self.assertIs(std_bridge.chosen_agent({"OPENSKYDIVE_AGENT": "classic"}), RealAgent)

    def test_a_value_the_product_refuses_is_missing(self):
        with mock.patch("sys.stderr"):
            for value in ("v2", "jiwen", "real"):
                with self.subTest(value=value), self.assertRaises(std_common.Missing):
                    std_bridge.chosen_agent({"OPENSKYDIVE_AGENT": value})

    def test_the_session_hands_its_agent_to_the_bridge(self):
        with tempfile.TemporaryDirectory() as folder:
            for agent in ps.AGENTS:
                s = {"model": "m", "key": "k", "profile": "raw", "agent": agent, "base_url": "http://127.0.0.1:9/",
                     "pins": "pins.json", "home": folder}
                session = ps.PortableSession(s, {}, {"port_client": None, "desktop_code": None}, Path(folder),
                                             {"command": "true", "args": [], "env": {}, "cwd": None}, Path(folder))
                session._python = sys.executable
                self.assertEqual(session._bridge_env()["OPENSKYDIVE_AGENT"], agent)

    def test_the_bridge_gets_no_display(self):
        """The jiuwen agent's build reads the app in front through libX11 (foreground.front_reader), which the
        socket rule does not see; what keeps it off any display is that the bridge's environment names none."""
        with tempfile.TemporaryDirectory() as folder:
            s = {"model": "m", "key": "k", "profile": "raw", "agent": "jiuwen", "base_url": "http://127.0.0.1:9/",
                 "pins": "pins.json", "home": folder}
            session = ps.PortableSession(s, {}, {"port_client": None, "desktop_code": None}, Path(folder),
                                         {"command": "true", "args": [], "env": {}, "cwd": None}, Path(folder))
            session._python = sys.executable
            with mock.patch.dict(os.environ, {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}):
                env = session._bridge_env()
        self.assertFalse({"DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY"} & set(env))

    def test_the_session_refuses_an_agent_it_does_not_name(self):
        with tempfile.TemporaryDirectory() as folder:
            for agent in (None, "", "default"):
                s = {"model": "m", "key": "k", "profile": "raw", "agent": agent, "base_url": "http://127.0.0.1:9/",
                     "pins": "pins.json", "home": folder}
                session = ps.PortableSession(s, {}, {"port_client": None, "desktop_code": None}, Path(folder),
                                             {"command": "true", "args": [], "env": {}, "cwd": None}, Path(folder))
                with self.subTest(agent=agent), self.assertRaises(ps.SessionError) as caught:
                    run(session._open())
                self.assertEqual(caught.exception.failure, ps.Failure.CONFIG)

    def test_the_port_agent_keeps_the_jiuwen_agents_own_parts(self):
        """PortAgent over JiuwenAgent: its run, steering and _build are the jiuwen agent's; _model, _config and
        _refresh_apps are the placement's, which call the jiuwen agent's own through super()."""
        placed = std_bridge.port_agent(JiuwenAgent, {}, "anthropic", None)
        self.assertEqual(placed.__mro__[1:], JiuwenAgent.__mro__)
        for name in ("run", "steer", "_gated", "_rails"):
            self.assertIs(getattr(placed, name), getattr(JiuwenAgent, name), name)
        for name in ("_build", "_config", "_model", "_refresh_apps"):
            self.assertIn(name, vars(placed), name)


class DriverTimeout(unittest.TestCase):
    def test_the_product_reads_it_at_call_time(self):
        for method in ("act", "read"):
            self.assertIn(std_bridge.DRIVER_BOUND, getattr(ToolkitDesktop, method).__code__.co_names, method)
        self.assertIsInstance(jiuwen_agent.DRIVER_TIMEOUT, float)
        self.assertLess(jiuwen_agent.DRIVER_TIMEOUT, std_bridge.PORT_CALL_LIMIT)
        # Above the call limits and the reset the product waits for after a cut: its own cut note comes first.
        from openskydive_bridge import code_loop
        self.assertGreater(std_bridge.PORT_DRIVER_TIMEOUT, std_bridge.PORT_CALL_LIMIT + code_loop.RESET_WAIT)

    def test_bound_for_the_stack_only(self):
        shipped = jiuwen_agent.DRIVER_TIMEOUT
        with ExitStack() as stack:
            std_bridge.port_driver_timeout(jiuwen_agent, stack)
            self.assertEqual(jiuwen_agent.DRIVER_TIMEOUT, std_bridge.PORT_DRIVER_TIMEOUT)
        self.assertEqual(jiuwen_agent.DRIVER_TIMEOUT, shipped)

    def test_a_step_is_waited_for_past_the_shipped_bound_once_bound(self):
        """A run_plan step's driver call that takes longer than the (shrunk) shipped bound: cut without the binding,
        waited for with it."""
        class Output:
            success, data, error = True, {"content": "ok"}, None

        async def slow_call(name, inputs):
            await asyncio.sleep(0.2)
            return Output()

        async def yes(title, code, **options):
            return None

        desktop = ToolkitDesktop(types.SimpleNamespace(), yes, call=slow_call)
        with mock.patch.object(jiuwen_agent, "DRIVER_TIMEOUT", 0.05):
            with self.assertRaises(TimeoutError):
                run(desktop.act("Press", "computer.app(0).press_key('a')"))
            with ExitStack() as stack:
                std_bridge.port_driver_timeout(jiuwen_agent, stack)
                reply = run(desktop.act("Press", "computer.app(0).press_key('a')"))
        self.assertEqual((reply.ok, reply.text), (True, "ok"))

    def test_refused_if_the_product_changes(self):
        with mock.patch("sys.stderr"):
            for broken in (types.SimpleNamespace(ToolkitDesktop=ToolkitDesktop),
                           types.SimpleNamespace(DRIVER_TIMEOUT="120", ToolkitDesktop=ToolkitDesktop),
                           types.SimpleNamespace(DRIVER_TIMEOUT=True, ToolkitDesktop=ToolkitDesktop),
                           types.SimpleNamespace(DRIVER_TIMEOUT=120.0, ToolkitDesktop=type("D", (), {
                               "act": lambda self: None, "read": ToolkitDesktop.read}))):
                with self.subTest(broken=broken), ExitStack() as stack, self.assertRaises(std_common.Missing):
                    std_bridge.port_driver_timeout(broken, stack)


class JiuwenEnv(unittest.TestCase):
    def test_no_local_model_and_the_run_log_in_the_state(self):
        with tempfile.TemporaryDirectory() as state:
            env = std_bridge.jiuwen_env(state)
            self.assertEqual(set(env), {"OPENSKYDIVE_LOCATE", "OPENSKYDIVE_RUN_LOGS"})
            # The product's own readers of both settings.
            self.assertEqual(locate_model.SWITCH, std_bridge.LOCATE_SWITCH)
            self.assertIsInstance(locate_model.choose(env), locate_model.Unavailable)
            self.assertEqual(run_log.VARIABLE, std_bridge.RUN_LOGS)
            self.assertEqual(run_log.folder(env), Path(state) / "run-logs")


class ClassicUnchanged(unittest.TestCase):
    def test_the_jiuwen_bindings_are_placed_only_for_the_jiuwen_agent(self):
        """In std_bridge.run, port_driver_timeout and jiuwen_env are reached only under `if base is not RealAgent`."""
        tree = ast.parse(Path(std_bridge.__file__).read_text())
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run")
        guarded = [n for n in ast.walk(fn) if isinstance(n, ast.If)
                   and ast.unparse(n.test) == "base is not RealAgent"]
        self.assertEqual(len(guarded), 1)
        inside = {c.func.id if isinstance(c.func, ast.Name) else getattr(c.func, "attr", None)
                  for c in ast.walk(guarded[0]) if isinstance(c, ast.Call)}
        self.assertTrue({"port_driver_timeout", "jiuwen_env", "port_plan_parts"} <= inside)
        everywhere = [c for c in ast.walk(fn) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                      and c.func.id in ("port_driver_timeout", "jiuwen_env", "port_plan_parts")]
        self.assertEqual(len(everywhere), 3)
        imports = [n for n in ast.walk(fn) if isinstance(n, ast.ImportFrom)
                   and any(a.name in ("jiuwen_agent", "jiuwen_tools") for a in n.names)]
        self.assertTrue(imports)
        self.assertTrue(all(any(i is n for n in ast.walk(guarded[0])) for i in imports))


if __name__ == "__main__":
    unittest.main()
