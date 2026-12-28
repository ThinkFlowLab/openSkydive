"""Only the desktop connection needs to distinguish an unread parent from missing descendants."""

import pytest

from openskydive_bridge import jiuwen_agent, real_agent, real_desktop

SWITCH = "COMPUTER_USE_UNREAD_PARENT"


@pytest.mark.parametrize("outside", ["", "0", "1"])
def test_the_ordinary_model_and_desktop_drivers_use_different_warnings(monkeypatch: pytest.MonkeyPatch, outside: str) -> None:
    connection = pytest.importorskip("computer_use_agent.connection")
    monkeypatch.setenv(SWITCH, outside)
    launched = []
    monkeypatch.setattr(real_desktop.driver_patches, "require", lambda: None)
    monkeypatch.setattr(connection, "McpConnection", lambda config: launched.append(config) or object())
    real_desktop.ComputerUseDesktop()._connected()
    assert [config.env.get(SWITCH) for config in launched] == ["1"]
    for agent in (real_agent.RealAgent, jiuwen_agent.JiuwenAgent):
        assert agent({SWITCH: outside})._config().mcp_config().env.get(SWITCH) == "0"
