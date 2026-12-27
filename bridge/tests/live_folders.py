"""Verify the front file manager after two local commands on disposable desktops."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from openskydive_bridge.computer_folders import folder_opener
from openskydive_bridge.computer_media import settled
from tests.test_local_answers import Told

_FINDER = 'tell application "Finder" to get POSIX path of (target of front Finder window as alias)'


def showing(platform: str, folder: Path) -> bool:
    command = ["osascript", "-e", _FINDER] if platform == "darwin" else ["xdotool", "getactivewindow", "getwindowname"]
    try:
        shown = subprocess.check_output(command, text=True, timeout=3).rstrip("\n")
    except subprocess.CalledProcessError:
        return False
    return Path(shown) == folder if platform == "darwin" else shown == folder.name


@pytest.mark.asyncio
async def test_hosted_folders() -> None:
    if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted" or os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Requires a GitHub hosted runner")
    opener = folder_opener(sys.platform)
    assert opener is not None
    for words, name in (("open Downloads", "Downloads"), ("打开文档文件夹", "Documents")):
        expected = Path.home() / name
        assert expected.is_dir() and not showing(sys.platform, expected)
        trial = Told()
        trial.session.use_folders(opener)
        await trial.says(words)
        assert not trial.planner.queries and not trial.desktop.calls and "done" in trial.kinds
        assert settled(lambda: showing(sys.platform, expected))
        print(words, name)
