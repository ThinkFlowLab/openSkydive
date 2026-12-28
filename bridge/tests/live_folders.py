"""Verify the front file manager after two local commands on disposable desktops."""

import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from openskydive_bridge.computer_folders import download_revealer, folder_opener
from openskydive_bridge.computer_media import settled
from openskydive_bridge.protocol import Command
from tests.test_local_answers import Told

_FINDER = 'tell application "Finder" to get POSIX path of (target of front Finder window as alias)'


def showing(platform: str, folder: Path) -> bool:
    command = ["osascript", "-e", _FINDER] if platform == "darwin" else ["xdotool", "getactivewindow", "getwindowname"]
    try:
        shown = subprocess.check_output(command, text=True, timeout=3).rstrip("\n")
    except subprocess.CalledProcessError:
        return False
    return Path(shown) == folder if platform == "darwin" else shown in {folder.name, f"{folder.name} - Thunar"}


def _require_hosted() -> None:
    if (os.getenv("RUNNER_ENVIRONMENT") != "github-hosted" or os.getenv("GITHUB_ACTIONS") != "true"
            or os.getenv("GITHUB_EVENT_NAME") != "workflow_dispatch"):
        raise RuntimeError("Requires a manual GitHub hosted runner")


@pytest.mark.asyncio
async def test_hosted_folders() -> None:
    _require_hosted()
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


def selected(platform: str, expected: Path) -> bool:
    if platform == "darwin":
        command = ["osascript", "-e", 'tell application "Finder" to get POSIX path of (selection as alias)']
        wanted = str(expected)
    elif platform == "win32":
        command = ["cscript.exe", "//Nologo", "//U", str(Path(__file__).with_name("windows_selection.js"))]
        wanted = str(expected)
    else:
        command = ["xclip", "-selection", "clipboard", "-o", "-t", "text/uri-list"]
        wanted = expected.as_uri()
    try:
        encoding = "utf-16-le" if platform == "win32" else "utf-8"
        reply = subprocess.check_output(command, encoding=encoding, timeout=2).splitlines()
        print([row for row in reply if row.startswith(("Windows: ", "Explorer: ", "Selected: "))])
        reply = [row for row in reply if not row.startswith(("Windows: ", "Explorer: ", "Selected: "))]
        print("Rows", len(reply), "same path", [Path(path) == expected for path in reply], "BOM", any(path.startswith("\ufeff") for path in reply))
        return reply == [wanted]
    except subprocess.CalledProcessError:
        return False


def _check_selection(expected: Path) -> bool:
    if sys.platform == "linux":
        try:
            active = subprocess.check_output(["xdotool", "getactivewindow"], text=True, timeout=2).strip()
            window = subprocess.check_output(["xprop", "-id", active, "WM_CLASS"], text=True, timeout=2)
        except subprocess.CalledProcessError:
            return False
        if not window.strip().casefold().endswith(', "thunar"'):
            return False
        subprocess.run(["xdotool", "key", "ctrl+c"], check=True, timeout=2)
    return selected(sys.platform, expected)


async def request_selection(trial: Told, words: str) -> None:
    started = time.monotonic()
    try:
        await trial.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
        worker = trial.session._worker
        if worker is not None:
            await worker
        print("Selection response in seconds", time.monotonic() - started)
        assert not trial.planner.queries and not trial.desktop.calls
        assert trial._events[-1].type == "done", trial._events[-1]
    finally:
        await trial.session.close()


@contextmanager
def download_sample(folder: Path) -> Iterator[Path]:
    member = tempfile.NamedTemporaryFile(dir=folder, prefix="selection ", suffix=".txt", delete=False)
    path = Path(member.name)
    try:
        with member:
            member.write(b"selection")
        yield path
    finally:
        path.unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_latest_download() -> None:
    _require_hosted()
    reveal = download_revealer(sys.platform)
    assert reveal is not None
    for words in ("show my latest download", "显示我最近下载的文件"):
        with download_sample(Path.home() / "Downloads") as expected:
            trial = Told()
            trial.session.use_downloads(reveal)
            await request_selection(trial, words)
            assert settled(lambda: _check_selection(expected))
            print("Verified selection for", words)
