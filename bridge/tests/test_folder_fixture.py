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


@pytest.mark.parametrize("platform,reply", [
    ("darwin", "/Users/test/Downloads/a b.txt\n"),
    ("linux", "file:///Users/test/Downloads/a%20b.txt\r\n"),
])
def test_selection_proof_needs_exactly_the_expected_file(monkeypatch, platform: str, reply: str) -> None:
    run = Mock(return_value=reply)
    monkeypatch.setattr(live_folders.subprocess, "check_output", run)
    expected = Path("/Users/test/Downloads/a b.txt")
    assert live_folders.selected(platform, expected)
    assert not live_folders.selected(platform, Path("/Users/other/Downloads/a b.txt"))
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
