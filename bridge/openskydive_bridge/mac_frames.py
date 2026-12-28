"""Where windows and displays are on a Mac, in points. macOS gives this to every process without a permission."""

import ctypes
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from . import instant

Box = tuple[int, int, int, int]
_THIS_WINDOW = 8  # kCGWindowListOptionIncludingWindow, also for one that is minimized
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


@contextmanager
def _details(window: int) -> Iterator[Callable[[str], int | None]]:
    """What the window server says about one window, also about a minimized one. Nothing about a closed one."""
    handles = instant._mac_cg_handles()
    rows = handles["cg"].CGWindowListCopyWindowInfo(_THIS_WINDOW, window) if handles else None
    if not handles or not rows:
        yield lambda key: None
        return
    core = handles["cf"]
    try:
        row = core.CFArrayGetValueAtIndex(rows, 0) if core.CFArrayGetCount(rows) else None
        yield lambda key: core.CFDictionaryGetValue(row, handles[key]) if row else None
    finally:
        core.CFRelease(rows)


def on_screen(window: int) -> bool:
    with _details(window) as value:
        return bool(value("k_onscreen"))


def frame(window: int) -> Box | None:
    with _details(window) as value:
        bounds = value("k_bounds")
        return _box(_rect(bounds)) if bounds else None


def _rect(bounds: int) -> _Rect:
    graphics, rect = ctypes.CDLL(_GRAPHICS), _Rect()
    graphics.CGRectMakeWithDictionaryRepresentation.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Rect)]
    graphics.CGRectMakeWithDictionaryRepresentation.restype = ctypes.c_bool
    if not graphics.CGRectMakeWithDictionaryRepresentation(bounds, ctypes.byref(rect)):
        raise OSError("Cannot read the place of a window")
    return rect
