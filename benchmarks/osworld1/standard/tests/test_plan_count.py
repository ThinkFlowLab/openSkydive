"""The stand-in's step count and run_plan (std_bridge.port_plan_parts, jiuwen agent only): run_plan's own reads, acts
and pictures get the desktop's reply without the stand-in's trailing "Desktop steps left: N" block, so the product's
own plan checks compare the app's trees only, and the run_plan result ends with the last count. Runs the product's
PlanRun on the product's own test Calculator (bridge/tests/test_plan_runner.py), with each reply in the stand-in's
shape; no desktop, port or model."""
import asyncio
import importlib
import importlib.util
import sys
import types
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT.parents[1] / "bridge"
sys.path[:0] = [str(ROOT / "standard"), str(ROOT), str(ROOT / "transport"), str(BRIDGE)]
import std_bridge  # noqa: E402
import std_common  # noqa: E402
import std_standin  # noqa: E402
from openskydive_bridge import jiuwen_agent  # noqa: E402
from openskydive_bridge.plan_runner import PlanRun, Reply  # noqa: E402


def product_tests():
    """The product's own plan_runner tests as a package of another name (pytest is only stood in for)."""
    sys.modules.setdefault("pytest", mock.MagicMock())
    spec = importlib.util.spec_from_file_location("product_tests", BRIDGE / "tests" / "__init__.py",
                                                  submodule_search_locations=[str(BRIDGE / "tests")])
    package = importlib.util.module_from_spec(spec)
    sys.modules["product_tests"] = package
    spec.loader.exec_module(package)
    return importlib.import_module("product_tests.test_plan_runner")


T = product_tests()


def run(coro):
    return asyncio.run(coro)


async def instant(seconds):
    await asyncio.sleep(0)


class PortApp:
    """The Calculator behind the port: each reply as the stand-in gives it, one step spent per call, the count last."""

    def __init__(self, left=1000, **kw):  # a check polls until its deadline: one step per read
        self.app, self.left = T.Calculator(**kw), left

    def block(self):
        self.left -= 1
        return types.SimpleNamespace(type="text", text=std_standin.STEPS_LEFT.format(left=self.left))  # as mcp's TextContent

    async def connection_call(self, name, arguments):           # a read: an MCP result
        reply = await self.app.read(arguments["code"])
        return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=reply.text), self.block()],
                                     isError=not reply.ok)

    async def toolkit_call(self, name, inputs):                  # an act: the toolkit's ToolOutput, text joined
        reply = await self.app.act(inputs["title"], inputs["code"])
        text = reply.text + "\n" + self.block().text
        return types.SimpleNamespace(success=reply.ok, data={"content": text}, error=None)


async def yes(title, code, **options):
    return None


def desktop(port, cls):
    toolkit = types.SimpleNamespace(connection=types.SimpleNamespace(call=port.connection_call))
    return cls(toolkit, yes, call=port.toolkit_call)


def placed():
    """The jiuwen agent's run_plan parts as the bridge places them, with a stand-in RunPlanTool (openJiuwen's Tool is
    not here): it runs the product's PlanRun on the desktop it is given and answers in the tool's own shape."""
    class RunPlanTool:
        def __init__(self, desktop):
            self.desktop = desktop

        async def invoke(self, inputs, **kwargs):
            outcome = await PlanRun(self.desktop, sleep=instant,
                                    timeouts={"tree_text": 0.05, "screen_change": 0.05, "none": 0})(inputs)
            return types.SimpleNamespace(success=outcome.complete, data={"content": outcome.text},
                                         error=None if outcome.complete else outcome.text)

    tools = types.SimpleNamespace(RunPlanTool=RunPlanTool)
    counts, stack = std_bridge.StepCount(), ExitStack()
    with mock.patch("sys.stderr"):
        std_bridge.port_plan_parts(jiuwen_agent, tools, stack, counts)
    return stack, jiuwen_agent.ToolkitDesktop, tools.RunPlanTool, counts


def stuck_press(expect):
    return T.plan({"kind": "click", "title": "Press 7", "element": 9, "label": "7", "expect": expect})


class ChecksSeeTheAppOnly(unittest.TestCase):
    def test_the_failure_without_the_binding(self):
        """The defect the binding removes: with the count in each tree, a press that did nothing passes its check."""
        port = PortApp(stuck=True)
        out = run(PlanRun(desktop(port, jiuwen_agent.ToolkitDesktop), sleep=instant,
                          timeouts={"screen_change": 0.05, "tree_text": 0.05, "none": 0})(
            stuck_press({"kind": "screen_change"})))
        self.assertTrue(out.complete)

    def test_a_press_that_did_nothing_fails_its_checks_as_on_the_desktop(self):
        for expect in ({"kind": "screen_change"}, {"kind": "tree_text", "text": "27"}):
            with self.subTest(expect=expect):
                stack, Desktop, Tool, counts = placed()
                with stack:
                    port = PortApp(stuck=True)
                    out = run(Tool(desktop(port, Desktop)).invoke(stuck_press(expect)))
                self.assertFalse(out.success, out.data["content"])
                self.assertIn("the check failed", out.data["content"])
                self.assertNotIn("Desktop steps left", out.data["content"].rsplit("\n\n", 1)[0])

    def test_a_press_that_works_still_passes_and_the_count_ends_the_result(self):
        stack, Desktop, Tool, counts = placed()
        with stack:
            port = PortApp(left=30)
            out = run(Tool(desktop(port, Desktop)).invoke(T.plan(T.press(9, "7", "7"), T.press(10, "8", "78"))))
        self.assertTrue(out.success, out.data["content"])
        self.assertEqual(port.left, 24)  # tree, listing, then each press and its check: 6 port steps
        self.assertTrue(out.data["content"].endswith("\n\nDesktop steps left: 24"), out.data["content"][-200:])
        self.assertEqual(out.data["content"].count("Desktop steps left"), 1)

    def test_the_count_note_is_the_stand_ins_own_words(self):
        self.assertEqual(std_bridge.STEPS_LEFT_NOTE, std_standin.STEPS_LEFT)
        self.assertTrue(std_bridge.STEPS_LEFT_LINE.fullmatch(std_standin.STEPS_LEFT.format(left=7)))

    def test_bound_for_the_stack_only(self):
        shipped = jiuwen_agent.ToolkitDesktop, jiuwen_agent.DeliveredFrames
        stack, Desktop, _, _ = placed()
        with stack:
            self.assertIsNot(jiuwen_agent.ToolkitDesktop, shipped[0])
            self.assertTrue(issubclass(jiuwen_agent.DeliveredFrames, shipped[1]))
        self.assertEqual((jiuwen_agent.ToolkitDesktop, jiuwen_agent.DeliveredFrames), shipped)


class OnlyTheCount(unittest.TestCase):
    def test_other_blocks_and_texts_are_left_as_they_are(self):
        counts = std_bridge.StepCount()
        for content in ([], [{"type": "text", "text": "Desktop steps left: 3 and more"}],
                        [{"type": "image", "data": "x"}], [{"type": "text", "text": "Desktop steps left: 3"},
                                                           {"type": "text", "text": "tree"}]):
            result = types.SimpleNamespace(content=list(content))
            self.assertIs(std_bridge.without_count(result, counts), result)
        self.assertIsNone(counts.left)
        self.assertEqual(std_bridge.text_without_count("a\nDesktop steps left: x", counts), "a\nDesktop steps left: x")
        self.assertEqual(std_bridge.text_without_count("a\nDesktop steps left: 5", counts), "a")
        self.assertEqual(counts.left, 5)

    def test_frames_get_the_reply_without_the_count(self):
        counts = std_bridge.StepCount()

        async def call(name, arguments):
            return types.SimpleNamespace(content=[{"type": "image", "data": ""}, {"type": "text", "text": "Desktop steps left: 9"}])
        got = run(std_bridge.counted_call(call, counts)("computer_use", {}))
        self.assertEqual((got.content, counts.left), ([{"type": "image", "data": ""}], 9))

    def test_the_build_is_read_by_its_instructions(self):
        """Each way a build could reach a part other than the one placed is refused, one part at a time; the
        product's own build is accepted."""
        self.assertTrue(std_bridge.builds_plan_parts(jiuwen_agent.JiuwenAgent._build))

        def no_plan_tool(self):
            return ToolkitDesktop(), DeliveredFrames()

        def local_desktop(self):
            from openskydive_bridge.jiuwen_agent import ToolkitDesktop  # noqa: F811 - a local import, not the global
            from openskydive_bridge.jiuwen_tools import RunPlanTool
            return ToolkitDesktop(), DeliveredFrames(), RunPlanTool()

        def local_frames(self):
            from openskydive_bridge.window_frames import DeliveredFrames  # noqa: F811
            from openskydive_bridge.jiuwen_tools import RunPlanTool
            return ToolkitDesktop(), DeliveredFrames(), RunPlanTool()

        def tool_elsewhere(self):
            from openskydive_bridge.helpers import RunPlanTool
            return ToolkitDesktop(), DeliveredFrames(), RunPlanTool()

        def only_named(self):
            return self.ToolkitDesktop, self.DeliveredFrames, self.RunPlanTool    # attributes, not the globals

        def the_product_shape(self):
            from openskydive_bridge.jiuwen_tools import RunPlanTool
            return ToolkitDesktop(), DeliveredFrames(), RunPlanTool()

        ToolkitDesktop = DeliveredFrames = None  # noqa: F841 - only their names matter to the functions above
        for build in (no_plan_tool, local_desktop, local_frames, tool_elsewhere, only_named, None, 3):
            with self.subTest(build=getattr(build, "__name__", build)):
                self.assertFalse(std_bridge.builds_plan_parts(build))
        self.assertFalse(std_bridge.builds_plan_parts(the_product_shape))  # closure variables, not module globals

    def test_refused_if_the_build_no_longer_reads_the_names_placed(self):
        class Agent:
            def _build(self):
                return None
        parts = {"ToolkitDesktop": jiuwen_agent.ToolkitDesktop, "DeliveredFrames": jiuwen_agent.DeliveredFrames}
        tools = types.SimpleNamespace(RunPlanTool=type("T", (), {"invoke": lambda self: None}))
        moved = types.SimpleNamespace(**parts, JiuwenAgent=Agent)
        imported = types.SimpleNamespace(**parts, JiuwenAgent=jiuwen_agent.JiuwenAgent, RunPlanTool=tools.RunPlanTool)
        with mock.patch("sys.stderr"):
            for agent in (moved, imported):
                with self.subTest(agent=agent), ExitStack() as stack, self.assertRaises(std_common.Missing):
                    std_bridge.port_plan_parts(agent, tools, stack, std_bridge.StepCount())

    def test_refused_if_the_product_changes(self):
        tools = types.SimpleNamespace(RunPlanTool=type("T", (), {"invoke": lambda self: None}))
        with mock.patch("sys.stderr"):
            for agent, tool in ((types.SimpleNamespace(ToolkitDesktop=jiuwen_agent.ToolkitDesktop), tools),
                                (jiuwen_agent, types.SimpleNamespace()),
                                (types.SimpleNamespace(ToolkitDesktop=type("D", (), {"act": None, "read": lambda s: 0}),
                                                       DeliveredFrames=jiuwen_agent.DeliveredFrames), tools)):
                with self.subTest(agent=agent), ExitStack() as stack, self.assertRaises(std_common.Missing):
                    std_bridge.port_plan_parts(agent, tool, stack, std_bridge.StepCount())


if __name__ == "__main__":
    unittest.main()
