"""Put the computer to sleep, when the system says that this person may."""

import ctypes
import shutil
import subprocess
from collections.abc import Callable
from functools import partial
from threading import Event, Thread

from .app_switch import Resolver, Switch
from .computer_media import MediaError, asked, confirmed

_LOGIND = ("busctl", "call", "--system", "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager")
REFUSED_WITHIN_S = 0.5  # SetSuspendState returns at once when it refuses, and otherwise once the computer is awake again
_S1, _S3, _CAPABILITIES = 3, 5, 76  # places and size of SYSTEM_POWER_CAPABILITIES
_ADJUST_AND_QUERY, _ENABLED = 0x28, 2


def _linux_can() -> bool:
    return asked(*_LOGIND, "CanSuspend") == 's "yes"'


def _suspend(allowed: Callable[[], bool]) -> bool:
    if not _linux_can() or not allowed():
        return False
    asked(*_LOGIND, "Suspend", "b", "false")
    return True


def _linux(key: str) -> Switch | None:
    try:
        return partial(confirmed, _suspend) if _linux_can() else None
    except MediaError:
        return None


def _mac_can() -> bool:
    return bool(ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit").IOPMSleepEnabled())


def _sleep_now(allowed: Callable[[], bool]) -> bool:
    if not allowed():
        return False
    subprocess.run(["/usr/bin/pmset", "sleepnow"], check=True, capture_output=True, timeout=2)
    return True


def _mac(key: str) -> Switch | None:
    return partial(confirmed, _sleep_now) if _mac_can() else None


def _windows_can() -> bool:
    said = (ctypes.c_ubyte * _CAPABILITIES)()
    return bool(ctypes.windll.powrprof.GetPwrCapabilities(said)) and any(said[_S1:_S3 + 1])


class _Privilege(ctypes.Structure):
    """TOKEN_PRIVILEGES with one privilege."""

    _fields_ = [("count", ctypes.c_uint32), ("identity", ctypes.c_uint32 * 2), ("attributes", ctypes.c_uint32)]


def _enable_shutdown() -> bool:
    """Every user of Windows has this privilege; Windows wants it switched on before SetSuspendState."""
    security, token = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.c_void_p()
    wanted = _Privilege(count=1, attributes=_ENABLED)
    if not security.OpenProcessToken(ctypes.c_void_p(-1), _ADJUST_AND_QUERY, ctypes.byref(token)):
        return False
    try:
        if not security.LookupPrivilegeValueW(None, "SeShutdownPrivilege", ctypes.byref(wanted, _Privilege.identity.offset)):
            return False
        # AdjustTokenPrivileges also succeeds when the user lacks the privilege, and leaves an error behind.
        return bool(security.AdjustTokenPrivileges(token, False, ctypes.byref(wanted), 0, None, None)) and not ctypes.get_last_error()
    finally:
        ctypes.windll.kernel32.CloseHandle(token)


def _suspend_windows(allowed: Callable[[], bool]) -> bool:
    if not _windows_can() or not _enable_shutdown() or not allowed():
        return False
    suspend = ctypes.windll.powrprof.SetSuspendState
    suspend.argtypes, suspend.restype = [ctypes.c_ubyte] * 3, ctypes.c_ubyte
    answers: list[int] = []
    returned = Event()

    def call() -> None:
        answers.append(suspend(False, False, False))
        returned.set()

    Thread(target=call, daemon=True).start()
    returned.wait(REFUSED_WITHIN_S)
    return all(answers)


def _windows(key: str) -> Switch | None:
    return _suspend_windows if _windows_can() else None


def for_platform(platform: str) -> dict[str, Resolver]:
    match platform:
        case "win32":
            return {"sleep": _windows}
        case "darwin":
            return {"sleep": _mac}
        case "linux" if shutil.which("busctl"):
            return {"sleep": _linux}
    return {}
