"""Open one standard directory in Finder or the XDG file manager."""

import shutil
import subprocess
from collections.abc import Callable
from functools import partial
from pathlib import Path

from .computer_browser import launch

FolderOpener = Callable[[str, Callable[[], bool]], bool]
_MAC = {"downloads": "Downloads", "desktop-folder": "Desktop", "documents": "Documents", "music": "Music",
        "pictures": "Pictures", "videos": "Movies"}
_XDG = {"downloads": "DOWNLOAD", "desktop-folder": "DESKTOP", "documents": "DOCUMENTS", "music": "MUSIC",
        "pictures": "PICTURES", "videos": "VIDEOS"}


def _directory(platform: str, key: str) -> Path | None:
    home = Path.home()
    if key == "home-folder":
        return home
    if platform == "darwin":
        return home / _MAC[key]
    try:
        raw = subprocess.check_output(["xdg-user-dir", _XDG[key]], stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1)
        name = raw.decode().removesuffix("\n")
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, UnicodeDecodeError):
        return None
    if any(ord(char) < 32 for char in name):
        return None
    path = Path(name)
    return path if path != home and path.is_relative_to(home) and ".." not in path.parts else None


def _open(platform: str, key: str, allowed: Callable[[], bool]) -> bool:
    folder = _directory(platform, key)
    if folder is None or not folder.is_dir() or not allowed():
        return False
    home = Path.home()
    if folder.resolve() != home.resolve() / folder.relative_to(home):
        return False
    command = ["/usr/bin/open", "-a", "Finder"] if platform == "darwin" else ["xdg-open"]
    return allowed() and launch([*command, str(folder) + "/"])


def folder_opener(platform: str) -> FolderOpener | None:
    if platform == "darwin" or platform == "linux" and shutil.which("xdg-user-dir") and shutil.which("xdg-open"):
        return partial(_open, platform)
    return None
