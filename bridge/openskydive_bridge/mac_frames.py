"""Where windows and displays are on a Mac, in points. macOS gives this to every process without a permission."""

import ctypes
from collections.abc import Iterator
from contextlib import contextmanager

from . import instant

Box = tuple[int, int, int, int]
_THIS_WINDOW = 8  # kCGWindowListOptionIncludingWindow
_ABOVE = 2  # kCGWindowListOptionOnScreenAboveWindow
_DIALOG_LAYERS = (0, 8)  # normal windows and modal dialogs, not palettes, menus or tooltips
_DOUBLE = 6  # kCFNumberFloat64Type
_MOST_DISPLAYS = 16
_GRAPHICS = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"


class _Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_double) for name in ("x", "y", "width", "height")]


def _box(rect: _Rect) -> Box:
    return round(rect.x), round(rect.y), round(rect.x + rect.width), round(rect.y + rect.height)


def displays() -> tuple[Box, ...]:
    handles = instant._mac_cg_handles()
    if handles is None:
        return ()
    graphics, found, count = handles["cg"], (ctypes.c_uint32 * _MOST_DISPLAYS)(), ctypes.c_uint32()
    graphics.CGDisplayBounds.argtypes = [ctypes.c_uint32]
    graphics.CGDisplayBounds.restype = _Rect
    if graphics.CGGetActiveDisplayList(_MOST_DISPLAYS, found, ctypes.byref(count)):
        return ()
    return tuple(sorted(_box(graphics.CGDisplayBounds(each)) for each in found[:count.value]))


class _Row:
    """What the window server says about one window."""

    def __init__(self, core: ctypes.CDLL, keys: dict[str, int], row: int) -> None:
        self._core, self._keys, self._row = core, keys, row

    def value(self, key: str) -> int | None:
        return self._core.CFDictionaryGetValue(self._row, self._keys[key])

    def number(self, key: str) -> float | None:
        value, number = self.value(key), ctypes.c_double()
        return number.value if value is not None and self._core.CFNumberGetValue(value, _DOUBLE, ctypes.byref(number)) else None

    def box(self) -> Box | None:
        bounds = self.value("k_bounds")
        return _box(_rect(bounds)) if bounds else None


@contextmanager
def _rows(option: int, window: int) -> Iterator[list[_Row]]:
    handles = instant._mac_cg_handles()
    listed = handles["cg"].CGWindowListCopyWindowInfo(option, window) if handles else None
    if not handles or not listed:
        yield []
        return
    core = handles["cf"]
    try:
        yield [_Row(core, handles, core.CFArrayGetValueAtIndex(listed, index)) for index in range(core.CFArrayGetCount(listed))]
    finally:
        core.CFRelease(listed)


def on_screen(window: int) -> bool:
    with _rows(_THIS_WINDOW, window) as rows:
        return any(row.value("k_onscreen") for row in rows)


def frame(window: int) -> Box | None:
    """None for a closed window, a minimized one, and one on its way to or from full screen."""
    with _rows(_THIS_WINDOW, window) as rows:
        return rows[0].box() if rows else None


def covered(window: int) -> bool:
    """Whether the same app shows a window or a dialog of any size above this one."""
    with _rows(_THIS_WINDOW, window) as this, _rows(_ABOVE, window) as above:
        apps = [row.number("k_pid") for row in this]
        return any(row.number("k_pid") in apps and row.number("k_layer") in _DIALOG_LAYERS and _visible(row) for row in above)


def _visible(row: _Row) -> bool:
    box = row.box()
    if box is None or not row.number("k_alpha"):
        return False
    left, top, right, bottom = box
    return any(left < each[2] and right > each[0] and top < each[3] and bottom > each[1] for each in displays())


def _rect(bounds: int) -> _Rect:
    graphics, rect = ctypes.CDLL(_GRAPHICS), _Rect()
    graphics.CGRectMakeWithDictionaryRepresentation.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Rect)]
    graphics.CGRectMakeWithDictionaryRepresentation.restype = ctypes.c_bool
    if not graphics.CGRectMakeWithDictionaryRepresentation(bounds, ctypes.byref(rect)):
        raise OSError("Cannot read the place of a window")
    return rect
