"""Confirm screen locking in the session that runs the bridge."""

import ctypes
import shutil
import struct
import subprocess
from collections.abc import Callable, Mapping

from .computer_media import settled

LockScreen = Callable[[Callable[[], bool]], bool]
_CURRENT_SESSION = -1
_SESSION_INFO_EX = 25
# WTSINFOEXW starts with the level and an eight-byte aligned union of session records.
_INFO = struct.Struct("<I4xIIi")


def _windows_locked() -> bool:
    api = ctypes.windll.wtsapi32
    record = ctypes.c_void_p()
    size = ctypes.c_uint32()
    if not api.WTSQuerySessionInformationW(None, _CURRENT_SESSION, _SESSION_INFO_EX, ctypes.byref(record), ctypes.byref(size)):
        raise OSError("session query failed")
    try:
        if not record.value or size.value < _INFO.size:
            raise OSError("incomplete session record")
        level, _, _, flags = _INFO.unpack(ctypes.string_at(record.value, _INFO.size))
        if level != 1 or flags not in {0, 1}:
            raise OSError("unknown session lock status")
        return flags == 0
    finally:
        api.WTSFreeMemory(record)


def session_locked() -> bool:
    """Only a positive lock observation can end a task. A failed query proves neither state."""
    try:
        return _windows_locked()
    except (AttributeError, OSError):
        return False


def _windows(allowed: Callable[[], bool]) -> bool:
    return allowed() and bool(ctypes.windll.user32.LockWorkStation()) and settled(_windows_locked)


def _session(*args: str) -> str:
    return subprocess.run(["loginctl", *args], check=True, capture_output=True, text=True, timeout=2).stdout.strip()


def _linux(allowed: Callable[[], bool]) -> bool:
    if not allowed():
        return False
    _session("lock-session")
    return settled(lambda: _session("show-session", "self", "--property=LockedHint", "--value") == "yes")


def lock_for(platform: str, env: Mapping[str, str]) -> LockScreen | None:
    if platform == "win32":
        return _windows
    if platform == "linux" and env.get("XDG_SESSION_TYPE") in {"x11", "wayland"} and shutil.which("loginctl"):
        return _linux
    return None
