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
    ("linux", "My Downloads", False),
    ("linux", "Downloads 2", False),
])
def test_the_active_folder_matches_the_expected_destination(monkeypatch, platform: str, reply: str, expected: bool) -> None:
    run = Mock(return_value=reply)
    monkeypatch.setattr(live_folders.subprocess, "check_output", run)
    assert live_folders.showing(platform, Path("/Users/test/Downloads")) is expected
    assert run.call_args.args[0][0] == ("osascript" if platform == "darwin" else "xdotool")
