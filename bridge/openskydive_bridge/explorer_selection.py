"""Verify the selected screenshot in Explorer in a separate COM apartment."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

if sys.platform == "win32":
    from win32com.client import CDispatch, Dispatch


def _find(app: CDispatch, folder: str) -> list[CDispatch]:
    return [window.Document for window in app.Windows()
             if Path(window.FullName).name.casefold() == "explorer.exe" and window.Document.Folder.Self.Path == folder]


def show(app: CDispatch, image: Path, permit: Callable[[str], bool]) -> bool:
    folder = str(image.parent)
    print("Reached show", file=sys.stderr, flush=True)
    if not permit("open"):
        return False
    app.Open(folder)
    deadline = time.monotonic() + 2
    print("After open", file=sys.stderr, flush=True)
    while not (views := _find(app, folder)):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.04)
    print("Views", len(views), file=sys.stderr, flush=True)
    if len(views) != 1:
        return False
    view = views[0]
    item = view.Folder.ParseName(image.name)
    if item is None or item.Path != str(image) or not permit("select"):
        return False
    if view.Folder.Self.Path != folder:
        return False
    view.SelectItem(item, 29)
    selected = view.SelectedItems()
    print("Count", selected.Count, file=sys.stderr, flush=True)
    return selected.Count == 1 and selected.Item(0).Path == str(image)


def _permit(stage: str) -> bool:
    print(stage, flush=True)
    return sys.stdin.readline().strip() == "go"


if __name__ == "__main__":
    sys.exit(0 if show(Dispatch("Shell.Application"), Path(os.environ["OPENSKYDIVE_IMAGE"]), _permit) else 1)
