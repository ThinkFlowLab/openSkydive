"""Verify the front file manager after local commands on disposable desktops."""

import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from openskydive_bridge.computer_capture import windows_screenshots
from openskydive_bridge.computer_folders import download_revealer, folder_opener
from openskydive_bridge.computer_media import settled
from openskydive_bridge.protocol import Command
from openskydive_bridge.windows_folders import select_item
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


_EXPLORER = """
$ErrorActionPreference = 'Stop'
foreach ($window in (New-Object -ComObject Shell.Application).Windows()) {
    if ($window.FullName -like '*\\explorer.exe') {
        [Console]::Error.WriteLine("Explorer folder: " + $window.Document.Folder.Self.Name + " items: " + $window.Document.Folder.Items().Count)
        foreach ($item in $window.Document.SelectedItems()) { $item.Path }
    }
}
"""


def selected(platform: str, expected: Path) -> bool:
    if platform == "darwin":
        command = ["osascript", "-e", 'tell application "Finder" to get POSIX path of (selection as alias)']
        wanted = str(expected)
    elif platform == "win32":
        command = ["pwsh.exe", "-NoProfile", "-NonInteractive", "-Command", _EXPLORER]
        wanted = str(expected)
    else:
        command = ["xclip", "-selection", "clipboard", "-o", "-t", "text/uri-list"]
        wanted = expected.as_uri()
    try:
        paths = subprocess.check_output(command, encoding="utf-8", timeout=2).splitlines()
        print(f"Selected {len(paths)}, matching {paths.count(wanted)}")
        return paths == [wanted]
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
def selection_sample(folder: Path, prefix: str, suffix: str) -> Iterator[Path]:
    member = tempfile.NamedTemporaryFile(dir=folder, prefix=prefix, suffix=suffix, delete=False)
    path = Path(member.name)
    try:
        with member:
            icon = Path(__file__).parents[2] / "src-tauri" / "icons" / "32x32.png"
            member.write(icon.read_bytes() if suffix == ".png" else b"selection")
        yield path
    finally:
        path.unlink(missing_ok=True)


async def verify_selection(folder: Path, words: str, prefix: str, suffix: str) -> None:
    reveal = download_revealer(sys.platform)
    assert reveal is not None
    with selection_sample(folder, prefix, suffix) as expected:
        trial = Told()
        trial.session.use_downloads(reveal)
        await request_selection(trial, words)
        assert settled(lambda: _check_selection(expected))
        print("Verified selection for", words)


@pytest.mark.asyncio
async def test_latest_download() -> None:
    _require_hosted()
    for words in ("show my latest download", "显示我最近下载的文件"):
        await verify_selection(Path.home() / "Downloads", words, "selection ", ".txt")


@pytest.mark.asyncio
async def test_latest_screenshot() -> None:
    _require_hosted()
    if sys.platform == "win32":
        folder = windows_screenshots(0x8000)
    elif sys.platform == "darwin":
        folder = Path.home() / "Desktop"
    else:
        folder = Path.home() / "Pictures" / "Screenshots"
    folder.mkdir(parents=True, exist_ok=True)
    for words in ("show my latest screenshot", "显示我最近的截图"):
        await verify_selection(folder, words, "Screenshot ", ".png")


@pytest.mark.asyncio
async def test_explorer_methods() -> None:
    _require_hosted()
    assert sys.platform == "win32"
    screenshots = windows_screenshots(0x8000)
    downloads = Path.home() / "Downloads"
    other = screenshots.parent / "Trial"
    other.mkdir()
    for folder, suffix in ((screenshots, ".png"), (screenshots, ".txt"), (other, ".png"), (downloads, ".png")):
        for method in ("native", "select"):
            with selection_sample(folder, "Screenshot ", suffix) as sample:
                if method == "native":
                    assert select_item(sample, lambda: True)
                else:
                    subprocess.run([str(Path(os.environ["SystemRoot"]) / "explorer.exe"), "/select,", str(sample)], timeout=5)
                print("Observed", folder.name, suffix, method, settled(lambda: _check_selection(sample)))
