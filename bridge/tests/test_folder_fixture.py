"""Check the evidence for a new file manager destination on a hosted desktop."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from tests import live_folders


@pytest.mark.asyncio
@pytest.mark.parametrize("runner,actions", [("self-hosted", "true"), ("github-hosted", ""), ("", "true")])
async def test_personal_desktops_cannot_start_the_fixture(monkeypatch, runner: str, actions: str) -> None:
    monkeypatch.setenv("RUNNER_ENVIRONMENT", runner)
    monkeypatch.setenv("GITHUB_ACTIONS", actions)
    monkeypatch.setattr(live_folders, "folder_opener", lambda platform: pytest.fail("personal desktop"))
    with pytest.raises(RuntimeError, match="hosted"):
        await live_folders.test_hosted_folders()


@pytest.mark.parametrize("platform,reply,expected", [
    ("darwin", "/Users/test/Downloads/\n", True),
    ("darwin", "/Users/other/Downloads/", False),
    ("darwin", "/Users/test/Downloads/other", False),
    ("linux", "Downloads\n", True),
    ("linux", "Downloads - Thunar\n", True),
    ("linux", "Other - Thunar\n", False),
    ("linux", "My Downloads", False),
    ("linux", "Downloads 2", False),
])
def test_the_active_folder_matches_the_expected_destination(monkeypatch, platform: str, reply: str, expected: bool) -> None:
    run = Mock(return_value=reply)
    monkeypatch.setattr(live_folders.subprocess, "check_output", run)
    assert live_folders.showing(platform, Path("/Users/test/Downloads")) is expected
    assert run.call_args.args[0][0] == ("osascript" if platform == "darwin" else "xdotool")


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_selection_proof_needs_exactly_the_expected_file(monkeypatch, platform: str, tmp_path: Path) -> None:
    expected = tmp_path / "a b.txt"
    reply = (expected.as_uri() if platform == "linux" else str(expected)) + "\r\n"
    run = Mock(return_value=reply)
    monkeypatch.setattr(live_folders.subprocess, "check_output", run)
    assert live_folders.selected(platform, expected)
    assert not live_folders.selected(platform, tmp_path / "other" / "a b.txt")
    run.return_value = reply + reply
    assert not live_folders.selected(platform, expected)


@pytest.mark.parametrize("event,os_name", [("pull_request", "github-hosted"), ("workflow_dispatch", "self-hosted")])
@pytest.mark.asyncio
async def test_file_selection_requires_manual_hosted_runner(monkeypatch, event: str, os_name: str) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", os_name)
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setattr(live_folders, "Path", Mock(side_effect=AssertionError("unexpected file access")))
    with pytest.raises(RuntimeError, match="hosted"):
        await live_folders.test_latest_download()


def test_explorer_reads_the_selection_without_sending_keys(monkeypatch, tmp_path: Path) -> None:
    expected = tmp_path / "test, name.txt"
    run = Mock(return_value=str(expected) + "\n")
    monkeypatch.setattr(live_folders.subprocess, "check_output", run)
    monkeypatch.setattr(live_folders.subprocess, "run", Mock(side_effect=AssertionError("unexpected input")))
    assert live_folders.selected("win32", expected)
    assert run.call_args.args[0][0] == "cscript.exe"
    assert run.call_args.kwargs["encoding"] == "utf-16-le"


@pytest.mark.asyncio
@pytest.mark.parametrize("accepted", [False, True])
async def test_trial_requires_a_completed_local_request(accepted: bool) -> None:
    trial = live_folders.Told()
    trial.session.use_downloads(lambda name, allowed: accepted and allowed())
    if accepted:
        await live_folders.request_selection(trial, "show my latest download")
    else:
        with pytest.raises(AssertionError, match="failed"):
            await live_folders.request_selection(trial, "显示我最近下载的文件")


def test_trial_files_are_closed_before_explorer_reads_them(tmp_path: Path) -> None:
    with live_folders.download_sample(tmp_path) as item:
        assert item.parent == tmp_path
        assert item.read_bytes() == b"selection"
    assert not item.exists()
