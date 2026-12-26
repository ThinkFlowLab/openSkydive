"""The name of the browser Windows opens web links with, for a request that says "the browser" and names none.

The model has no other way to know it, and opened Edge on a computer whose default is Chrome (12-25). Windows itself is
asked which app its http and https links go to; of the answer only the name that app registered leaves this module.
Whatever is missing, differs or fails gives None. Nothing is written, logged or opened.

The name is not looked up in the Start menu: that took 0.2 s, longer than a ready driver takes to list the apps, and the
model was then told no name. If no single app opens by it, the driver says so and the model is given the names there are
(restart.py). These two questions take 30 ms the first time and under 1 ms later.
"""

from __future__ import annotations

import asyncio
import sys
import threading

READ_S = 1.0  # far above the 30 ms it takes: only for a Windows that does not answer
_IS_PROTOCOL, _PROGID = 0x1000, 20  # ASSOCF_IS_PROTOCOL, ASSOCSTR_PROGID


def name() -> str | None:
    try:
        found = {_registered(scheme) for scheme in ("https", "http")}
        return (found.pop() or None) if len(found) == 1 else None
    except Exception:  # noqa: BLE001 - the task goes on without the name
        return None


_reading: threading.Thread | None = None  # a read that did not end in time


async def in_time() -> str | None:
    """``name``, read off the event loop, so that a pause or a stop is heard even if Windows never answers. None after
    ``READ_S``, and while a read that did not end is still there: only one ever hangs, and it does not hold up the exit."""
    global _reading
    if _reading is not None and _reading.is_alive():
        return None
    found: list[str | None] = []
    _reading = reading = threading.Thread(target=lambda: found.append(name()), name="default-browser", daemon=True)
    reading.start()
    await asyncio.to_thread(reading.join, READ_S)
    return found[0] if found else None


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
    return _shown(value) if isinstance(value, str) else None


def _shown(registered: str) -> str | None:
    """The name as Windows shows it: a Store app may register ``@{package?ms-resource://...}``, which stands for it."""
    import ctypes
    from ctypes import wintypes

    load = ctypes.WinDLL("shlwapi").SHLoadIndirectString
    load.argtypes, load.restype = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.UINT, ctypes.c_void_p], ctypes.c_long
    text = ctypes.create_unicode_buffer(256)
    return text.value.strip() if load(registered, text, len(text), None) == 0 else None
