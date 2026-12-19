"""The product's call limits on the standard path (std_bridge.port_call_limits): set to the port's longest call, read
by code_loop.limited at call time, refused loudly if upstream renames or stops reading them, and pause and stop
still cut. Runs against this checkout's product tree (bridge/openskydive_bridge). No desktop, port or model; one
test waits 16 s of real time."""
import asyncio
import sys
import types
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "standard"), str(ROOT), str(ROOT / "transport"), str(ROOT.parents[1] / "bridge")]
import std_bridge  # noqa: E402
import std_common  # noqa: E402
import std_standin  # noqa: E402
import portable_session as ps  # noqa: E402
from openskydive_bridge import code_loop  # noqa: E402

INPUT = 'computer.app(0).press_key("ctrl+o")'   # code_loop.may_send_input: True
READ = 'print(computer.read(view="both").text)'  # code_loop.may_send_input: False


def run(coro):
    return asyncio.run(coro)


def slow(seconds, value="done"):
    async def start():
        await asyncio.sleep(seconds)
        return value
    return start


class ProductContract(unittest.TestCase):
    """What the binding relies on in the product; any of these failing means upstream changed it."""

    def test_the_two_constants_exist_and_are_numbers(self):
        self.assertTrue(code_loop.may_send_input(INPUT))
        self.assertFalse(code_loop.may_send_input(READ))
        for name in std_bridge.CALL_LIMITS:
            value = getattr(code_loop, name)
            self.assertIsInstance(value, float, name)
            self.assertLess(value, std_bridge.PORT_CALL_LIMIT, name)

    def test_limited_reads_them_at_call_time(self):
        for name, code in (("INPUT_CALL_LIMIT", INPUT), ("READ_CALL_LIMIT", READ)):
            with self.subTest(name=name), mock.patch.object(code_loop, name, 0.05):
                cut = run(code_loop.limited(slow(2), code, None))
                self.assertIsInstance(cut, code_loop.Cut)
                self.assertIn("Stopped after 0.05 s", cut.note)


class Binding(unittest.TestCase):
    def test_the_value_is_two_stand_in_requests_plus_a_margin(self):
        """From the port client's own deadlines (its literal seconds, read from its source) and the stand-in's step
        wait: the first request (opening, info, step, info) plus one later request (info, step, info), plus 30 s."""
        import ast
        import port_client
        tree = next(n for n in ast.parse(Path(port_client.__file__).read_text()).body
                    if isinstance(n, ast.ClassDef) and n.name == "Port")

        def seconds(method):
            """The literal deadlines the method passes to _request, _deadline or call, in order."""
            fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == method)
            return [c.args[-1].value for c in ast.walk(fn) if isinstance(c, ast.Call)
                    and getattr(c.func, "attr", None) in ("_request", "_deadline", "call")
                    and c.args and isinstance(c.args[-1], ast.Constant)]
        opening = sum(seconds("_handshake"))           # initialize, the initialized notice, one tools/list page
        (info,) = seconds("info")
        step = ps.WAIT_SECONDS + std_standin.STEP_MARGIN   # the step's port deadline (std_standin.step)
        self.assertEqual((opening, info, step), (90, 30, 145))
        first, later = opening + info + step + info, info + step + info
        self.assertEqual(std_bridge.PORT_CALL_LIMIT, first + later + 30)
        self.assertGreater(std_bridge.PORT_CALL_LIMIT, ps.CALL_SECONDS)

    def test_both_limits_are_set_for_the_stack_only(self):
        shipped = {n: getattr(code_loop, n) for n in std_bridge.CALL_LIMITS}
        with ExitStack() as stack:
            std_bridge.port_call_limits(code_loop, stack)
            self.assertEqual({n: getattr(code_loop, n) for n in std_bridge.CALL_LIMITS},
                             dict.fromkeys(std_bridge.CALL_LIMITS, std_bridge.PORT_CALL_LIMIT))
        self.assertEqual({n: getattr(code_loop, n) for n in std_bridge.CALL_LIMITS}, shipped)

    def test_refused_if_a_constant_is_gone_or_not_read_at_call_time(self):
        for name in std_bridge.CALL_LIMITS:
            fake = types.ModuleType("code_loop")
            fake.limited, fake.INPUT_CALL_LIMIT, fake.READ_CALL_LIMIT = code_loop.limited, 15.0, 60.0
            delattr(fake, name)
            with self.subTest(gone=name), ExitStack() as stack, self.assertRaises(std_common.Missing):
                std_bridge.port_call_limits(fake, stack)
        fake = types.ModuleType("code_loop")
        fake.INPUT_CALL_LIMIT, fake.READ_CALL_LIMIT = 15.0, 60.0

        async def limited(start, code, held, *, limit=15.0, **_):  # a limit bound at definition, not read at call time
            return await start()
        fake.limited = limited
        with ExitStack() as stack, self.assertRaises(std_common.Missing):
            std_bridge.port_call_limits(fake, stack)
        fake.limited, fake.READ_CALL_LIMIT = code_loop.limited, "60"
        with ExitStack() as stack, self.assertRaises(std_common.Missing):
            std_bridge.port_call_limits(fake, stack)


class NoPlanSteps(unittest.TestCase):
    """The classic choice places the shipping RealAgent, whose calls are not run_plan steps (plan_step stays False).
    run_plan is the JiuwenAgent's own tool (jiuwen_agent.OWN_TOOLS); its bindings are in test_agent_option."""

    def test_the_classic_choice_places_real_agent_not_jiuwen_agent(self):
        import ast
        from openskydive_bridge.real_agent import RealAgent
        self.assertIs(std_bridge.chosen_agent({"OPENSKYDIVE_AGENT": "classic"}), RealAgent)
        tree = ast.parse(Path(std_bridge.__file__).read_text())
        run = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run")
        bases = [c.args[0].id for c in ast.walk(run) if isinstance(c, ast.Call)
                 and getattr(c.func, "id", None) == "port_agent" and isinstance(c.args[0], ast.Name)]
        self.assertEqual(bases, ["base"])  # std_bridge.chosen_agent's class
        # The shipping agent chooser is replaced by the placed agent (built on the class chosen_agent gave).
        patched = [c.args[1].value for c in ast.walk(run) if isinstance(c, ast.Call)
                   and getattr(c.func, "attr", None) == "object" and len(c.args) > 1
                   and isinstance(c.args[1], ast.Constant)]
        self.assertIn("_agent", patched)
        placed = std_bridge.port_agent(RealAgent, {}, "anthropic", None)
        self.assertIn(RealAgent, placed.__mro__)
        self.assertNotIn("JiuwenAgent", [c.__name__ for c in placed.__mro__])

    def test_real_agent_never_marks_a_call_as_a_plan_step(self):
        import ast
        from openskydive_bridge import real_agent
        tree = ast.parse(Path(real_agent.__file__).read_text())
        marked = [k for c in ast.walk(tree) if isinstance(c, ast.Call) for k in c.keywords
                  if k.arg == "plan_step" and not (isinstance(k.value, ast.Name) and k.value.id == "plan_step")]
        self.assertEqual(marked, [])  # it only passes its own parameter on, which defaults to False


class ThroughTheShippingAgent(unittest.TestCase):
    """RealAgent._limited_call, the path a computer_use call takes on the standard runtime, with the binding on."""

    def setUp(self):
        # openjiuwen is in the pinned runtime, not here: the one name _limited_call imports on a cut.
        schema = types.ModuleType("openjiuwen.core.foundation.tool.schema")

        class ToolOutput:
            def __init__(self, success, data, error):
                self.success, self.data, self.error = success, data, error
        schema.ToolOutput = ToolOutput
        names = ("openjiuwen", "openjiuwen.core", "openjiuwen.core.foundation", "openjiuwen.core.foundation.tool")
        saved = {n: sys.modules.get(n) for n in (*names, schema.__name__)}
        for n in names:
            sys.modules.setdefault(n, types.ModuleType(n))
        sys.modules[schema.__name__] = schema
        self.addCleanup(lambda: [sys.modules.pop(n, None) if v is None else sys.modules.__setitem__(n, v)
                                 for n, v in saved.items()])
        from openskydive_bridge.real_agent import RealAgent
        self.agent = RealAgent.__new__(RealAgent)
        self.agent._offers_watch, self.agent._authorize = False, None
        self.resets = []
        stack = ExitStack()
        self.addCleanup(stack.close)
        std_bridge.port_call_limits(code_loop, stack)

    def reset(self):
        async def reset():
            self.resets.append(1)
            return types.SimpleNamespace(isError=False)
        return reset

    def call(self, start, held=None):
        async def through(name, inputs):
            return await start()
        self.agent._authorize = types.SimpleNamespace(held=held) if held else None
        return run(self.agent._limited_call(through, "computer_use", {"code": INPUT}, self.reset()))

    def test_an_input_call_past_15_s_is_not_cut(self):
        self.assertEqual(self.call(slow(16.0)), "done")
        self.assertEqual(self.resets, [])

    def test_pause_and_stop_still_cut(self):
        for word, note in (("pause", "the user paused the task"), ("stop", code_loop.STOPPED_NOTE)):
            async def held(word=word):
                await asyncio.sleep(0.1)
                return word
            with self.subTest(word=word):
                out = self.call(slow(30.0), held)
                self.assertFalse(out.success)
                self.assertIn(note, out.error)
        self.assertEqual(len(self.resets), 2)  # each cut call's worker was reset, as shipped


if __name__ == "__main__":
    unittest.main()
