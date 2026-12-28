"""Move one foreground window inside a Windows work area."""

import ctypes
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass, replace
from functools import partial
from threading import Lock

from . import app_switch, foreground
from .computer_media import settled

Box = tuple[int, int, int, int]
Layout = tuple[Box, ...]
_SW_FLAGS = 0x4000 | 0x0200 | 0x0010 | 0x0004  # Queue without activating or reordering windows.
_PER_MONITOR_V2 = -4
SW_MAXIMIZE = 3
_VISIBLE_FRAME = 9  # DWMWA_EXTENDED_FRAME_BOUNDS leaves out the invisible resize borders that GetWindowRect counts.
_SLACK = 2  # Windows rounds the pixels of an app that does not scale itself.


class _Monitor(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("screen", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


def declare(user: ctypes.CDLL) -> None:
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Monitor)]
    user.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, ctypes.c_void_p, wintypes.LPARAM]
    user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *([ctypes.c_int] * 4), wintypes.UINT]
    user.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user.ShowWindowAsync.restype = wintypes.BOOL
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


def _shared(area: Box, box: Box) -> int:
    return max(0, min(area[2], box[2]) - max(area[0], box[0])) * max(0, min(area[3], box[3]) - max(area[1], box[1]))


def _maximizes_on(screen: Box, box: Box, layout: Layout) -> Box:
    """``box`` when Windows maximizes a window from there on ``screen``, which needs most of it there. Else it is moved."""
    mine = _shared(screen, box)
    return box if all(mine > _shared(area, box) for area in layout if area != screen) else _inside(screen, box)


def _screen_of(box: Box, layout: Layout) -> Box | None:
    matches = [area for area in layout if _holds_middle(area, box)]
    return matches[0] if len(matches) == 1 else None


def on_one_screen(user: ctypes.CDLL, handles: tuple[int, int]) -> bool:
    declare(user)
    try:
        with physical_pixels(user):
            layout = workspaces(user)
            first, second = (_screen_of(bounds(handle), layout) for handle in handles)
    except OSError:
        return False
    return first is not None and first == second


def _across(area: Box, other: Box, box: Box) -> Box:
    """The same share of the other work area."""
    def edge(index: int) -> int:
        (start, end), (new_start, new_end) = area[index % 2::2], other[index % 2::2]
        return new_start + (box[index] - start) * (new_end - new_start) // (end - start)

    return edge(0), edge(1), edge(2), edge(3)


def _inside(area: Box, box: Box) -> Box:
    """``box`` moved and, where it is too large, cut so that all of it is on this screen."""
    width, height = min(box[2] - box[0], area[2] - area[0]), min(box[3] - box[1], area[3] - area[1])
    x, y = min(max(box[0], area[0]), area[2] - width), min(max(box[1], area[1]), area[3] - height)
    return x, y, x + width, y + height


@dataclass(frozen=True)
class Spot:
    box: Box  # for a maximized window the one it has once restored
    maximized: bool
    screen: Box | None


@dataclass(frozen=True)
class Position:
    active: tuple[str, str]
    handle: int
    box: Box
    maximized: bool
    layout: Layout

    @property
    def screen(self) -> Box | None:
        return _screen_of(self.box, self.layout)

    def destination(self, kind: str, box: Box) -> Box | None:
        """Where ``box``, the place of this window or the one it has once restored, goes from this window's screen."""
        area = self.screen
        if area is None:
            return None
        x, y, right, bottom = area
        middle = (x + right) // 2
        match kind:
            case "left":
                return x, y, middle, bottom
            case "right":
                return middle, y, right, bottom
            case "other" if len(self.layout) == 2:
                other = next(a for a in self.layout if a != area)
                return _across(area, other, _inside(area, box))
        return None


Undo = tuple[Position, Spot]  # where a move left the window, and where it was before


class Moves:
    def __init__(self, user: ctypes.CDLL, eligible: Callable[[int], bool]) -> None:
        self._user = user
        self._eligible = eligible
        self._undo: Undo | None = None
        self._lock = Lock()

    def _read(self) -> Position | None:
        active = foreground.shortcut_window()
        if active is None:
            return None
        handle = int(active[1].split(":")[1])
        if not self._eligible(handle):
            return None
        return Position(active, handle, bounds(handle), bool(self._user.IsZoomed(handle)), workspaces(self._user))

    def resolve(self, kind: str, there: bool) -> app_switch.Switch | None:
        """The move, or with ``there`` the check that the window is in that half already."""
        try:
            with physical_pixels(self._user):
                before = self._read()
        except OSError:
            return None
        return self._planned(before, kind, there) if before else None

    def _planned(self, before: Position, kind: str, there: bool) -> app_switch.Switch | None:
        undo = self._undo
        if kind == "back":
            return partial(self._move, before, kind, undo) if undo and undo[0] == before else None
        target = before.destination(kind, before.box)
        if target is None or (not before.maximized and _near(before.box, target)) != there:
            return None
        return partial(self._stays, before) if there else partial(self._move, before, kind, undo)

    def _stays(self, before: Position, allowed: Callable[[], bool]) -> bool:
        with physical_pixels(self._user):
            return allowed() and self._read() == before

    def _current(self, before: Position) -> bool:
        return self._read() == before and foreground.shortcut_window() == before.active

    def _show(self, handle: int, maximized: bool) -> bool:
        if bool(self._user.IsZoomed(handle)) == maximized:
            return True
        self._user.ShowWindowAsync(handle, SW_MAXIMIZE if maximized else foreground.SW_RESTORE)
        return settled(lambda: bool(self._user.IsZoomed(handle)) == maximized)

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

    def _spot(self, before: Position, restored: Box, kind: str, undo: Undo | None) -> Spot | None:
        if kind == "back":
            return undo[1] if undo else None
        box = before.destination(kind, restored)
        return Spot(box, before.maximized and kind == "other", replace(before, box=box).screen) if box else None

    def _restored(self, before: Position) -> Box | None:
        """The place of the window once it is not maximized, or None when another window or screen came in between."""
        start = self._read() if self._show(before.handle, False) else None
        return start.box if start and (start.active, start.layout) == (before.active, before.layout) else None

    def _ready(self, before: Position, undo: Undo | None, allowed: Callable[[], bool]) -> bool:
        return allowed() and self._undo == undo and self._current(before) and allowed()

    def _reaches(self, before: Position, kind: str, undo: Undo | None, allowed: Callable[[], bool]) -> Undo | None:
        """What undoes this move, or None when the window did not get there."""
        restored = self._restored(before)
        if restored is None:
            return None
        spot = self._spot(before, restored, kind, undo)
        if spot is None or not allowed() or not self._arrives(before.handle, spot.box, allowed):
            return None
        after = self._ends(before, spot, allowed)
        return (after, self._left(before, restored)) if after else None

    def _left(self, before: Position, restored: Box) -> Spot:
        """The place that ``put it back`` returns to."""
        screen = before.screen
        back = _maximizes_on(screen, restored, before.layout) if before.maximized and screen else restored
        return Spot(back, before.maximized, screen)

    def _ends(self, before: Position, spot: Spot, allowed: Callable[[], bool]) -> Position | None:
        """Maximizes the window again where that is wanted, and reads where it is."""
        if not allowed() or not self._show(before.handle, spot.maximized):
            return None
        after = self._read()
        if after is None or (after.active, after.layout) != (before.active, before.layout):
            return None
        return after if after.screen == spot.screen else None

    def _move(self, before: Position, kind: str, undo: Undo | None, allowed: Callable[[], bool]) -> bool:
        with self._lock:
            try:
                with physical_pixels(self._user):
                    if not self._ready(before, undo, allowed):
                        return False
                    self._undo = None
                    moved = self._reaches(before, kind, undo, allowed)
            except OSError:
                return False
            if kind != "back":
                self._undo = moved
            return moved is not None
