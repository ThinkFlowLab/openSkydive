"""The driver names other apps that newly show a window (patch 0033) only where the model may know of them."""

import pytest

from openskydive_bridge import __main__ as bridge_main

SWITCH = "COMPUTER_USE_REPORT_OPENED_APPS"


@pytest.mark.parametrize("chosen", ["default", "classic"])
@pytest.mark.parametrize("outside", [None, "0", "1"])
@pytest.mark.parametrize("argv, expected", [
    ((), "1"),
    (("--private-app", "Mail"), "0"),
    (("--private-app", ""), "0"),  # Private mode with no app picked yet
])
def test_private_mode_keeps_it_off_whatever_the_environment_says(monkeypatch, chosen, outside, argv, expected):
    pytest.importorskip("computer_use_agent")
    monkeypatch.setenv("OPENSKYDIVE_AGENT", chosen)
    monkeypatch.delenv(SWITCH, raising=False) if outside is None else monkeypatch.setenv(SWITCH, outside)
    agent = bridge_main._agent(bridge_main._arguments(list(argv)), None)  # noqa: SLF001
    assert agent._config().mcp_config().env.get(SWITCH) == expected  # noqa: SLF001


@pytest.mark.parametrize("name", ["RealAgent", "JiuwenAgent"])
def test_an_agent_that_was_not_told_keeps_it_off(name):
    pytest.importorskip("computer_use_agent")
    from openskydive_bridge import jiuwen_agent, real_agent

    agent = getattr(real_agent if name == "RealAgent" else jiuwen_agent, name)({SWITCH: "1"})
    assert agent._config().mcp_config().env.get(SWITCH) == "0"  # noqa: SLF001
