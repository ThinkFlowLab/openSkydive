from unittest.mock import Mock

import pytest

from tests import live_x11_switch


@pytest.mark.asyncio
@pytest.mark.parametrize("event,runner,platform", [
    ("pull_request", "github-hosted", "linux"),
    ("workflow_dispatch", "self-hosted", "linux"),
    ("workflow_dispatch", "github-hosted", "darwin"),
])
async def test_requires_a_manual_hosted_linux_job(monkeypatch: pytest.MonkeyPatch, event: str, runner: str, platform: str) -> None:
    monkeypatch.setattr(live_x11_switch, "PLATFORM", platform)
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("RUNNER_ENVIRONMENT", runner)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    launch = Mock(side_effect=AssertionError("unexpected launch"))
    monkeypatch.setattr(live_x11_switch.subprocess, "Popen", launch)
    with pytest.raises(RuntimeError, match="hosted"):
        await live_x11_switch.test_switch_between_x11_apps()
    launch.assert_not_called()


@pytest.mark.parametrize("different", ["window", "pid", "none"])
@pytest.mark.asyncio
async def test_wrong_window_or_process_fails_the_trial(monkeypatch: pytest.MonkeyPatch, different: str) -> None:
    monkeypatch.setattr(live_x11_switch, "request_switch", fake_switch)
    actual = {"window": (55, 33), "pid": (44, 66), "none": None}[different]
    monkeypatch.setattr(live_x11_switch, "active", Mock(side_effect=[(88, 77), actual]))
    with pytest.raises(AssertionError):
        await live_x11_switch.check("switch to Thunar", (88, 77), (44, 33))


async def fake_switch(trial: live_x11_switch.Told, words: str) -> None:
    await trial.session.close()
