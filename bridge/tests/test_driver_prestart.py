"""The bridge starts the driver with COMPUTER_USE_PRESTART_WORKER (scripts/computer-use-patches/0008, 0015): after
each reset the driver starts the next clean worker, so the next task's first call does not wait for one."""

import dataclasses
import sys

import pytest

from openskydive_bridge.real_agent import PRESTART, with_prestart

HERE = "worker" if sys.platform == "win32" else "1"


@dataclasses.dataclass(frozen=True)
class Mcp:
    command: str
    env: dict = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class Config:
    allow_global_input: bool = True
    mcp: Mcp | None = None

    def mcp_config(self):
        return self.mcp or Mcp("python", {"COMPUTER_USE_X": "1"})


def test_the_switch_goes_into_the_drivers_launch_environment_and_keeps_the_rest():
    changed = with_prestart(Config(allow_global_input=False), {})
    assert changed.mcp == Mcp("python", {"COMPUTER_USE_X": "1", PRESTART: HERE})
    assert changed.allow_global_input is False


@pytest.mark.parametrize("value", ["0", "1", "worker", ""])
def test_a_value_set_where_the_bridge_starts_wins(value):
    config = Config()
    assert with_prestart(config, {PRESTART: value}) is config  # the driver inherits it as it is


@pytest.mark.parametrize("agent", ["RealAgent", "JiuwenAgent"])
def test_both_agents_launch_the_driver_with_the_switch_on(agent, monkeypatch):
    pytest.importorskip("computer_use_agent")
    from openskydive_bridge import jiuwen_agent, real_agent

    monkeypatch.setattr(jiuwen_agent, "area_possible", lambda env: False)
    cls = getattr(real_agent if agent == "RealAgent" else jiuwen_agent, agent)
    assert cls({})._config().mcp_config().env.get(PRESTART) == HERE
    assert cls({PRESTART: "0"})._config().mcp_config().env.get(PRESTART) is None


def test_on_windows_only_the_python_worker_starts_early_never_the_native_driver():
    """"1" starts the worker's native driver at the reset too, before the session sets its input guard (it is set
    around each call). "worker" starts the Python worker only; the native driver waits for the call and its guard.
    A driver without patch 0015 knows only "1", and starts nothing early for "worker"."""
    changed = with_prestart(Config(), {}, platform="win32")
    assert changed.mcp == Mcp("python", {"COMPUTER_USE_X": "1", PRESTART: "worker"})


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_elsewhere_the_native_connection_starts_early_too(platform):
    assert with_prestart(Config(), {}, platform=platform).mcp.env[PRESTART] == "1"
