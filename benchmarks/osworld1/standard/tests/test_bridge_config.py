"""The shipping agent's configuration as the standard bridge places it: the iteration ceiling for a step budget."""
import sys
import unittest
from dataclasses import dataclass, field, replace
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(HERE), str(REPO / "bridge")]
import std_bridge  # noqa: E402


@dataclass(frozen=True)
class Mcp:
    command: str = "python3"
    args: tuple = ("-m", "computer_use_mcp")
    cwd: str = ""
    env: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Config:
    max_iterations: int = 40
    check_desktop: bool = True
    mcp: Mcp = field(default_factory=Mcp)

    def mcp_config(self):
        return self.mcp


class Base:
    configured = Config()

    def _config(self):
        return self.configured


def placed(steps, configured=40):
    Base.configured = Config(max_iterations=configured)
    cfg = {"steps": steps, "state": "/tmp/s", "standin": "/tmp/standin.py", "pins": "/tmp/pins.json",
           "model": "m", "base_url": "http://127.0.0.1:1/x"}
    return std_bridge.port_agent(Base, cfg, "anthropic", calls=None)()._config()


class IterationCeiling(unittest.TestCase):
    def test_the_shipping_iteration_ceiling_is_kept_whatever_the_step_budget(self):
        for steps in (1, 2, 8, 100):
            self.assertEqual(placed(steps).max_iterations, 40, steps)
        self.assertEqual(placed(2, configured=7).max_iterations, 7)

    def test_read_click_read_then_answer_fits_two_steps(self):
        # Four model calls: a read and a click (the two steps), a read answered after the budget (no step), then
        # the answer. openJiuwen's ReAct loop makes one model call per iteration (react_agent.py:3229-3266).
        self.assertGreaterEqual(placed(2).max_iterations, 4)

    def test_the_rest_of_the_placement_is_unchanged(self):
        config = placed(2)
        self.assertFalse(config.check_desktop)
        self.assertEqual(config.mcp.args[1], "/tmp/standin.py")


class StepBudget(unittest.TestCase):
    def test_the_task_text_carries_the_ports_initial_budget_and_its_accounting(self):
        got = std_bridge.with_step_budget("Click the button.", 8)
        self.assertEqual(got, "Click the button.\n\nThe desktop allows 8 steps in all for this task. Each computer_use "
                              "or computer_use_reset call takes one step, whether it reads the screen or acts.")
        self.assertIn("allows 2 steps", std_bridge.with_step_budget("x", 2))

    def test_the_jiuwen_agent_hears_how_run_plan_counts(self):
        classic = std_bridge.with_step_budget("Click the button.", 8)
        self.assertEqual(std_bridge.with_step_budget("Click the button.", 8, plan=False), classic)
        self.assertEqual(std_bridge.with_step_budget("Click the button.", 8, plan=True),
                         classic + " A run_plan call takes one step for each of its steps that runs and one for each "
                                   "read of the app it makes, its checks included.")

    def test_every_profile_with_either_agent(self):
        """The hello for each profile and agent: the profile's task text, the budget, and on the jiuwen agent the
        run_plan sentence; the system prompt's suffix is the same for both agents (guest_profile.system_suffix)."""
        import guest_profile
        for profile in ("raw", "assisted-v1", "assisted-v2"):
            text = guest_profile.task_text(profile, "Click the button.")
            classic = std_bridge.with_step_budget(text, 8)
            jiuwen = std_bridge.with_step_budget(text, 8, plan=True)
            with self.subTest(profile=profile):
                self.assertTrue(classic.startswith(text + "\n\nThe desktop allows 8 steps"))
                self.assertEqual(jiuwen, classic + std_bridge.PLAN_BUDGET)
                self.assertEqual(guest_profile.system_suffix(profile), guest_profile.TERMINAL_PROTOCOL)

    def test_no_budget_no_text(self):
        for bad in (0, -1, True, "8", None):
            with self.assertRaises(std_bridge.Missing):
                std_bridge.with_step_budget("x", bad)

    def test_the_bridge_sends_it_in_the_hello_for_every_profile(self):
        import ast, inspect
        src = inspect.getsource(std_bridge.run)
        tree = ast.parse(src)
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "with_step_budget"]
        self.assertEqual(len(calls), 1)
        self.assertIn("cfg['steps']", ast.unparse(calls[0]))
        self.assertIn("task_text", ast.unparse(calls[0]))           # after either profile's text, raw or assisted
        self.assertIn("plan=plan", ast.unparse(calls[0]))           # the product's own choice of agent (chosen)


if __name__ == "__main__":
    unittest.main()
