"""Whose window is on top on this Mac, bringing a process's windows there, and where its app is installed.

An app can have the focus while a window of another one covers it, so the focus alone does not say what the person sees.
The list is WindowServer's own, front to back. Four kinds of windows are looked through: openSkydive's own bar, the clear
sheet the computer-use driver lays right over the window it works in to draw its pointer on (clicks go through it), what
the parts of macOS named here keep over the others (the menu bar, the Dock, a notification, a permission dialog), and what
is too small to be an app's window. Any other program's window counts, one that it keeps over all the others included.
"""

from __future__ import annotations

import ctypes
import os
from collections.abc import Iterable, Iterator
from functools import cache
from typing import NamedTuple

from . import instant

_ON_SCREEN_ONLY, _NO_DESKTOP = 1, 16
_INTEGER, _DOUBLE, _UTF8 = 4, 6, 0x08000100  # kCFNumberSInt64Type, kCFNumberFloat64Type, kCFStringEncodingUTF8
# The programs of macOS that keep a window over every app's. Any other is an app's, also one of macOS that is not known here.
_CORE = "/System/Library/CoreServices/{0}.app/Contents/MacOS/{0}"
_MACOS = {"/System/Library/PrivateFrameworks/SkyLight.framework/Versions/A/Resources/WindowServer",
          *(_CORE.format(name) for name in ("ControlCenter", "Dock", "NotificationCenter", "UserNotificationCenter"))}
# Where every install of the driver has its program; its only other window is the small permission guide.
_DRIVER = "/os_adapter/macos/.build/Jiuwen CUA.app/Contents/MacOS/computer-use-driver"


class Window(NamedTuple):
    owner: str
    pid: int
    layer: int  # 0: an ordinary window; over it: what stays above all of them
    width: float
    height: float
    path: str  # of its program; "" when macOS does not tell


def top_pid(windows: Iterable[Window]) -> int | None:
    """The process whose window is the first that the person sees as an app's."""
    for window in windows:
        own = window.owner.casefold() == instant.OWN_PROGRAM or window.path.endswith(_DRIVER)
        overlay = window.layer != 0 and window.path in _MACOS
        if not own and not overlay and instant._normal_row(window.width, window.height, 0):
            return window.pid
    return None


def on_top(pid: int) -> bool:
    return top_pid(_windows()) == pid


def on_screen(pid: int) -> bool:
    """Whether the process has a window on the screen, covered or not: none that is minimized, hidden or on another Space."""
    return top_pid(window for window in _windows() if window.pid == pid) == pid


class _Serial(ctypes.Structure):
    _fields_ = [("high", ctypes.c_uint32), ("low", ctypes.c_uint32)]


def bring_to_top(pid: int) -> bool:
    """Ask macOS to bring this process and its windows forward; whether it was asked. A process that has quit is an error
    there and is never started again, as Launch Services would do (``mac_activation``). No permission is needed. The calls
    are deprecated, but what replaces them (``NSRunningApplication``) leaves the other app in front when a background
    process asks (``foreground.MacForeground``)."""
    services = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    serial = _Serial()
    return (services.GetProcessForPID(ctypes.c_int32(pid), ctypes.byref(serial)) == 0
            and services.SetFrontProcessWithOptions(ctypes.byref(serial), ctypes.c_uint32(0)) == 0)


@cache
def _services() -> tuple[ctypes.CDLL, ctypes.CDLL]:
    """Launch Services and CoreFoundation, for ``installed_at``."""
    services = ctypes.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    pointer, index = ctypes.c_void_p, ctypes.c_long
    for call, result, given in (
            (services.LSCopyApplicationURLsForBundleIdentifier, pointer, [pointer, pointer]),
            (cf.CFStringCreateWithCString, pointer, [pointer, ctypes.c_char_p, ctypes.c_uint32]),
            (cf.CFArrayGetCount, index, [pointer]), (cf.CFArrayGetValueAtIndex, pointer, [pointer, index]),
            (cf.CFURLGetFileSystemRepresentation, ctypes.c_bool, [pointer, ctypes.c_bool, ctypes.c_char_p, index]),
            (cf.CFRelease, None, [pointer])):
        call.restype, call.argtypes = result, given
    return services, cf


def installed_at(bundle: str) -> list[str]:
    """Every place macOS knows an app of this bundle identifier at, on any disk; [] when it does not say."""
    services, cf = _services()
    name = cf.CFStringCreateWithCString(None, bundle.encode(), _UTF8)
    if not name:
        return []
    found = services.LSCopyApplicationURLsForBundleIdentifier(name, None)
    cf.CFRelease(name)
    if not found:
        return []
    try:
        paths = []
        for index in range(cf.CFArrayGetCount(found)):
            path = ctypes.create_string_buffer(4096)
            if not cf.CFURLGetFileSystemRepresentation(cf.CFArrayGetValueAtIndex(found, index), True, path, len(path)):
                return []
            paths.append(os.fsdecode(path.value))
        return paths
    finally:
        cf.CFRelease(found)


@cache
def _libproc() -> ctypes.CDLL:
    return ctypes.CDLL("/usr/lib/libproc.dylib")


def _program(pid: int) -> str:
    path = ctypes.create_string_buffer(4096)
    return path.value.decode("utf-8", "replace") if _libproc().proc_pidpath(pid, path, len(path)) > 0 else ""


def _windows() -> Iterator[Window]:
    handles = instant._mac_cg_handles()
    if handles is None:
        return
    cg, cf = handles["cg"], handles["cf"]

    def number(row, key: str, kind: int = _INTEGER) -> float | None:
        value = cf.CFDictionaryGetValue(row, handles[key])
        out = ctypes.c_int64() if kind == _INTEGER else ctypes.c_double()
        return out.value if value and cf.CFNumberGetValue(value, kind, ctypes.byref(out)) else None

    rows = cg.CGWindowListCopyWindowInfo(_ON_SCREEN_ONLY | _NO_DESKTOP, 0)
    if not rows:
        return
    try:
        for index in range(cf.CFArrayGetCount(rows)):
            row = cf.CFArrayGetValueAtIndex(rows, index)
            bounds = cf.CFDictionaryGetValue(row, handles["k_bounds"])
            if not bounds or number(row, "k_alpha", _DOUBLE) == 0:
                continue
            owner, name = ctypes.create_string_buffer(1024), cf.CFDictionaryGetValue(row, handles["k_owner"])
            if name:
                cf.CFStringGetCString(name, owner, len(owner), _UTF8)
            pid, layer = number(row, "k_pid") or 0, number(row, "k_layer") or 0
            yield Window(owner.value.decode("utf-8", "replace").strip(), pid, layer, number(bounds, "k_width", _DOUBLE) or 0,
                         number(bounds, "k_height", _DOUBLE) or 0, _program(pid))
    finally:
        cf.CFRelease(rows)
