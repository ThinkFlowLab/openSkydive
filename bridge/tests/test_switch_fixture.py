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


@pytest.mark.parametrize("finder,editor,front,ready", [
    (True, True, 2, True), (False, True, 2, False), (True, False, 2, False),
    (True, True, 1, False), (True, True, 3, False),
])
def test_both_apps_must_be_running_with_the_editor_in_front(monkeypatch, finder, editor, front, ready) -> None:
    apps = {"Finder": Mock(pid=1) if finder else None, "TextEdit": Mock(pid=2) if editor else None}
    monkeypatch.setattr(live_switch, "lookup", apps.get)
    assert live_switch.prepared(front) is ready


def test_editor_waits_for_finder_activation(tmp_path, monkeypatch) -> None:
    launch = Mock()
    monkeypatch.setattr(live_switch.subprocess, "run", launch)
    finder = Mock(pid=17)
    monkeypatch.setattr(live_switch, "lookup", lambda name: finder if name == "Finder" else None)
    monkeypatch.setattr(live_switch, "settled", lambda ready: ready())
    with pytest.raises(AssertionError, match="Finder"):
        live_switch.prepare_apps(tmp_path, Mock(front=Mock(return_value=4)))
    launch.assert_called_once_with(["/usr/bin/open", "-a", "Finder", str(tmp_path)], check=True, timeout=5)
