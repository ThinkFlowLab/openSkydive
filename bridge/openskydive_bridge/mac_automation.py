"""macOS Automation consent and the System Events appearance preference."""

import ctypes
import subprocess
from collections.abc import Callable
from ctypes import byref, c_char_p, c_int16, c_int32, c_long, c_uint32, c_void_p
from enum import Enum, auto


class AccessDenied(Exception):
    """macOS refused access before a script was sent."""


class Consent(Enum):
    GRANTED = auto()
    DENIED = auto()
    PROMPT = auto()
    NOT_RUNNING = auto()
    UNAVAILABLE = auto()


SYSTEM_EVENTS = "com.apple.systemevents"
_BUNDLE, _ANY = int.from_bytes(b"bund"), int.from_bytes(b"****")
_CONSENT = {0: Consent.GRANTED, -1744: Consent.PROMPT, -1743: Consent.DENIED, -600: Consent.NOT_RUNNING}


class _Target(ctypes.Structure):
    _pack_ = 2  # as AEDataModel.h has it
    _fields_ = [("kind", c_uint32), ("data", c_void_p)]


def permission(bundle: str, ask: bool) -> Consent:
    services = ctypes.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
    services.AECreateDesc.argtypes = [c_uint32, c_char_p, c_long, ctypes.POINTER(_Target)]
    services.AECreateDesc.restype = c_int16
    services.AEDeterminePermissionToAutomateTarget.argtypes = [ctypes.POINTER(_Target), c_uint32, c_uint32, ctypes.c_bool]
    services.AEDeterminePermissionToAutomateTarget.restype = c_int32
    services.AEDisposeDesc.argtypes = [ctypes.POINTER(_Target)]
    services.AEDisposeDesc.restype = c_int16
    target, name = _Target(), bundle.encode()
    if services.AECreateDesc(_BUNDLE, name, len(name), byref(target)) != 0:
        return Consent.UNAVAILABLE
    try:
        result = services.AEDeterminePermissionToAutomateTarget(byref(target), _ANY, _ANY, ask)
        return _CONSENT.get(result, Consent.UNAVAILABLE)
    finally:
        services.AEDisposeDesc(byref(target))


def theme_permission(allowed: Callable[[], bool]) -> Consent:
    status = permission(SYSTEM_EVENTS, False)
    if status is Consent.NOT_RUNNING and allowed():
        subprocess.run(["/usr/bin/open", "-g", "-j", "-b", SYSTEM_EVENTS], check=True, capture_output=True, timeout=2)
        return permission(SYSTEM_EVENTS, False)
    return status


def change_theme(dark: bool, allowed: Callable[[], bool]) -> bool:
    wanted = str(dark).lower()
    script = f'''tell application "System Events" to tell appearance preferences
set dark mode to {wanted}
return dark mode
end tell'''
    if permission(SYSTEM_EVENTS, False) is not Consent.GRANTED:
        raise AccessDenied
    if not allowed():
        return False
    result = subprocess.run(["/usr/bin/osascript", "-e", script], check=True, capture_output=True, text=True, timeout=2)
    return result.stdout.strip() == wanted
