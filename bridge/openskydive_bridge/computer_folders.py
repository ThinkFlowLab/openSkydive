"""Open a standard directory or select a recent file in the file manager."""

import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable
from functools import partial
from pathlib import Path

from . import computer_capture, windows_folders
from .computer_browser import launch

FolderOpener = Callable[[str, Callable[[], bool]], bool]
MAC_FOLDERS = {"downloads": "Downloads", "desktop-folder": "Desktop", "documents": "Documents", "music": "Music",
               "pictures": "Pictures", "videos": "Movies"}
_XDG = {"downloads": "DOWNLOAD", "desktop-folder": "DESKTOP", "documents": "DOCUMENTS", "music": "MUSIC",
        "pictures": "PICTURES", "videos": "VIDEOS"}


def _directory(platform: str, key: str) -> Path | None:
    home = Path.home()
    if key == "home-folder":
        return home
    if platform == "darwin":
        return home / MAC_FOLDERS[key]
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


def _available(platform: str, linux_tool: str) -> bool:
    return platform == "darwin" or platform == "linux" and all(shutil.which(tool) for tool in ("xdg-user-dir", linux_tool))


def folder_opener(platform: str) -> FolderOpener | None:
    return partial(_open, platform) if _available(platform, "xdg-open") else None


def _completed(entry: os.DirEntry[str]) -> int | None:
    if entry.name.startswith(".") or entry.name.casefold().endswith((".part", ".crdownload", ".download", ".tmp")):
        return None
    info = entry.stat(follow_symlinks=False)
    attributes = getattr(info, "st_file_attributes", None)
    if attributes and attributes & windows_folders.SKIP_ATTRIBUTES:
        return None
    return info.st_mtime_ns if stat.S_ISREG(info.st_mode) else None


def _screenshot(name: str) -> bool:
    folded = name.casefold()
    return folded.startswith(("screenshot ", "screenshot_", "screen shot ", "截图", "截屏", "屏幕截图")) and folded.endswith((".png", ".jpg", ".jpeg"))


def _eligible_time(entry: os.DirEntry[str], key: str) -> int | None:
    if key == "screenshots" and not _screenshot(entry.name):
        return None
    return _completed(entry)


def latest_file(folder: Path, allowed: Callable[[], bool], key: str) -> Path | None:
    newest: Path | None = None
    modified: int | None = None
    if not allowed():
        return None
    with os.scandir(folder) as entries:
        while allowed():
            entry = next(entries, None)
            if entry is None:
                return newest
            if not allowed():
                return None
            stamp = _eligible_time(entry, key)
            if stamp is None:
                continue
            if modified is None or stamp > modified:
                newest, modified = Path(entry.path), stamp
            elif stamp == modified:
                newest = None
    return None


def _recent_location(platform: str, key: str) -> Path | None:
    if key == "downloads":
        return windows_folders.downloads() if platform == "win32" else _directory(platform, key)
    if key != "screenshots":
        return None
    if platform == "win32":
        return computer_capture.windows_screenshots(0)
    if platform == "darwin":
        return _directory(platform, "desktop-folder")
    pictures = _directory(platform, "pictures")
    return pictures / "Screenshots" if pictures else None


def _reveal(platform: str, key: str, allowed: Callable[[], bool]) -> bool:
    if not allowed():
        return False
    folder = _recent_location(platform, key)
    home = Path.home()
    if folder is None or folder == home or not folder.is_relative_to(home) or ".." in folder.parts:
        return False
    if folder.resolve() != home.resolve() / folder.relative_to(home):
        return False
    item = latest_file(folder, allowed, key)
    if item is None or not allowed():
        return False
    return _select_item(platform, item, allowed, key)


def _select_item(platform: str, item: Path, allowed: Callable[[], bool], key: str) -> bool:
    if platform == "win32":
        if key == "screenshots":
            return windows_folders.select_screenshot(item, allowed)
        return windows_folders.select_item(item, allowed)
    command = ["/usr/bin/open", "-R", str(item)] if platform == "darwin" else [
        "gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
        "--object-path", "/org/freedesktop/FileManager1", "--method", "org.freedesktop.FileManager1.ShowItems",
        f"['{item.as_uri()}']", "",
    ]
    try:
        subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=2)
    except subprocess.SubprocessError as error:
        raise OSError("file manager did not confirm selection") from error
    return True


def download_revealer(platform: str) -> FolderOpener | None:
    return partial(_reveal, platform) if platform == "win32" or _available(platform, "gdbus") else None


_RESERVED = re.compile(r"con|prn|aux|nul|(?:com|lpt)[1-9¹²³]", re.I)


def portable_name(name: str) -> bool:
    return bool(re.fullmatch(r"\w[\w -]{0,79}", name) and not name.endswith(" ") and not _RESERVED.fullmatch(name))


def _create(platform: str, name: str, allowed: Callable[[], bool]) -> bool:
    if not portable_name(name) or not allowed():
        return False
    folder = _recent_location(platform, "downloads")
    home = Path.home()
    if folder is None or folder == home or not folder.is_relative_to(home) or ".." in folder.parts:
        return False
    return _create_inside(folder, home, name, allowed)


def _create_inside(folder: Path, home: Path, name: str, allowed: Callable[[], bool]) -> bool:
    original = folder.lstat()
    if not stat.S_ISDIR(original.st_mode) or folder.resolve() != home.resolve() / folder.relative_to(home):
        return False
    if not allowed() or not os.path.samestat(original, folder.lstat()):
        return False
    return _mkdir(folder, original, name, allowed)


def _mkdir(folder: Path, original: os.stat_result, name: str, allowed: Callable[[], bool]) -> bool:
    if os.mkdir not in os.supports_dir_fd:
        if not allowed():
            return False
        (folder / name).mkdir(mode=0o700)
        return True
    parent = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if not os.path.samestat(original, os.fstat(parent)) or not allowed():
            return False
        os.mkdir(name, mode=0o700, dir_fd=parent)
        return True
    finally:
        os.close(parent)


def folder_creator(platform: str) -> FolderOpener | None:
    if platform in {"win32", "darwin"} or platform == "linux" and shutil.which("xdg-user-dir"):
        return partial(_create, platform)
    return None
