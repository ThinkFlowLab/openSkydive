"""Which app a window on Windows belongs to, as the taskbar and the driver know it.

The driver calls an app by the name registered for its windows' AppUserModelID ("Microsoft Edge"), which is often neither
its program (msedge) nor in the window's title. This reads the same two, so that the bridge finds a window by the name
the driver gave it, whichever app it is. Both come from the shell in this process: the window itself is not asked, so
one that hangs holds nothing up. Nothing is opened, written, logged or sent.
"""

from __future__ import annotations

import ctypes
from ctypes import byref, c_int, c_ubyte, c_uint16, c_uint32, c_void_p

from .page_focus import _call, _given_back, _Guid, _guid

_PROPERTY_STORE = "{886d8eeb-8cf2-4446-8d02-cdba1dbdcf99}"  # IPropertyStore
_APP_ID, _APP_ID_PLACE = "{9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3}", 5  # PKEY_AppUserModel_ID
_APPS_FOLDER = "{1e87508d-89c2-42f0-8a7e-645a0f50ca58}"  # FOLDERID_AppsFolder
_SHELL_ITEM = "{43826d1e-e718-42ee-bc55-a1e261c37bfe}"  # IShellItem
_GET_VALUE, _GET_DISPLAY_NAME = 5, 5  # places in those two interfaces' method tables
_TEXT = 31  # VT_LPWSTR
_LONGEST = 128  # an AppUserModelID has no more characters


class _Key(ctypes.Structure):
    _fields_ = [("format", _Guid), ("place", c_uint32)]


class _Value(ctypes.Structure):  # PROPVARIANT
    _fields_ = [("kind", c_uint16), ("_reserved", c_ubyte * 6), ("text", c_void_p), ("_more", c_void_p)]


def names_of_window(window: int) -> tuple[str, ...]:
    """The registered name of the app this window belongs to, then its AppUserModelID; empty when the window has none
    or Windows does not say."""
    try:
        ole, shell = ctypes.WinDLL("ole32"), ctypes.WinDLL("shell32")
        began = ole.CoInitializeEx(None, 0) >= 0  # below 0: this thread already has COM, in its other kind
        try:
            app = _app_id(ole, shell, window)
            return tuple(name for name in (_registered_name(ole, shell, app), app) if name) if app else ()
        finally:
            if began:
                ole.CoUninitialize()
    except (OSError, AttributeError, ValueError, TypeError):
        return ()


def _app_id(ole, shell, window: int) -> str | None:
    store, value = c_void_p(), _Value()
    if shell.SHGetPropertyStoreForWindow(c_void_p(window), byref(_guid(_PROPERTY_STORE)), byref(store)) < 0 or not store:
        return None
    with _given_back(store):
        try:
            if _call(store, _GET_VALUE, byref(_Key(_guid(_APP_ID), _APP_ID_PLACE)), byref(value)) < 0:
                return None
            text = ctypes.wstring_at(value.text) if value.kind == _TEXT and value.text else ""
        finally:
            ole.PropVariantClear(byref(value))
    return text if text.strip() and len(text) <= _LONGEST else None


def _registered_name(ole, shell, app: str) -> str | None:
    if any(mark in app for mark in "\\/:"):  # the id of an app in the folder, never a path
        return None
    item, text = c_void_p(), c_void_p()
    made = shell.SHCreateItemInKnownFolder(byref(_guid(_APPS_FOLDER)), c_int(0), ctypes.c_wchar_p(app),
                                           byref(_guid(_SHELL_ITEM)), byref(item))
    if made < 0 or not item:
        return None
    with _given_back(item):
        if _call(item, _GET_DISPLAY_NAME, None, byref(text)) < 0 or not text:  # None: 0, the normal display name
            return None
        try:
            return ctypes.wstring_at(text.value).strip() or None
        finally:
            ole.CoTaskMemFree(text)
