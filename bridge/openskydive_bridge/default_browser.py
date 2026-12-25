"""The name of the browser Windows opens web links with, for a request that says "the browser" and names none.

The model has no other way to know it, and opened Edge on a computer whose default is Chrome (12-25). Windows itself is
asked which app its http and https links go to; of the answer only the app's name leaves this module, and only when the
Start menu has exactly one entry of that name, so that a read by it opens that app. Whatever is missing, differs or
fails gives None. Nothing is written, logged or opened.
"""

from __future__ import annotations

import sys

from . import start_menu

READ_TIMEOUT = 1.5  # seconds for the Start menu, which took 0.25 s; the task does not wait for it (restart.py)
_IS_PROTOCOL, _PROGID = 0x1000, 20  # ASSOCF_IS_PROTOCOL, ASSOCSTR_PROGID


def name() -> str | None:
    try:
        found = {_registered(scheme) for scheme in ("https", "http")}
        browser = found.pop() if len(found) == 1 else None
        if not browser:
            return None
        same = [entry for entry in start_menu.entries(READ_TIMEOUT) or () if entry.casefold() == browser.casefold()]
        return same[0] if len(same) == 1 else None
    except Exception:  # noqa: BLE001 - the task goes on without the name
        return None


def _registered(scheme: str) -> str | None:
    """The name the app that opens such links registered with Windows."""
    if sys.platform != "win32":
        return None
    import ctypes
    import winreg
    from ctypes import wintypes

    ask = ctypes.WinDLL("shlwapi").AssocQueryStringW
    ask.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPWSTR,
                    ctypes.POINTER(wintypes.DWORD)]
    ask.restype = ctypes.c_long
    text, size = ctypes.create_unicode_buffer(256), wintypes.DWORD(256)
    if ask(_IS_PROTOCOL, _PROGID, scheme, None, text, ctypes.byref(size)) != 0 or not text.value:
        return None
    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, text.value + r"\Application") as key:
        value, _ = winreg.QueryValueEx(key, "ApplicationName")
    return value.strip() if isinstance(value, str) else None
