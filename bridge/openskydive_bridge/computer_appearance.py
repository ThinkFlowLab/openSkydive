"""Desktop appearance settings for GNOME, macOS and Windows."""

import ctypes
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from threading import Lock

from . import mac_automation

if sys.platform == "win32":
    import winreg

Appearance = Callable[[bool, Callable[[], bool]], bool]
_COLOURS = ["org.gnome.desktop.interface", "color-scheme"]
_THEME = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
_WINDOWS_CHANGE = Lock()
_VALUES = ("AppsUseLightTheme", "SystemUsesLightTheme")


def _settings(*arguments: str) -> str:
    return subprocess.run(["gsettings", *arguments], capture_output=True, text=True, timeout=2, check=True).stdout.strip()


def _gnome(dark: bool, allowed: Callable[[], bool]) -> bool:
    if not allowed():
        return False
    wanted = "prefer-dark" if dark else "default"
    _settings("set", *_COLOURS, wanted)
    return _settings("get", *_COLOURS).strip("'") == wanted


def notify_windows() -> None:
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, None, ctypes.c_wchar_p("ImmersiveColorSet"), 2, 1000, None)


def _windows(dark: bool, allowed: Callable[[], bool]) -> bool:
    if not _WINDOWS_CHANGE.acquire(blocking=False):
        return False
    try:
        return _set_preferences(dark, allowed)
    finally:
        _WINDOWS_CHANGE.release()


def _set_preferences(dark: bool, allowed: Callable[[], bool]) -> bool:
    if not allowed():
        return False
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _THEME, access=winreg.KEY_READ | winreg.KEY_WRITE) as key:
        desired = int(not dark)
        first, second = _VALUES
        try:
            previous = winreg.QueryValueEx(key, first)
        except FileNotFoundError:
            previous = None
        if not allowed():
            return False
        winreg.SetValueEx(key, first, 0, winreg.REG_DWORD, desired)
        try:
            if not allowed():
                raise InterruptedError("theme change interrupted")
            winreg.SetValueEx(key, second, 0, winreg.REG_DWORD, desired)
        except OSError:
            if winreg.QueryValueEx(key, first) == (desired, winreg.REG_DWORD):
                if previous is None:
                    winreg.DeleteValue(key, first)
                else:
                    value, kind = previous
                    winreg.SetValueEx(key, first, 0, kind, value)
            raise
        updated = all(winreg.QueryValueEx(key, part) == (desired, winreg.REG_DWORD) for part in _VALUES)
    notify_windows()
    return updated


def appearance_control(platform: str, env: Mapping[str, str]) -> Appearance | None:
    if platform == "darwin":
        return mac_automation.change_theme
    if platform == "win32":
        return _windows
    if platform == "linux" and "GNOME" in env.get("XDG_CURRENT_DESKTOP", "").upper().split(":") and shutil.which("gsettings"):
        return _gnome
    return None
