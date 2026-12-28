from unittest.mock import Mock

import pytest

from tests import live_switch


@pytest.mark.asyncio
@pytest.mark.parametrize("event,runner,platform", [
    ("pull_request", "github-hosted", "darwin"),
    ("workflow_dispatch", "self-hosted", "darwin"),
    ("workflow_dispatch", "github-hosted", "linux"),
])
async def test_trial_rejects_non_matching_desktops(monkeypatch, event: str, runner: str, platform: str) -> None:
    monkeypatch.setattr(live_switch, "PLATFORM", platform)
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("RUNNER_ENVIRONMENT", runner)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(live_switch.subprocess, "run", Mock(side_effect=AssertionError("unexpected launch")))
    with pytest.raises(RuntimeError, match="hosted"):
        await live_switch.test_switch_between_apps()
