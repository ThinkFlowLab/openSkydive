import time
from collections.abc import Callable
from unittest.mock import AsyncMock, Mock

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


@pytest.mark.asyncio
async def test_trial_waits_through_the_lock_confirmation() -> None:
    def late_lock(allowed: Callable[[], bool]) -> bool:
        time.sleep(2.1)
        return allowed()

    app = trial.Told()
    app.session.use_lock(late_lock)
    await trial.request_lock(app, "lock the screen")
    assert app._events[-1].fields["summary"] == "Screen locked." and not app.planner.queries


@pytest.mark.asyncio
async def test_failed_trial_closes_the_session(monkeypatch: pytest.MonkeyPatch) -> None:
    app = trial.Told()
    close = AsyncMock(wraps=app.session.close)
    monkeypatch.setattr(app.session, "close", close)
    monkeypatch.setattr(app.session, "handle", AsyncMock(side_effect=RuntimeError("test failure")))
    with pytest.raises(RuntimeError, match="test failure"):
        await trial.request_lock(app, "锁屏")
    close.assert_awaited_once()
