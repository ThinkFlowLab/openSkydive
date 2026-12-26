"""Hiding and quitting a running app on macOS as its menu does it (NSRunningApplication). It needs no permission, sends no key,
and an app can still ask about unsaved work."""

import ctypes
from typing import Protocol


class MacApps(Protocol):
    def running(self, bundle_id: str) -> list[int]: ...
    def hide(self, pid: int) -> None: ...
    def quit(self, pid: int) -> None: ...


class RunningApplications:
    def __init__(self) -> None:
        self._objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
        self._objc.objc_getClass.restype = self._objc.sel_registerName.restype = ctypes.c_void_p
        self._objc.objc_getClass.argtypes = self._objc.sel_registerName.argtypes = [ctypes.c_char_p]
        self._apps = self._objc.objc_getClass(b"NSRunningApplication")

    def _send(self, to: int | None, selector: bytes, *given: object, answer: type = ctypes.c_void_p,
              takes: tuple[type, ...] = ()) -> int | None:
        call = ctypes.CFUNCTYPE(answer, ctypes.c_void_p, ctypes.c_void_p, *takes)(("objc_msgSend", self._objc))
        return call(to, self._objc.sel_registerName(selector), *given)

    def running(self, bundle_id: str) -> list[int]:
        """The processes of the apps with this identity."""
        text = self._send(self._objc.objc_getClass(b"NSString"), b"stringWithUTF8String:", bundle_id.encode(), takes=(ctypes.c_char_p,))
        found = self._send(self._apps, b"runningApplicationsWithBundleIdentifier:", text, takes=(ctypes.c_void_p,))
        count = self._send(found, b"count", answer=ctypes.c_ulong) or 0
        each = (self._send(found, b"objectAtIndex:", place, takes=(ctypes.c_ulong,)) for place in range(count))
        return [pid for app in each if (pid := self._send(app, b"processIdentifier", answer=ctypes.c_int))]

    def _app(self, pid: int) -> int | None:
        return self._send(self._apps, b"runningApplicationWithProcessIdentifier:", pid, takes=(ctypes.c_int,))

    def hide(self, pid: int) -> None:
        self._send(self._app(pid), b"hide", answer=ctypes.c_bool)

    def quit(self, pid: int) -> None:
        self._send(self._app(pid), b"terminate", answer=ctypes.c_bool)
