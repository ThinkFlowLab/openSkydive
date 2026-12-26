"""Controlling another app on macOS: whether the person allowed it (Automation), macOS's own question, and AppleScript."""

import ctypes
from ctypes import byref, c_char_p, c_int16, c_int32, c_long, c_uint32, c_void_p
from dataclasses import dataclass

from .commands.local import CannotDo, Consent
from .system_tool import asked, settled

SYSTEM_EVENTS = "com.apple.systemevents"
STARTS_WITHIN_S = 5.0
_BUNDLE, _ANY = int.from_bytes(b"bund"), int.from_bytes(b"****")
_CONSENT = {0: Consent.YES, -1744: Consent.NOT_ASKED, -600: Consent.NOT_RUNNING}  # -1743: the person said no


class _Target(ctypes.Structure):
    _pack_ = 2  # as AEDataModel.h has it
    _fields_ = [("kind", c_uint32), ("data", c_void_p)]


def _permission(bundle: str, ask: bool) -> int:
    """macOS's own answer. With ``ask`` it asks the person if they have not been, and waits for them."""
    services = ctypes.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
    services.AECreateDesc.argtypes = [c_uint32, c_char_p, c_long, ctypes.POINTER(_Target)]
    services.AECreateDesc.restype = c_int16
    services.AEDeterminePermissionToAutomateTarget.argtypes = [ctypes.POINTER(_Target), c_uint32, c_uint32, ctypes.c_bool]
    services.AEDeterminePermissionToAutomateTarget.restype = c_int32
    target, name = _Target(), bundle.encode()
    if services.AECreateDesc(_BUNDLE, name, len(name), byref(target)) != 0:
        raise CannotDo("no address for the app")
    try:
        return services.AEDeterminePermissionToAutomateTarget(byref(target), _ANY, _ANY, ask)
    finally:
        services.AEDisposeDesc(byref(target))


@dataclass(frozen=True)
class Automation:
    """The person's permission to control one app."""

    app: str
    bundle: str

    def state(self) -> Consent:
        return _CONSENT.get(_permission(self.bundle, ask=False), Consent.NO)

    def ask(self) -> bool:
        return _permission(self.bundle, ask=True) == 0


@dataclass(frozen=True)
class SystemEvents(Automation):
    """macOS's own background app for its settings. It is started where it does not run: only a running app has an answer."""

    app: str = "System Events"
    bundle: str = SYSTEM_EVENTS

    def state(self) -> Consent:
        if super().state() is Consent.NOT_RUNNING:
            asked("/usr/bin/open", "-g", "-j", "-b", self.bundle)
            settled(lambda: Automation.state(self) is not Consent.NOT_RUNNING, STARTS_WITHIN_S)
        return super().state()


def script(*lines: str) -> str:
    return asked("/usr/bin/osascript", *(word for text in lines for word in ("-e", text)))


def set_mac_dark(dark: bool) -> None:
    wanted = str(dark).lower()
    if script('tell application "System Events" to tell appearance preferences', f"set dark mode to {wanted}", "return dark mode", "end tell") != wanted:
        raise CannotDo("the appearance stayed as it was")
