"""The shipping app-list refresher as the standard bridge places it, on the real RealAgent and Refresher.

A standard session's driver is new for its one task, so the listing before the first call (one port step outside
the agent's program) is dropped; the listing after a call that meets a restarted app is kept. No model or desktop."""
import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
REPO = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(HERE), str(REPO / "bridge")]
import std_bridge  # noqa: E402
from openskydive_bridge import restart  # noqa: E402
from openskydive_bridge.real_agent import RealAgent  # noqa: E402


class Toolkit:
    """The toolkit's call and its driver connection, counting what reaches the connection (one port step each)."""

    def __init__(self, restarted=False):
        self.sent, self.restarted = [], restarted
        self.connection = SimpleNamespace(call=self.connect)

    async def connect(self, name, inputs):
        self.sent.append(inputs.get("code"))
        return SimpleNamespace(isError=False)

    async def call(self, name, inputs):
        await self.connection.call(name, inputs)
        text = "target process exited or changed" if self.restarted else "ok"
        return SimpleNamespace(success=not self.restarted, error=None, data={"content": text})


class Journal:
    def attach(self, toolkit):
        pass


class Authorizer:
    async def may_look(self, code):
        return None


def placed(benchmark=True):
    """A RealAgent with its refresher placed by the shipping code alone, or through the standard bridge's agent."""
    toolkit = Toolkit()
    base = RealAgent
    cls = std_bridge.port_agent(base, {"model": "m", "base_url": "http://127.0.0.1:1/x", "state": "/tmp/s",
                                       "standin": "/tmp/x.py", "pins": "/tmp/p.json", "steps": 2},
                                "anthropic", Journal()) if benchmark else base
    agent = cls({})
    agent._authorize = Authorizer()
    agent._refresh_apps(toolkit)
    return agent, toolkit


class PretaskListing(unittest.TestCase):
    def test_shipped_the_first_call_lists_the_apps_first(self):
        agent, toolkit = placed(benchmark=False)
        agent._refresher.started()
        asyncio.run(agent._refresher.before_call())
        self.assertEqual(toolkit.sent, [restart.LIST_APPS])      # one extra SDK call: one port step

    def test_in_the_standard_bridge_the_first_call_spends_nothing_extra(self):
        agent, toolkit = placed()
        agent._refresher.started()
        asyncio.run(agent._refresher.before_call())
        self.assertEqual(toolkit.sent, [])

    def test_the_listing_after_a_restarted_app_is_kept(self):
        agent, toolkit = placed()
        toolkit.restarted = True
        output = asyncio.run(agent._refresher.call("computer_use", {"code": "computer.app('Notes').read()"}))
        self.assertEqual(toolkit.sent, ["computer.app('Notes').read()", restart.LIST_APPS])
        self.assertIn("listed the apps once", output.data["content"])

    def test_another_refresher_version_is_refused(self):
        with patch.dict(std_bridge.REVIEWED, {"restart.py": "0" * 64}), self.assertRaises(std_bridge.Missing):
            placed()

    def test_a_refresher_of_another_type_is_refused(self):
        with self.assertRaises(std_bridge.Missing):
            std_bridge.no_pretask_listing(restart, SimpleNamespace(before_call=None))

    def test_a_later_task_on_the_same_refresher_lists_as_shipped(self):
        agent, toolkit = placed()
        agent._refresher.started()
        asyncio.run(agent._refresher.before_call())
        agent._refresher.started()                 # a second task (the standard session refuses one; shipped if it came)
        asyncio.run(agent._refresher.before_call())
        self.assertEqual(toolkit.sent, [restart.LIST_APPS])

    def test_the_digest_is_checked_before_anything_is_placed(self):
        toolkit = Toolkit()
        cls = std_bridge.port_agent(RealAgent, {"model": "m", "base_url": "http://127.0.0.1:1/x", "state": "/tmp/s",
                                                "standin": "/tmp/x.py", "pins": "/tmp/p.json", "steps": 2},
                                    "anthropic", Journal())
        agent = cls({})
        before = toolkit.call
        with patch.dict(std_bridge.REVIEWED, {"restart.py": "0" * 64}), self.assertRaises(std_bridge.Missing):
            agent._refresh_apps(toolkit)
        self.assertIsNone(agent._refresher)        # no shipped Refresher was placed
        self.assertEqual(toolkit.call, before)


if __name__ == "__main__":
    unittest.main()
