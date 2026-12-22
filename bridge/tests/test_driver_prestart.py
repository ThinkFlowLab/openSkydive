"""The bridge starts the driver with COMPUTER_USE_PRESTART_WORKER=1 (scripts/computer-use-patches/0008): after each
reset the driver starts the next clean worker, so the next task's first call does not wait for one."""

import dataclasses

import pytest

from openskydive_bridge.real_agent import PRESTART, with_prestart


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
    assert changed.mcp == Mcp("python", {"COMPUTER_USE_X": "1", PRESTART: "1"})
    assert changed.allow_global_input is False


@pytest.mark.parametrize("value", ["0", "1", ""])
def test_a_value_set_where_the_bridge_starts_wins(value):
    config = Config()
    assert with_prestart(config, {PRESTART: value}) is config  # the driver inherits it as it is


@pytest.mark.parametrize("agent", ["RealAgent", "JiuwenAgent"])
def test_both_agents_launch_the_driver_with_the_switch_on(agent, monkeypatch):
    pytest.importorskip("computer_use_agent")
    from openskydive_bridge import jiuwen_agent, real_agent

    monkeypatch.setattr(jiuwen_agent, "area_possible", lambda env: False)
    cls = getattr(real_agent if agent == "RealAgent" else jiuwen_agent, agent)
    assert cls({})._config().mcp_config().env.get(PRESTART) == "1"
    assert cls({PRESTART: "0"})._config().mcp_config().env.get(PRESTART) is None


def test_not_on_windows_where_the_worker_would_start_before_the_input_guard():
    config = Config()
    assert with_prestart(config, {}, platform="win32") is config
    assert with_prestart(config, {}, platform="linux").mcp.env[PRESTART] == "1"
