import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from urllib.request import urlopen

import pytest

from tests import release_path  # noqa: F401
import installed
from tests.fake_app import FakeApp, TOKEN, until


def milliseconds() -> int:
    return time.time_ns() // 1_000_000


async def test_real_socket_confirms_the_sum_and_stop(tmp_path: Path) -> None:
    async with FakeApp() as app:
        link = tmp_path / "mcp.json"
        link.write_text(json.dumps({"port": app.port, "token": TOKEN}))
        page = Mock(ops=[], last_input=1, heartbeat=0)
        chrome = Mock()
        chrome.poll.return_value = None
        with patch.object(installed, "open_form", return_value=(page, chrome)), \
             patch.object(installed, "display", return_value="84"), \
             patch.object(installed, "escape_pair", side_effect=milliseconds) as press, patch.object(installed, "QUIET", 0):
            check = asyncio.create_task(installed.exercise(link, tmp_path))
            await until(lambda: app.busy)
            assert app.received[0]["text"] == installed.bridge_task.TASKS["calc"]
            await app.done("done", steps=1)
            await asyncio.sleep(.1)
            assert len(app.received) == 1
            page.heartbeat = 2**52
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


@pytest.mark.parametrize(("offset", "late"), [(-1, False), (0, False), (45, False), (200, False), (201, True), (2500, True)])
async def test_only_inputs_later_than_200_ms_after_the_second_escape_fail(
    offset: int, late: bool, capsys: pytest.CaptureFixture[str],
) -> None:
    remote = AsyncMock()
    remote.task_status.side_effect = [{"phase": "working"}, {"phase": "stopped"}, {"phase": "stopped"}]
    page = Mock(ops=[{}], heartbeat=2**52)

    def send() -> int:
        stamp = milliseconds()
        page.ops.append({"op": "name"})
        page.last_input = stamp + offset
        return stamp

    with patch.object(installed, "escape_pair", side_effect=send), patch.object(installed, "QUIET", 0):
        if late:
            said = f"last form input {offset:+d} ms after it, task stopped, 2 changes: [{{}}, {{'op': 'name'}}]"
            with pytest.raises(RuntimeError, match=re.escape(said)):
                await installed.stop(remote, page)
        else:
            await installed.stop(remote, page)
            assert f"last form input {offset:+d} ms after it" in capsys.readouterr().out


async def test_a_task_that_starts_again_after_the_stop_fails() -> None:
    remote = AsyncMock()
    remote.task_status.side_effect = [{"phase": "working"}, {"phase": "stopped"}, {"phase": "working"}]
    with patch.object(installed, "escape_pair", side_effect=milliseconds), patch.object(installed, "QUIET", 0), \
         pytest.raises(RuntimeError, match="task working"):
        await installed.stop(remote, Mock(ops=[{}], heartbeat=2**52, last_input=1))


async def test_an_input_during_the_last_status_call_does_not_count() -> None:
    page = Mock(ops=[{}], heartbeat=2**52, last_input=1)
    phases = ["working", "stopped", "stopped"]

    async def status() -> dict[str, str]:
        phase = phases.pop(0)
        if not phases:
            page.last_input = 2**52
        return {"phase": phase}

    with patch.object(installed, "escape_pair", side_effect=milliseconds), patch.object(installed, "QUIET", 0):
        await installed.stop(Mock(task_status=status), page)


async def test_lost_page_cannot_certify_a_stop() -> None:
    remote = AsyncMock()
    remote.task_status.side_effect = [{"phase": "working"}, {"phase": "stopped"}, {"phase": "stopped"}]
    with patch.object(installed, "escape_pair", side_effect=milliseconds), patch.object(installed, "QUIET", 0), \
         pytest.raises(TimeoutError):
        await asyncio.wait_for(installed.stop(remote, Mock(ops=[{}], heartbeat=0, last_input=1)), .1)


async def test_sender_shutdown_counts_against_the_stop_deadline() -> None:
    remote = AsyncMock()
    remote.task_status.side_effect = [{"phase": "working"}, {"phase": "stopped"}, {"phase": "stopped"}]
    with patch.object(installed, "escape_pair", return_value=milliseconds() - 1600), patch.object(installed, "QUIET", 0), \
         pytest.raises(TimeoutError):
        await installed.stop(remote, Mock(ops=[{}], last_input=1, heartbeat=2**52))


async def test_no_stop_event_fails() -> None:
    remote = AsyncMock()
    remote.task_status.return_value = {"phase": "working"}
    with patch.object(installed, "escape_pair", side_effect=milliseconds), patch.object(installed, "STOP_LIMIT", 0), pytest.raises(TimeoutError):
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
        send.return_value.stdout = "1234\n"
        assert installed.escape_pair() == 1234
    assert send.call_args.kwargs["timeout"] == 10
    assert send.call_args.kwargs["check"]
    assert send.call_args.args[0][0] == {"win32": "powershell", "darwin": "osascript", "linux": "bash"}[system]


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
         patch.dict(os.environ, {"COMPUTER_USE_MACOS_DRIVER": "parent"}), \
         patch.object(sys, "argv", ["installed.py", "/installed/app"]), \
         patch.object(installed.demo_platform, "install_calc") as install, \
         patch.object(installed.bridge_task, "prepare", return_value=({"reset_ok": True}, None, None)), \
         patch.object(installed, "run") as launch:
        installed.main()
        assert "COMPUTER_USE_MACOS_DRIVER" not in os.environ
        assert "OPENROUTER_API_KEY" not in os.environ
        assert install.called == (sys.platform != "darwin")
        command, folder, key = launch.call_args.args
        assert (command, key) == (["/installed/app"], "test-only")
        assert not folder.exists()


def test_form_observations_and_edits_are_separate(tmp_path: Path) -> None:
    with patch.object(subprocess, "Popen") as launch:
        page, _ = installed.open_form(tmp_path)
    try:
        assert f"--user-data-dir={tmp_path / 'form'}" in launch.call_args.args[0]
        with urlopen(page.url, timeout=2) as response:
            assert response.read()
        page.apply({"op": "observe", "at": 500, "lastInput": 300})
        page.apply({"op": "observe", "at": 400, "lastInput": 200})
        page.apply({"op": "name", "value": "Ada"})
        assert (page.heartbeat, page.last_input) == (500, 300)
        assert page.ops == [{"op": "name", "value": "Ada"}]
    finally:
        page.close()


async def test_exact_deadlines_for_stop_and_observation() -> None:
    remote = AsyncMock()
    remote.task_status.side_effect = [{"phase": "working"}, {"phase": "stopped"}, {"phase": "stopped"}]
    page = Mock(ops=[{}], last_input=1, heartbeat=13000)
    with patch.object(installed.time, "time", return_value=10), patch.object(installed, "escape_pair") as press:
        press.return_value = 8500
        with pytest.raises(TimeoutError, match="sender"):
            await installed.stop(remote, page)
        remote.task_status.side_effect = [{"phase": "working"}, {"phase": "stopped"}, {"phase": "stopped"}]
        press.return_value = 8501
        await asyncio.wait_for(installed.stop(remote, page), .2)
        page.heartbeat = 12999
        remote.task_status.side_effect = [{"phase": "working"}, {"phase": "stopped"}, {"phase": "stopped"}]
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(installed.stop(remote, page), .1)


async def test_form_startup_requires_a_live_browser() -> None:
    browser = Mock(returncode=7)
    browser.poll.return_value = 7
    with pytest.raises(RuntimeError, match="Browser exited"):
        await installed.wait_for_form(Mock(heartbeat=0), browser)


async def test_form_startup_uses_the_process_start_limit() -> None:
    browser = Mock()
    browser.poll.return_value = None
    with patch.object(installed, "START_LIMIT", 0), pytest.raises(TimeoutError):
        await installed.wait_for_form(Mock(heartbeat=0), browser)


def test_cleanup_retries_a_chrome_profile_still_being_written(tmp_path: Path):
    import errno
    with patch("shutil.rmtree", side_effect=[OSError(errno.ENOTEMPTY, "busy"), None]) as remove, patch("time.sleep"):
        installed.remove_profile(tmp_path)
        assert remove.call_count == 2
    for error in (errno.EACCES, errno.ENOTEMPTY):
        with patch("shutil.rmtree", side_effect=OSError(error, "failed")) as remove, patch("time.sleep"), pytest.raises(OSError):
            installed.remove_profile(tmp_path)
        assert 1 <= remove.call_count <= 12
        assert (remove.call_count == 1) == (error == errno.EACCES)
