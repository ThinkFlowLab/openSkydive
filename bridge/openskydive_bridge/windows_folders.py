"""Look up Windows known folders and select a file without opening it."""

import ctypes
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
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


@contextmanager
def _parsed(path: Path, allowed: Callable[[], bool]) -> Iterator[ctypes.c_void_p | None]:
    item = ctypes.c_void_p()
    try:
        if allowed() and ctypes.windll.shell32.SHParseDisplayName(str(path), None, ctypes.byref(item), 0, None) == 0:
            yield item if item.value else None
        else:
            yield None
    finally:
        if item.value:
            ctypes.windll.ole32.CoTaskMemFree(item)


def select_item(path: Path, allowed: Callable[[], bool]) -> bool:
    shell = ctypes.windll.shell32
    ole = ctypes.windll.ole32
    if ole.CoInitializeEx(None, 2) not in (0, 1):
        return False
    try:
        with _parsed(path, allowed) as item:
            if item is None:
                return False
            with _parsed(path.parent, allowed) as folder:
                if folder is None:
                    return False
                shell.ILFindLastID.restype = ctypes.c_void_p
                child = shell.ILFindLastID(item)
                if not child or not allowed():
                    return False
                children = (ctypes.c_void_p * 1)(child)
                return shell.SHOpenFolderAndSelectItems(folder, 1, children, 0) == 0
    finally:
        ole.CoUninitialize()
