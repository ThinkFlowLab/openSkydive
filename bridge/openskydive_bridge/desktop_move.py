"""One confirmed Windows move into a new Desktop folder. Never infer files from a selection."""

import os
import re
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

from . import selected_rename, selected_zip, windows_folders
from .computer_folders import _create_inside, portable_name

_DESKTOP = UUID("B4BFCC3A-DB2C-424C-B029-7FE99A87C641").bytes_le
_EN = re.compile(r"on the desktop,? (?:create|make) a folder (?:named |called )?([\w-]+) and move "
                 r"(?:(?:these |the )?(?:(two|three|four|five) )?files (?:in)?to it: *(.+)|(.+) (?:in)?to it)\.?", re.I)
_ZH = re.compile(r"请?在桌面上?(?:新建|创建)(?:一个)?(?:名为)?([\w-]+?)的?文件夹[，,]?并?[把将](.+?)(?:移动|移)到(?:该文件夹|里面|其中)里?。?")


def parse(words: str) -> tuple[str, list[str]] | None:
    if len(words) > 240 or "\n" in words:
        return None
    if match := _EN.fullmatch(words):
        folder, count, after, before = match.groups()
        names = re.split(r",? and |, *", (after or before).removesuffix("."))
        if count and len(names) != ("two", "three", "four", "five").index(count.lower()) + 2:
            return None
    elif match := _ZH.fullmatch(words) or re.fullmatch(
            r"请?在桌面上?(?:新建|创建)(?:一个)?文件夹 *([\w-]+)[，,]并?[把将](.+?)(?:移动|移)到(?:该文件夹|里面|其中)里?。?", words):
        folder, files = match.groups()
        names = re.split(r"[、，,] *", files)
    else:
        return None
    if not portable_name(folder) or not 2 <= len(names) <= 10 or len(set(map(str.casefold, names))) != len(names):
        return None
    for name in names:
        stem, dot, suffix = name.partition(".")
        if not portable_name(stem) or not dot or not suffix.isalnum() or suffix.lower() in {"tmp", "part", "crdownload", "download"}:
            return None
    return folder, names


def move(names: list[str], folder: str, allowed: Callable[[], bool]) -> bool:
    if not allowed():
        return False
    desktop = windows_folders.known_folder(_DESKTOP, 0, "Desktop")
    if ".." in desktop.parts or not selected_zip._inside_home(desktop):
        return False
    sources = [desktop / name for name in names]
    if not portable_name(folder) or not all(selected_zip._eligible(item, desktop) for item in sources):
        return False
    originals = [item.lstat() for item in sources]
    if not all(map(selected_zip._safe_file, originals)):
        return False
    if not _create_inside(desktop, Path.home(), folder, allowed):
        return False
    target = desktop / folder
    created = target.lstat()

    def current() -> bool:
        return allowed() and selected_zip._inside_home(target) and os.path.samestat(created, target.lstat())

    for item, original in zip(sources, originals):
        destination = target / item.name
        if not current() or os.path.lexists(destination) or not selected_rename.move(item, destination, original, current):
            return False
    return current() and all(not os.path.lexists(item) and selected_zip._same(original, (target / item.name).lstat())
                             for item, original in zip(sources, originals))
