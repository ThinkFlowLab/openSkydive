"""Look up Windows known folders and select a file without opening it."""

import ctypes
import os
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

SKIP_ATTRIBUTES = (
    stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_TEMPORARY
    | stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE
)
_DOWNLOADS = UUID("374DE290-123F-4565-9164-39C4925E467B").bytes_le


def known_folder(identifier: bytes, flags: int, name: str) -> Path:
    found = ctypes.c_void_p()
    folder = ctypes.create_string_buffer(identifier)
    try:
        if ctypes.windll.shell32.SHGetKnownFolderPath(folder, flags, None, ctypes.byref(found)) != 0 or not found.value:
            raise OSError(f"{name} folder unavailable")
        return Path(ctypes.wstring_at(found.value))
    finally:
        if found.value:
            ctypes.windll.ole32.CoTaskMemFree(found)


def downloads() -> Path | None:
    path = known_folder(_DOWNLOADS, 0, "Downloads")
    home = Path.home()
    return path if path != home and path.is_relative_to(home) and ".." not in path.parts else None


def select_item(path: Path, allowed: Callable[[], bool]) -> bool:
    shell = ctypes.windll.shell32
    ole = ctypes.windll.ole32
    if ole.CoInitializeEx(None, 2) not in (0, 1):
        return False
    item = ctypes.c_void_p()
    try:
        if not allowed():
            return False
        if shell.SHParseDisplayName(str(path), None, ctypes.byref(item), 0, None) != 0 or not item.value:
            return False
        return allowed() and shell.SHOpenFolderAndSelectItems(item, 0, None, 0) == 0
    finally:
        if item.value:
            ole.CoTaskMemFree(item)
        ole.CoUninitialize()


def select_screenshot(path: Path, allowed: Callable[[], bool]) -> bool:
    if not allowed():
        return False
    command = [sys.executable, "-I", str(Path(__file__).with_name("explorer_selection.py"))]
    started = time.monotonic()
    with subprocess.Popen(command, env=dict(os.environ, OPENSKYDIVE_IMAGE=str(path)), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=None, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as task:
        deadline = threading.Timer(2.9, task.kill)
        deadline.start()
        try:
            assert task.stdin is not None and task.stdout is not None
            for stage in (b"open", b"select"):
                reply = task.stdout.readline().strip()
                print("Stage", stage, reply == stage, time.monotonic()-started, task.poll())
                if reply != stage or not allowed():
                    task.kill()
                    return False
                task.stdin.write(b"go\n")
                task.stdin.flush()
            code = task.wait()
            print("Finish", code, time.monotonic()-started)
            return code == 0
        finally:
            deadline.cancel()
