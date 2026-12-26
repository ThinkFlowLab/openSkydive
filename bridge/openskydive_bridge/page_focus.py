"""Whether Home and End scroll the web page now: a list, a slider or a text field that has the keyboard takes them."""

import asyncio
import ctypes
import sys
from collections.abc import Callable
from ctypes import POINTER, byref, c_int, c_long, c_ubyte, c_uint16, c_uint32, c_void_p, cast

FocusReader = Callable[[], int | None]  # the kind of the control that has the keyboard, by Windows' number for it

# Home and End scroll the page while one of these has the keyboard. Any other control is for the agent.
SCROLLS = frozenset({
    50030,  # the page
    50000,  # button
    50002,  # check box
    50005,  # link
    50013,  # radio button
})
WINDOW = 50033  # what a browser answers until it has built the page's tree, which it starts when it is first asked
LOOKS_FOR_S = 2.0
LOOKS_EVERY_S = 0.05


async def keys_scroll_the_page(read: FocusReader) -> bool:
    """False too when it cannot be told in time."""
    try:
        async with asyncio.timeout(LOOKS_FOR_S):
            while (kind := await asyncio.to_thread(read)) in (None, WINDOW):
                await asyncio.sleep(LOOKS_EVERY_S)
    except OSError:  # a TimeoutError is one
        return False
    return kind in SCROLLS


def desktop_focus_reader() -> FocusReader | None:
    return _focused_kind if sys.platform == "win32" else None


class _Guid(ctypes.Structure):
    _fields_ = [("a", c_uint32), ("b", c_uint16), ("c", c_uint16), ("d", c_ubyte * 8)]


_AUTOMATION = "{ff48dba4-60ef-4201-aa87-54103eef594e}"  # CUIAutomation
_AUTOMATION_FACE = "{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}"  # IUIAutomation
_RELEASE, _FOCUSED_ELEMENT, _CONTROL_TYPE = 2, 8, 21  # places in the two interfaces' tables


def _call(thing: c_void_p, place: int, *given: object) -> int:
    table = cast(thing, POINTER(POINTER(c_void_p))).contents
    method = ctypes.WINFUNCTYPE(c_long, c_void_p, *(c_void_p for _ in given))(table[place])
    return method(thing, *given)


def _guid(text: str) -> _Guid:
    guid = _Guid()
    ctypes.OleDLL("ole32").CLSIDFromString(ctypes.c_wchar_p(text), byref(guid))
    return guid


def _focused_kind() -> int | None:
    """Asks UI Automation. Raises an OSError when Windows does not offer it."""
    ole, automation, element, kind = ctypes.OleDLL("ole32"), c_void_p(), c_void_p(), c_int()
    ole.CoInitializeEx(None, 0)
    try:
        ole.CoCreateInstance(byref(_guid(_AUTOMATION)), None, 1, byref(_guid(_AUTOMATION_FACE)), byref(automation))
        try:
            if _call(automation, _FOCUSED_ELEMENT, byref(element)) or not element:
                return None
            failed = _call(element, _CONTROL_TYPE, byref(kind))
            _call(element, _RELEASE)
            return None if failed else kind.value
        finally:
            _call(automation, _RELEASE)
    finally:
        ole.CoUninitialize()
