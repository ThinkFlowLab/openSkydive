from unittest.mock import Mock

import pytest

from tests import live_linux_lock as trial


@pytest.mark.asyncio
@pytest.mark.parametrize("event,runner,platform,session", [
    ("pull_request", "github-hosted", "linux", "c32"),
    ("workflow_dispatch", "self-hosted", "linux", "c32"),
    ("workflow_dispatch", "github-hosted", "darwin", "c32"),
    ("workflow_dispatch", "github-hosted", "linux", ""),
])
async def test_requires_disposable_login(monkeypatch: pytest.MonkeyPatch, event: str, runner: str, platform: str, session: str) -> None:
    monkeypatch.setattr(trial, "PLATFORM", platform)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("RUNNER_ENVIRONMENT", runner)
    monkeypatch.setenv("XDG_SESSION_ID", session)
    monkeypatch.setattr(trial.x11, "open_display", Mock(side_effect=AssertionError("unexpected display access")))
    with pytest.raises(RuntimeError, match="hosted"):
        await trial.test_linux_lock()


@pytest.mark.parametrize("pid,grabbed,hint,passed", [
    (True, True, "yes", True),
    (False, True, "yes", False),
    (True, False, "yes", False),
    (True, None, "yes", False),
    (True, True, "no", False),
])
def test_process_pointer_and_session_must_agree(monkeypatch: pytest.MonkeyPatch, pid: bool, grabbed: bool | None, hint: str, passed: bool) -> None:
    display = Mock()
    display.pointer_taken.return_value = grabbed
    monkeypatch.setattr(trial, "probe", lambda *args: hint)
    running = Mock(return_value=Mock(returncode=0 if pid else 1))
    monkeypatch.setattr(trial.subprocess, "run", running)
    assert trial.confirmed(display, 57) is passed
    assert running.call_args.args[0] == ["pgrep", "-P", "57", "-x", "i3lock"]
