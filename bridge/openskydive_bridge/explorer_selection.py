"""Verify the selected screenshot in Explorer in a separate COM apartment."""

from __future__ import annotations

import ctypes
import json
import os
from ctypes import wintypes
import sys
import time
from collections.abc import Callable
from pathlib import Path

if sys.platform == "win32":
    from win32com.client import CDispatch, Dispatch


def _find(app: CDispatch, folder: str) -> list[CDispatch]:
    return [window for window in app.Windows()
             if Path(window.FullName).name.casefold() == "explorer.exe" and window.Document.Folder.Self.Path == folder]


def show(app: CDispatch, image: Path, permit: Callable[[str], bool]) -> bool:
    folder = str(image.parent)
    if not permit("open"):
        return False
    app.Open(folder)
    deadline = time.monotonic() + 2
    while not (views := _find(app, folder)):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.04)
    if len(views) != 1:
        return False
    return _refresh(views[0], image, permit, deadline)


def _refresh(window: CDispatch, image: Path, permit: Callable[[str], bool], deadline: float) -> bool:
    folder = str(image.parent)
    if not permit("refresh") or window.Document.Folder.Self.Path != folder or time.monotonic() >= deadline:
        return False
    window.Refresh()
    while window.Busy:
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.04)
    return _select(window.Document, image, permit, deadline)


def _select(view: CDispatch, image: Path, permit: Callable[[str], bool], deadline: float) -> bool:
    item = view.Folder.ParseName(image.name)
    if item is None or item.Path != str(image) or not permit("select"):
        return False
    if view.Folder.Self.Path != str(image.parent) or time.monotonic() >= deadline:
        return False
    view.SelectItem(item, 29)
    return _confirmed(view, image, deadline)


def _confirmed(view: CDispatch, image: Path, deadline: float) -> bool:
    while view.Folder.Self.Path == str(image.parent):
        selected = view.SelectedItems()
        item = selected.Item(0) if selected.Count == 1 else None
        if item is not None and item.Path == str(image):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.04)
    return False


def _permit(stage: str) -> bool:
    print(stage, flush=True)
    return sys.stdin.readline().strip() == "go"


def chosen(app: CDispatch, active: Callable[[], int]) -> tuple[int, str] | None:
    window = active()
    views = [view for view in app.Windows() if view.HWND == window and Path(view.FullName).name.casefold() == "explorer.exe"]
    if not window or len(views) != 1:
        return None
    document = views[0].Document
    selected = document.SelectedItems()
    if selected.Count != 1:
        return None
    path = selected.Item(0).Path
    if str(Path(path).parent) != document.Folder.Self.Path or active() != window:
        return None
    return window, path


if __name__ == "__main__":
    if sys.argv[1:] == ["--selected"]:
        active = ctypes.windll.user32.GetForegroundWindow
        active.restype = wintypes.HWND
        print(json.dumps(chosen(Dispatch("Shell.Application"), active)))
        sys.exit(0)
    sys.exit(0 if show(Dispatch("Shell.Application"), Path(os.environ["OPENSKYDIVE_IMAGE"]), _permit) else 1)
