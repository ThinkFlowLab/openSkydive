"""Exercise desktop commands on a manually selected disposable runner."""

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest
from PIL import Image

from openskydive_bridge.computer_appearance import appearance_control
from openskydive_bridge.computer_capture import _linux_folder, _windows_folder, capture_for
from openskydive_bridge.computer_lock import _windows_locked, lock_for
from tests.test_local_answers import Told

if sys.platform == "win32":
    import winreg


def hosted(env: Mapping[str, str]) -> bool:
    return (env.get("GITHUB_ACTIONS") == "true" and env.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch")


def prompts(language: str) -> tuple[str, str, str, str]:
    return {
        "en": ("dark mode on", "dark mode off", "take a screenshot", "lock the screen"),
        "zh": ("打开深色模式", "关闭深色模式", "截图", "锁屏"),
    }[language]


def check_theme(dark: bool) -> None:
    if sys.platform == "win32":
        key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as settings:
            for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
                assert winreg.QueryValueEx(settings, name) == (int(not dark), winreg.REG_DWORD)
    else:
        status = subprocess.check_output(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"], text=True, timeout=2)
        assert status.strip() == ("'prefer-dark'" if dark else "'default'")


def pictures(folder: Path) -> set[Path]:
    return set(folder.glob("Screenshot *.png"))


@pytest.mark.skipif(not hosted(os.environ), reason="requires manual dispatch on a disposable hosted runner")
@pytest.mark.asyncio
async def test_desktop_commands() -> None:
    assert sys.platform in {"win32", "linux"}
    theme = appearance_control(sys.platform, os.environ)
    assert theme is not None
    enable, disable, screenshot, lock_words = prompts(os.environ["DESKTOP_LANGUAGE"])
    for words, dark in ((enable, True), (disable, False)):
        told = Told()
        told.session.use_appearance(theme)
        await told.says(words)
        assert not told.planner.queries and told.kinds[-1] == "done", told.said
        check_theme(dark)
        print("Verified the desktop preference for", words)
    folder = _windows_folder() if sys.platform == "win32" else _linux_folder()
    before = pictures(folder)
    capture = capture_for(sys.platform, os.environ)
    assert capture is not None
    told = Told()
    told.session.use_capture(capture)
    await told.says(screenshot)
    assert not told.planner.queries and told.kinds[-1] == "done", told.said
    picture, = pictures(folder) - before
    assert picture.name in told.said[0]
    with Image.open(picture) as saved:
        assert saved.format == "PNG" and min(saved.size) >= 480
        saved.verify()
        print("Verified local PNG", saved.size)
    lock = lock_for(sys.platform, os.environ)
    told = Told()
    told.session.use_lock(lock)
    if sys.platform == "linux":
        assert lock is None
        await told.says(lock_words)
        assert len(told.planner.queries) == 1
        print("No login session in Xvfb. Lock request reached the model stand-in.")
        return
    assert lock is not None and not _windows_locked()
    await told.says(lock_words)
    assert not told.planner.queries and told.kinds[-1] == "done", told.said
    assert _windows_locked()
    print("Verified Windows session changed from unlocked to locked.")
