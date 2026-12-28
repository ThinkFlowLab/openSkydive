"""Move one foreground window inside a Windows work area."""

import ctypes
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from functools import partial
from threading import Lock

from . import app_switch, foreground
from .computer_media import settled

Box = tuple[int, int, int, int]
Layout = tuple[Box, ...]
_SW_FLAGS = 0x4000 | 0x0200 | 0x0010 | 0x0004  # Queue without activating or reordering windows.
_PER_MONITOR_V2 = -4
_VISIBLE_FRAME = 9  # DWMWA_EXTENDED_FRAME_BOUNDS leaves out the invisible resize borders that GetWindowRect counts.
_SLACK = 2  # Windows rounds the pixels of an app that does not scale itself.


class _Monitor(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("screen", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


def declare(user: ctypes.CDLL) -> None:
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Monitor)]
    user.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, ctypes.c_void_p, wintypes.LPARAM]
    user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *([ctypes.c_int] * 4), wintypes.UINT]
    user.SetThreadDpiAwarenessContext.argtypes = [wintypes.HANDLE]
    user.SetThreadDpiAwarenessContext.restype = wintypes.HANDLE


@contextmanager
def physical_pixels(user: ctypes.CDLL) -> Iterator[None]:
    """Without this, Windows gives this process the coordinates of an unscaled screen."""
    before = user.SetThreadDpiAwarenessContext(_PER_MONITOR_V2)
    if not before:
        raise OSError("Cannot read physical pixels")
    try:
        yield
    finally:
        user.SetThreadDpiAwarenessContext(before)


def _box(rect: wintypes.RECT) -> Box:
    return rect.left, rect.top, rect.right, rect.bottom


def bounds(handle: int) -> Box:
    rect = wintypes.RECT()
    foreground.window_attribute(handle, _VISIBLE_FRAME, rect)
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


def place(user: ctypes.CDLL, handle: int, box: Box) -> None:
    """Put the visible frame at ``box``."""
    rect = wintypes.RECT()
    if not user.GetWindowRect(handle, ctypes.byref(rect)):
        raise OSError("Cannot locate the window")
    x, y, right, bottom = (edge + outer - seen for edge, outer, seen in zip(box, _box(rect), bounds(handle)))
    if not user.SetWindowPos(handle, None, x, y, right - x, bottom - y, _SW_FLAGS):
        raise OSError("Cannot move the window")


def _near(box: Box, target: Box) -> bool:
    return all(abs(edge - wanted) <= _SLACK for edge, wanted in zip(box, target))


def _holds_middle(area: Box, box: Box) -> bool:
    x, y = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    return area[0] <= x < area[2] and area[1] <= y < area[3]


def _across(area: Box, other: Box, box: Box) -> Box:
    """The same share of the other work area."""
    def edge(index: int) -> int:
        (start, end), (new_start, new_end) = area[index % 2::2], other[index % 2::2]
        return new_start + (box[index] - start) * (new_end - new_start) // (end - start)

    return edge(0), edge(1), edge(2), edge(3)


@dataclass(frozen=True)
class Position:
    active: tuple[str, str]
    handle: int
    box: Box
    layout: Layout

    def destination(self, kind: str) -> Box | None:
        matches = [area for area in self.layout if _holds_middle(area, self.box)]
        if len(matches) != 1:
            return None
        area = matches[0]
        x, y, right, bottom = area
        middle = (x + right) // 2
        match kind:
            case "left":
                return x, y, middle, bottom
            case "right":
                return middle, y, right, bottom
            case "other" if len(self.layout) == 2:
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
        return Position(active, handle, bounds(handle), workspaces(self._user))

    def resolve(self, kind: str, there: bool) -> app_switch.Switch | None:
        """The move, or with ``there`` the check that the window is in that half already."""
        try:
            with physical_pixels(self._user):
                before = self._read()
        except OSError:
            return None
        if before is None:
            return None
        undo = self._undo
        if kind == "back":
            return partial(self._move, before, undo[1], True) if undo and undo[0] == before else None
        target = before.destination(kind)
        if target is None or _near(before.box, target) != there:
            return None
        return partial(self._stays, before) if there else partial(self._move, before, target, False)

    def _stays(self, before: Position, allowed: Callable[[], bool]) -> bool:
        with physical_pixels(self._user):
            return allowed() and self._read() == before

    def _current(self, before: Position, target: Box, undo: bool) -> bool:
        if undo and self._undo != (before, target):
            return False
        return self._read() == before and foreground.shortcut_window() == before.active

    def _arrives(self, handle: int, target: Box, allowed: Callable[[], bool]) -> bool:
        """A screen with other scaling makes the app resize itself once it is there, so it may need a second request."""
        asked_at = last = bounds(handle)
        place(self._user, handle, target)

        def look() -> bool:
            nonlocal asked_at, last
            box = bounds(handle)
            if _near(box, target):
                return True
            if box == last != asked_at and allowed():
                asked_at = box
                place(self._user, handle, target)
            last = box
            return False

        return settled(look)

    def _request(self, before: Position, target: Box, undo: bool, allowed: Callable[[], bool]) -> Position | None:
        """Where the window is afterwards, or None when it did not get to ``target``."""
        with physical_pixels(self._user):
            if not allowed() or not self._current(before, target, undo) or not allowed():
                return None
            self._undo = None
            after = self._read() if self._arrives(before.handle, target, allowed) else None
        same = after and (after.active, after.layout) == (before.active, before.layout) and _near(after.box, target)
        return after if same else None

    def _move(self, before: Position, target: Box, undo: bool, allowed: Callable[[], bool]) -> bool:
        with self._lock:
            try:
                after = self._request(before, target, undo, allowed)
            except OSError:
                return False
            if after and not undo:
                self._undo = after, before.box
            return after is not None
