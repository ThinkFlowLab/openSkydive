"""Where a window is on the screen: its place and size, asked from the system and never from the app."""

import ctypes
import sys
from collections.abc import Callable

from . import x11
from .foreground import _user32
from .instant import _mac_cg_handles

Place = tuple[float, float, float, float]
Reader = Callable[[int], Place | None]
_THIS_WINDOW = 8  # kCGWindowListOptionIncludingWindow


class _Rect(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MacRect(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double), ("w", ctypes.c_double), ("h", ctypes.c_double)]


def mac_place(window: int) -> Place | None:
    handles = _mac_cg_handles()
    if handles is None:
        return None
    cg, cf = handles["cg"], handles["cf"]
    cg.CGRectMakeWithDictionaryRepresentation.restype = ctypes.c_bool
    cg.CGRectMakeWithDictionaryRepresentation.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MacRect)]
    listed = cg.CGWindowListCopyWindowInfo(_THIS_WINDOW, window)
    if not listed:
        return None
    try:
        if cf.CFArrayGetCount(listed) != 1:
            return None
        bounds, rect = cf.CFDictionaryGetValue(cf.CFArrayGetValueAtIndex(listed, 0), handles["k_bounds"]), _MacRect()
        found = bounds and cg.CGRectMakeWithDictionaryRepresentation(bounds, ctypes.byref(rect))
        return (rect.x, rect.y, rect.w, rect.h) if found else None
    finally:
        cf.CFRelease(listed)


def windows_place(user32: ctypes.CDLL, window: int) -> Place | None:
    rect = _Rect()
    user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Rect)]
    user32.GetWindowRect.restype = ctypes.c_int
    if not user32.GetWindowRect(window, ctypes.byref(rect)):
        return None
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def for_platform(platform: str) -> Reader | None:
    if platform == "darwin":
        return mac_place
    if platform == "win32":
        user32 = _user32()
        return None if user32 is None else lambda window: windows_place(user32, window)
    display = x11.open_display() if platform.startswith("linux") else None
    return None if display is None else display.place
