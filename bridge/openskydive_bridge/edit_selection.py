"""The selected text of a classic Windows text box, which tells UI Automation what it holds and not what is selected."""

import ctypes
from ctypes import byref, c_ulong, c_void_p, wintypes

from .foreground import _class_name

_STYLE, _PASSWORD = -16, 0x20
_GET_SELECTION, _LENGTH, _GET_TEXT = 0xB0, 0x0E, 0x0D
_NOT_IF_HUNG, _ANSWERS_WITHIN_MS = 2, 1000


class _Threads(ctypes.Structure):  # GUITHREADINFO
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD), ("active", c_void_p), ("focus", c_void_p), ("capture", c_void_p),
                ("menu", c_void_p), ("moving", c_void_p), ("caret", c_void_p), ("place", wintypes.RECT)]


def _asked(user32: ctypes.CDLL, window: int, message: int, first: object, second: object) -> int | None:
    result = c_void_p()
    said = user32.SendMessageTimeoutW(c_void_p(window), message, first, second, _NOT_IF_HUNG, _ANSWERS_WITHIN_MS, byref(result))
    return (result.value or 0) if said else None


def selected_in_edit(user32: ctypes.CDLL) -> str | None:
    """"" when nothing is. None: the keyboard is in no such box, it is one for a password, or its program does not answer."""
    threads = _Threads(size=ctypes.sizeof(_Threads))
    if not user32.GetGUIThreadInfo(0, byref(threads)) or not (box := threads.focus) or _class_name(user32, c_void_p(box)) != "Edit":
        return None
    if user32.GetWindowLongW(c_void_p(box), _STYLE) & _PASSWORD:
        return None
    start, end = c_ulong(), c_ulong()
    length = _asked(user32, box, _LENGTH, None, None)
    if length is None or _asked(user32, box, _GET_SELECTION, byref(start), byref(end)) is None:
        return None
    words = ctypes.create_unicode_buffer(length + 1)
    if _asked(user32, box, _GET_TEXT, c_void_p(length + 1), words) is None:
        return None
    return words.value.encode("utf-16-le")[start.value * 2:end.value * 2].decode("utf-16-le", "replace")
