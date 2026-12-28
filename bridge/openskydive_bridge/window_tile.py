"""Move one foreground window inside a Windows work area."""

import ctypes
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass
from functools import partial
from threading import Lock

from . import app_switch, foreground
from .computer_media import settled

Box = tuple[int, int, int, int]
Layout = tuple[Box, ...]
_SW_FLAGS = 0x4000 | 0x0200 | 0x0010 | 0x0004  # Queue without activating or reordering windows.


class _Monitor(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("screen", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


def declare(user: ctypes.CDLL) -> None:
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Monitor)]
    user.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, ctypes.c_void_p, wintypes.LPARAM]
    user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *([ctypes.c_int] * 4), wintypes.UINT]


def _box(rect: wintypes.RECT) -> Box:
    return rect.left, rect.top, rect.right, rect.bottom


def bounds(user: ctypes.CDLL, handle: int) -> Box:
    rect = wintypes.RECT()
    if not user.GetWindowRect(handle, ctypes.byref(rect)):
        raise OSError("Cannot locate the window")
    return _box(rect)


def workspaces(user: ctypes.CDLL) -> Layout:
    areas = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, ctypes.c_void_p, wintypes.LPARAM)
    def collect(monitor: int, dc: int, rect: int, data: int) -> bool:
        info = _Monitor(ctypes.sizeof(_Monitor))
        if not user.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return False
        areas.append(_box(info.work))
        return True

    if not user.EnumDisplayMonitors(None, None, collect, 0):
        raise OSError("Cannot enumerate work areas")
    return tuple(sorted(areas))


def place(user: ctypes.CDLL, handle: int, box: Box) -> bool:
    x, y, right, bottom = box
    return bool(user.SetWindowPos(handle, None, x, y, right - x, bottom - y, _SW_FLAGS))


def _contains(area: Box, box: Box) -> bool:
    x, y, right, bottom = area
    return x <= box[0] < box[2] <= right and y <= box[1] < box[3] <= bottom


def _across(area: Box, other: Box, box: Box) -> Box | None:
    width, height = box[2] - box[0], box[3] - box[1]
    x = min(other[2] - width, other[0] + box[0] - area[0])
    y = min(other[3] - height, other[1] + box[1] - area[1])
    target = x, y, x + width, y + height
    return target if _contains(other, target) else None


@dataclass(frozen=True)
class Position:
    active: tuple[str, str]
    handle: int
    box: Box
    layout: Layout

    def destination(self, kind: str) -> Box | None:
        matches = [area for area in self.layout if _contains(area, self.box)]
        if len(matches) != 1:
            return None
        area = matches[0]
        x, y, right, bottom = area
        middle = (x + right) // 2
        if kind == "left":
            return x, y, middle, bottom
        if kind == "right":
            return middle, y, right, bottom
        if kind == "other" and len(self.layout) == 2:
            return _across(area, next(a for a in self.layout if a != area), self.box)
        return None


class Moves:
    def __init__(self, user: ctypes.CDLL, eligible: Callable[[int], bool]) -> None:
        self._user = user
        self._eligible = eligible
        self._undo: tuple[Position, Box] | None = None
        self._lock = Lock()

    def _read(self) -> Position | None:
        active = foreground.shortcut_window()
        if active is None:
            return None
        handle = int(active[1].split(":")[1])
        if self._user.IsZoomed(handle) or not self._eligible(handle):
            return None
        return Position(active, handle, bounds(self._user, handle), workspaces(self._user))

    def resolve(self, kind: str) -> app_switch.Switch | None:
        try:
            before = self._read()
        except OSError:
            return None
        if before is None:
            return None
        undo = self._undo
        target = undo[1] if kind == "back" and undo and undo[0] == before else before.destination(kind)
        if target is None or target == before.box:
            return None
        return partial(self._move, before, target, kind == "back")

    def _current(self, before: Position, target: Box, undo: bool) -> bool:
        if undo and self._undo != (before, target):
            return False
        return self._read() == before and foreground.shortcut_window() == before.active

    def _move(self, before: Position, target: Box, undo: bool, allowed: Callable[[], bool]) -> bool:
        with self._lock:
            try:
                if not allowed() or not self._current(before, target, undo) or not allowed():
                    return False
                self._undo = None
                if not place(self._user, before.handle, target):
                    return False
                after = Position(before.active, before.handle, target, before.layout)
                if not settled(lambda: bounds(self._user, before.handle) == target) or self._read() != after:
                    return False
                if not undo:
                    self._undo = after, before.box
                return True
            except OSError:
                return False
