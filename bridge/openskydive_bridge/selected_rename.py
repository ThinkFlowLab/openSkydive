"""Rename one selected download without changing its extension or replacing another file."""

import ctypes
import os
import sys
from collections.abc import Callable
from pathlib import Path

from . import selected_zip, windows_folders
from .computer_folders import FolderOpener, portable_name

if sys.platform == "win32":
    import msvcrt
    import pywintypes
    import win32con
    import win32file


_FILE_RENAME_INFO = 3
_OPEN_REPARSE_POINT = 0x00200000


class _Name(ctypes.Structure):
    _fields_ = [("replace", ctypes.c_uint32), ("root", ctypes.c_void_p),
                ("length", ctypes.c_uint32), ("first", ctypes.c_uint16)]


def _rename(handle: int, target: Path) -> None:
    encoded = str(target).encode("utf-16-le")
    buffer = ctypes.create_string_buffer(ctypes.sizeof(_Name) + len(encoded))
    info = _Name.from_buffer(buffer)
    info.length = len(encoded)
    ctypes.memmove(ctypes.addressof(info) + _Name.first.offset, encoded, len(encoded))
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    if not kernel.SetFileInformationByHandle(ctypes.c_void_p(handle), _FILE_RENAME_INFO, buffer, ctypes.sizeof(buffer)):
        raise ctypes.WinError(ctypes.get_last_error())


def _opener(path: str, flags: int) -> int:
    try:
        handle = win32file.CreateFile(path, win32con.GENERIC_READ | win32con.DELETE, win32con.FILE_SHARE_READ,
                                      None, win32con.OPEN_EXISTING, _OPEN_REPARSE_POINT, None)
    except pywintypes.error as error:
        raise OSError("Unable to open the selected file for renaming") from error
    fd = msvcrt.open_osfhandle(int(handle), flags)
    handle.Detach()
    return fd


def move(item: Path, target: Path, original: os.stat_result, allowed: Callable[[], bool]) -> bool:
    with open(item, "rb", opener=_opener) as stream:
        if not selected_zip._inside_home(item.parent) or not selected_zip._same(original, os.fstat(stream.fileno())):
            return False
        handle = msvcrt.get_osfhandle(stream.fileno())
        if not allowed():
            return False
        _rename(handle, target)
        return True


def _checked(chosen: tuple[int, Path], name: str, selection: selected_zip.Selection, allowed: Callable[[], bool]) -> bool:
    item = chosen[1]
    target = item.with_stem(name)
    original = item.lstat()
    if not selected_zip._safe_file(original) or os.path.lexists(target):
        return False
    if not allowed() or selection() != chosen or not selected_zip._same(original, item.lstat()):
        return False
    return allowed() and move(item, target, original, allowed)


def renamer(folder: Path, selection: selected_zip.Selection) -> FolderOpener:
    def rename(name: str, allowed: Callable[[], bool]) -> bool:
        if not portable_name(name) or not allowed() or not (chosen := selection()):
            return False
        item = chosen[1]
        if not selected_zip._eligible(item, folder) or not selected_zip._inside_home(folder):
            return False
        return _checked(chosen, name, selection, allowed)

    return rename


def _windows(name: str, allowed: Callable[[], bool]) -> bool:
    folder = windows_folders.downloads()
    return folder is not None and renamer(folder, selected_zip._explorer)(name, allowed)


def for_platform(platform: str) -> FolderOpener | None:
    return _windows if platform == "win32" else None
