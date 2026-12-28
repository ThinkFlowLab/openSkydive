"""Change the size of one ordinary foreground window on Windows."""

import ctypes
import re
from collections.abc import Callable
from ctypes import wintypes
from functools import partial

from . import app_switch, foreground, instant
from .computer_media import settled

_REQUESTS = {
    "minimize": re.compile(r"minimi[sz]e(?: this| this window| the window)?|最小化(?:当前窗口|窗口)?"),
    "maximize": re.compile(r"maximi[sz]e(?: this| this window| the window)?|最大化(?:当前窗口|窗口)?"),
    "restore": re.compile(r"restore (?:the|this) window|还原(?:当前)?窗口"),
}
_SHOW = {"minimize": 6, "maximize": 3, "restore": foreground.SW_RESTORE}
_BOX = {"minimize": 0x20000, "maximize": 0x10000, "restore": 0x10000}


def requested(text: str) -> str | None:
    command = (instant.whole_command(text) or "").casefold()
    return next((kind for kind, pattern in _REQUESTS.items() if pattern.fullmatch(command)), None)


def _same_process(user: ctypes.CDLL, handle: int, pid: int) -> bool:
    current = wintypes.DWORD()
    user.GetWindowThreadProcessId(handle, ctypes.byref(current))
    return current.value == pid


def _eligible(user: ctypes.CDLL, handle: int, kind: str) -> bool:
    if user.GetWindow(handle, foreground.GW_OWNER) or not user.IsWindowEnabled(handle) or not user.IsWindowVisible(handle):
        return False
    if not foreground.instant_window(user, handle, foreground.is_cloaked):
        return False
    style = user.GetWindowLongW(handle, -16)
    return style & _BOX[kind] != 0 and (kind != "restore" or bool(user.IsZoomed(handle)))


def _reached(user: ctypes.CDLL, handle: int, kind: str) -> bool:
    if kind == "minimize":
        return bool(user.IsIconic(handle))
    return not user.IsIconic(handle) and bool(user.IsZoomed(handle)) == (kind == "maximize")


def resolve(user: ctypes.CDLL, kind: str) -> app_switch.Switch | None:
    active = foreground.shortcut_window()
    if not active:
        return None
    pid, handle = map(int, active[1].split(":"))
    try:
        if not _eligible(user, handle, kind):
            return None
    except OSError:
        return None

    return partial(_change, user, kind, active, pid, handle)


def _change(user: ctypes.CDLL, kind: str, active: tuple[str, str], pid: int, handle: int, allowed: Callable[[], bool]) -> bool:
    try:
        if not allowed() or not _eligible(user, handle, kind):
            return False
        if foreground.shortcut_window() != active or not allowed():
            return False
        if not user.ShowWindowAsync(handle, _SHOW[kind]):
            return False
        return settled(lambda: _reached(user, handle, kind)) and _same_process(user, handle, pid)
    except OSError:
        return False


def for_platform(system: str) -> app_switch.Resolver | None:
    if system != "win32":
        return None
    user, kernel = foreground._user32(), foreground._kernel32()
    if user is None or kernel is None:
        return None
    foreground._declare_show(user, kernel)
    user.IsZoomed.argtypes = [wintypes.HWND]
    user.IsZoomed.restype = wintypes.BOOL
    user.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user.ShowWindowAsync.restype = wintypes.BOOL
    return partial(resolve, user)
