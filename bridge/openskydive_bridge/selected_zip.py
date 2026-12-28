"""Publish a ZIP of one selected download without replacing an existing archive."""

import json
import os
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from . import windows_folders
from .computer_folders import FolderOpener, portable_name

MAX_BYTES = 16 * 1024 * 1024
Selection = Callable[[], tuple[int, Path] | None]


def _explorer() -> tuple[int, Path] | None:
    script = Path(__file__).with_name("explorer_selection.py")
    try:
        raw = subprocess.check_output([sys.executable, "-I", str(script), "--selected"], timeout=1, stderr=subprocess.DEVNULL)
        result = json.loads(raw)
    except (ValueError, subprocess.SubprocessError) as error:
        raise OSError("Explorer selection unavailable") from error
    return (result[0], Path(result[1])) if result else None


def _safe_file(info: os.stat_result) -> bool:
    flags = getattr(info, "st_file_attributes", None)
    return (stat.S_ISREG(info.st_mode) and not (flags and flags & windows_folders.SKIP_ATTRIBUTES)
            and info.st_nlink == 1 and info.st_size <= MAX_BYTES)


def _same(before: os.stat_result, after: os.stat_result) -> bool:
    return (_safe_file(after) and os.path.samestat(before, after)
            and before.st_mtime_ns == after.st_mtime_ns and before.st_size == after.st_size)


def _read(item: Path, original: os.stat_result, allowed: Callable[[], bool]) -> bytes | None:
    if not _safe_file(original) or not allowed():
        return None
    with item.open("rb") as stream:
        if not _same(original, os.fstat(stream.fileno())):
            return None
        data = stream.read(original.st_size)
    return data if len(data) == original.st_size else None


def _eligible(item: Path, folder: Path) -> bool:
    if item.parent != folder or not portable_name(item.stem):
        return False
    if item.suffix.casefold() in {".zip", ".tmp", ".part", ".crdownload", ".download"}:
        return False
    return not item.suffix or item.suffix[1:].isalnum()


def _inside_home(folder: Path) -> bool:
    home = Path.home()
    return folder != home and folder.is_relative_to(home) and folder.resolve() == home.resolve() / folder.relative_to(home)


def _zip(folder: Path, selection: Selection, allowed: Callable[[], bool]) -> bool:
    if not allowed() or not (chosen := selection()):
        return False
    item = chosen[1]
    if not _eligible(item, folder) or not _inside_home(folder):
        return False
    original = item.lstat()
    data = _read(item, original, allowed)
    if data is None or not allowed():
        return False
    return _publish(chosen, original, data, selection, allowed)


def _publish(chosen: tuple[int, Path], original: os.stat_result, data: bytes, selection: Selection, allowed: Callable[[], bool]) -> bool:
    item = chosen[1]
    with TemporaryDirectory(dir=item.parent) as stage:
        pending = Path(stage) / "pending"
        with ZipFile(pending, "x", ZIP_DEFLATED) as archive:
            archive.writestr(item.name, data)
        if not allowed() or selection() != chosen or not _inside_home(item.parent):
            return False
        if not _same(original, item.lstat()) or not allowed():
            return False
        item.with_suffix(".zip").hardlink_to(pending)
    return True


def archiver(folder: Path, selection: Selection) -> FolderOpener:
    return lambda _, allowed: _zip(folder, selection, allowed)


def _windows(key: str, allowed: Callable[[], bool]) -> bool:
    folder = windows_folders.downloads()
    return folder is not None and archiver(folder, _explorer)(key, allowed)


def for_platform(platform: str) -> FolderOpener | None:
    return _windows if platform == "win32" else None
