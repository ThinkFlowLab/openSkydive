"""The text that is selected in a window on X11 (its PRIMARY selection), which is not the clipboard."""

import ctypes
import select
from ctypes import byref, c_char_p, c_int, c_long, c_uint, c_ulong, c_void_p

from . import x11

LOOKS, LOOK_S = 20, 0.05  # how long the program has for its answer
_SELECTION_NOTIFY = 31
_MOST = 1 << 20  # 32-bit units, 4 MB: what is longer comes in pieces, which are not read
_CLIENT_BITS = 21  # the bits of a window's number below those of the program it belongs to


class _Answer(ctypes.Structure):  # XSelectionEvent
    _fields_ = [("type", c_int), ("serial", c_ulong), ("send_event", c_int), ("display", c_void_p), ("requestor", c_ulong),
                ("selection", c_ulong), ("target", c_ulong), ("property", c_ulong), ("time", c_ulong)]


class _Event(ctypes.Union):
    _fields_ = [("type", c_int), ("answer", _Answer), ("pad", c_long * 24)]


def _library() -> ctypes.CDLL:
    lib = x11.load()
    lib.XGetSelectionOwner.restype = c_ulong
    lib.XGetSelectionOwner.argtypes = [c_void_p, c_ulong]
    lib.XConvertSelection.argtypes = [c_void_p, c_ulong, c_ulong, c_ulong, c_ulong, c_ulong]
    lib.XCreateSimpleWindow.restype = c_ulong
    lib.XCreateSimpleWindow.argtypes = [c_void_p, c_ulong, c_int, c_int, c_uint, c_uint, c_uint, c_ulong, c_ulong]
    lib.XInternAtom.argtypes = [c_void_p, c_char_p, c_int]
    return lib


def selected_in(window: int) -> str | None:
    """"" when the program of this window has nothing selected. None when it does not give the text."""
    lib = _library()
    display = x11.connect(lib)
    try:
        primary = lib.XInternAtom(display, b"PRIMARY", 0)
        owner = lib.XGetSelectionOwner(display, primary)
        if not owner or owner >> _CLIENT_BITS != window >> _CLIENT_BITS:
            return ""
        return _given(lib, display, primary)
    finally:
        lib.XCloseDisplay(display)


def _given(lib: ctypes.CDLL, display: int, primary: int) -> str | None:
    mine = lib.XCreateSimpleWindow(display, lib.XDefaultRootWindow(display), 0, 0, 1, 1, 0, 0, 0)
    utf8, place = lib.XInternAtom(display, b"UTF8_STRING", 0), lib.XInternAtom(display, b"OPENSKYDIVE_SELECTED", 0)
    lib.XConvertSelection(display, primary, utf8, place, mine, x11.CURRENT_TIME)
    lib.XFlush(display)
    event = _Event()
    for _ in range(LOOKS):
        if not lib.XPending(display):
            select.select([lib.XConnectionNumber(display)], [], [], LOOK_S)
            continue
        lib.XNextEvent(display, byref(event))
        if event.type == _SELECTION_NOTIFY:
            return _text(lib, display, mine, place, utf8) if event.answer.property else None
    return None


def _text(lib: ctypes.CDLL, display: int, mine: int, place: int, utf8: int) -> str | None:
    kind, form, count, left, data = c_ulong(), c_int(), c_ulong(), c_ulong(), c_void_p()
    status = lib.XGetWindowProperty(display, mine, place, 0, _MOST, 1, x11.ANY_PROPERTY_TYPE, byref(kind), byref(form), byref(count),
                                    byref(left), byref(data))
    try:
        if status != x11.SUCCESS or kind.value != utf8 or left.value or not data.value:
            return None
        return ctypes.string_at(data.value, count.value).decode("utf-8", "replace")
    finally:
        if data.value:
            lib.XFree(data)
