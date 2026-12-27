import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest

from tests import release_path  # noqa: F401
import installed
from tests.fake_app import FakeApp, TOKEN, until


async def test_real_socket_confirms_the_sum_and_stop(tmp_path: Path) -> None:
    async with FakeApp() as app:
        link = tmp_path / "mcp.json"
        link.write_text(json.dumps({"port": app.port, "token": TOKEN}))
        page = Mock(ops=[])
        chrome = Mock()
        with patch.object(installed.bridge_task, "prepare", return_value=({}, page, chrome)), \
             patch.object(installed, "display", return_value="84"), \
             patch.object(installed, "escape_pair") as press, patch.object(installed, "QUIET", 0):
            check = asyncio.create_task(installed.exercise(link, tmp_path))
            await until(lambda: app.busy)
            assert app.received[0]["text"] == installed.bridge_task.TASKS["calc"]
            await app.done("done", steps=1)
            await until(lambda: len(app.received) == 2)
            assert app.received[1]["type"] == "run_task"
            press.assert_not_called()
            page.ops.append({"op": "name"})
            await until(lambda: press.called)
            await app.emit("stopped")
            await asyncio.wait_for(check, 2)
            press.assert_called_once_with()
            chrome.terminate.assert_called_once()
            page.close.assert_called_once()


@pytest.mark.parametrize(("ending", "value"), [("done", "85"), ("failed", "84"), ("done", None)])
async def test_false_success_fails(ending: str, value: str | None) -> None:
    remote = AsyncMock()
    remote.run_task.return_value = {"outcome": ending}
    with patch.object(installed, "display", return_value=value), pytest.raises(RuntimeError, match="Calculator"):
        await installed.calculator(remote)


@pytest.mark.parametrize("phase", ["failed", "done", "paused", "lost", "waiting_for_user"])
async def test_stop_requires_a_working_task(phase: str) -> None:
    remote = AsyncMock()
    remote.task_status.return_value = {"phase": phase}
    with patch.object(installed, "escape_pair") as press, pytest.raises(RuntimeError, match="working"):
        await installed.stop(remote, Mock(ops=[{}]))
    press.assert_not_called()


async def test_late_form_input_fails_even_if_the_app_reports_stopped() -> None:
    remote = AsyncMock()
    remote.task_status.side_effect = [{"phase": "working"}, {"phase": "stopped"}, {"phase": "stopped"}]
    page = Mock(ops=[{}])
    with patch.object(installed, "escape_pair"), patch.object(installed, "QUIET", 0):
        asyncio.get_running_loop().call_soon(page.ops.append, {"op": "fruit"})
        with pytest.raises(RuntimeError, match="input"):
            await installed.stop(remote, page)


async def test_no_stop_event_fails() -> None:
    remote = AsyncMock()
    remote.task_status.return_value = {"phase": "working"}
    with patch.object(installed, "escape_pair"), patch.object(installed, "STOP_LIMIT", 0), pytest.raises(TimeoutError):
        await installed.stop(remote, Mock(ops=[{}]))


def test_a_broken_app_cannot_pass(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="exited"):
        installed.run([sys.executable, "-c", "raise SystemExit(4)"], tmp_path, "stand-in")


def test_a_missing_bridge_cannot_pass(tmp_path: Path) -> None:
    with patch.object(installed, "START_LIMIT", 0), pytest.raises(TimeoutError):
        installed.run([sys.executable, "-c", "import time; time.sleep(20)"], tmp_path, "stand-in")


def test_app_runs_with_isolated_settings_and_without_a_checkout(tmp_path: Path) -> None:
    with patch.dict(os.environ, {"OPENSKYDIVE_BRIDGE_DIR": "source", "OPENSKYDIVE_FAKE": "1", "PYTHONPATH": "source"}):
        env = installed.settings(tmp_path, "test-only")
    assert env["OPENSKYDIVE_HOME"] == str(tmp_path)
    assert env["OPENSKYDIVE_MCP_FILE"] == str(tmp_path / "mcp.json")
    assert env["OPENROUTER_API_KEY"] == "test-only"
    assert not {"OPENSKYDIVE_BRIDGE_DIR", "OPENSKYDIVE_FAKE", "PYTHONPATH"}.intersection(env)
    assert json.loads((tmp_path / "settings.json").read_text()) == {
        "mcpEnabled": True, "micOn": False, "setupSeen": True, "keepHistory": False,
        "checkUpdates": False, "lastVersion": "999.0.0",
    }


def test_only_github_runners_can_launch_the_installed_app() -> None:
    with patch.dict(os.environ, {}, clear=True), pytest.raises(SystemExit, match="hosted"):
        installed.main()

@pytest.mark.parametrize("system", ["win32", "darwin", "linux"])
def test_escape_commands_are_bounded(system: str) -> None:
    with patch.object(installed.sys, "platform", system), patch.object(subprocess, "run") as send:
        installed.escape_pair()
    assert send.call_args.kwargs == {"check": True, "timeout": 10}
    assert send.call_args.args[0][0] == {"win32": "powershell", "darwin": "osascript", "linux": "xdotool"}[system]


def test_hosted_check_refuses_an_empty_key_or_uncleared_display() -> None:
    with patch.dict(os.environ, {"RUNNER_ENVIRONMENT": "github-hosted", "OPENROUTER_API_KEY": ""}), \
         pytest.raises(SystemExit, match="key"):
        installed.main()
    with patch.dict(os.environ, {"RUNNER_ENVIRONMENT": "github-hosted", "OPENROUTER_API_KEY": "test-only"}), \
         patch.object(installed.demo_platform, "install_calc"), \
         patch.object(installed.bridge_task, "prepare", return_value=({"reset_ok": False}, None, None)), \
         pytest.raises(RuntimeError, match="reset"):
        installed.main()


def test_hosted_check_runs_the_given_binary_after_reset() -> None:
    with patch.dict(os.environ, {"RUNNER_ENVIRONMENT": "github-hosted", "OPENROUTER_API_KEY": "test-only"}), \
         patch.object(sys, "argv", ["installed.py", "/installed/app"]), \
         patch.object(installed.demo_platform, "install_calc") as install, \
         patch.object(installed.bridge_task, "prepare", return_value=({"reset_ok": True}, None, None)), \
         patch.object(installed, "run") as launch:
        installed.main()
        assert "OPENROUTER_API_KEY" not in os.environ
        assert install.called == (sys.platform != "darwin")
        command, folder, key = launch.call_args.args
        assert (command, key) == (["/installed/app"], "test-only")
        assert not folder.exists()
