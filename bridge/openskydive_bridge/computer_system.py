"""Lock, dark mode, screenshots and the battery, each through what the system documents for it.

macOS locks, darkens and photographs the screen only for an app with a permission openSkydive does not have. There the agent does it."""

import ctypes
import importlib.util
import re
import shutil
import time
from collections.abc import Mapping
from ctypes import byref, c_ubyte, c_void_p, c_wchar_p
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from .commands.local import CannotDo, System
from .computer_sound import Guid
from .system_tool import asked

if TYPE_CHECKING:
    from PIL.Image import Image

LOCKS_WITHIN_S = 5.0
_COLOURS = ("org.gnome.desktop.interface", "color-scheme")
_SUPPLIES = Path("/sys/class/power_supply")


def _screen() -> "Image":
    from PIL import ImageGrab  # not in every install of the bridge

    return ImageGrab.grab(all_screens=True)


def save_screen(folder: Path, name: str) -> Path:
    picture = _screen()
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / name).open("xb") as file:
        picture.save(file, "PNG")
    return folder / name


def mac_battery() -> int | None:
    found = re.search(r"InternalBattery\S*[^%\n]*?(\d+)%", asked("/usr/bin/pmset", "-g", "batt"))
    return int(found[1]) if found else None


def linux_battery(supplies: Path) -> int | None:
    def read(supply: Path, name: str) -> str:
        return (supply / name).read_text(encoding="ascii").strip() if (supply / name).is_file() else ""

    levels = [read(supply, "capacity") for supply in sorted(supplies.glob("*")) if read(supply, "type") == "Battery" and read(supply, "scope") != "Device"]
    return next((int(level) for level in levels if level.isdecimal()), None)


def linux_screenshots() -> Path:
    """Where GNOME saves them too."""
    try:
        pictures = asked("xdg-user-dir", "PICTURES")
    except CannotDo:
        pictures = ""
    return (Path(pictures) if pictures else Path.home() / "Pictures") / "Screenshots"


def _lock_linux(session: str) -> None:
    """The desktop locks on logind's word and then says so there. Nobody has to listen."""
    asked("loginctl", "lock-session", session)
    deadline = time.monotonic() + LOCKS_WITHIN_S
    while asked("loginctl", "show-session", session, "--property=LockedHint", "--value") != "yes":
        if time.monotonic() >= deadline:
            raise CannotDo("the desktop did not lock")
        time.sleep(0.1)


def _set_gnome_dark(dark: bool) -> None:
    wanted = "prefer-dark" if dark else "default"
    asked("gsettings", "set", *_COLOURS, wanted)
    if asked("gsettings", "get", *_COLOURS).strip("'") != wanted:
        raise CannotDo("the colour scheme stayed as it was")


def _linux(env: Mapping[str, str]) -> System:
    session = env.get("XDG_SESSION_ID", "")
    locks = shutil.which("loginctl") is not None and re.fullmatch(r"\w+", session) is not None
    gnome = shutil.which("gsettings") is not None and "GNOME" in env.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
    # On Wayland the X server shows a black screen.
    x11 = bool(env.get("DISPLAY")) and not env.get("WAYLAND_DISPLAY") and env.get("XDG_SESSION_TYPE") != "wayland"
    return System(
        lock=partial(_lock_linux, session) if locks else None,
        set_dark=_set_gnome_dark if gnome else None,
        screenshot=(lambda name: save_screen(linux_screenshots(), name)) if x11 and _has_pillow() else None,
        battery=lambda: linux_battery(_SUPPLIES),
    )


def _has_pillow() -> bool:
    return importlib.util.find_spec("PIL") is not None


_THEME = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
_EVERY_WINDOW, _SETTING_CHANGED, _SKIP_HUNG = 0xFFFF, 0x001A, 0x0002
_SCREENSHOTS, _MAKE_FOLDER = "B7BEDE81-DF94-4682-A7D8-57A52620B86F", 0x8000
_NO_BATTERY, _UNKNOWN = 128, 255


def _lock_windows() -> None:
    if not ctypes.windll.user32.LockWorkStation():
        raise CannotDo("LockWorkStation refused")


def _set_windows_dark(dark: bool) -> None:
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _THEME, access=winreg.KEY_READ | winreg.KEY_WRITE) as key:
        for part in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(key, part, 0, winreg.REG_DWORD, int(not dark))
    ctypes.windll.user32.SendMessageTimeoutW(_EVERY_WINDOW, _SETTING_CHANGED, None, c_wchar_p("ImmersiveColorSet"), _SKIP_HUNG, 1000, None)


def windows_screenshots() -> Path:
    """The folder of Win+Print Screen, wherever the person moved it."""
    found = c_void_p()
    if ctypes.windll.shell32.SHGetKnownFolderPath(byref(Guid.of(_SCREENSHOTS)), _MAKE_FOLDER, None, byref(found)) != 0:
        raise CannotDo("no folder for screenshots")
    try:
        return Path(ctypes.wstring_at(found.value))
    finally:
        ctypes.windll.ole32.CoTaskMemFree(found)


class _Power(ctypes.Structure):
    _fields_ = [("plugged_in", c_ubyte), ("flags", c_ubyte), ("percent", c_ubyte), ("saver", c_ubyte), ("left_s", ctypes.c_uint32), ("full_s", ctypes.c_uint32)]


def _windows_battery() -> int | None:
    power = _Power()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(byref(power)):
        raise CannotDo("GetSystemPowerStatus failed")
    return None if power.flags & _NO_BATTERY or power.percent == _UNKNOWN else power.percent


def computer_system(platform: str, env: Mapping[str, str]) -> System:
    match platform:
        case "darwin":
            return System(lock=None, set_dark=None, screenshot=None, battery=mac_battery)
        case "win32":
            return System(lock=_lock_windows, set_dark=_set_windows_dark, battery=_windows_battery,
                          screenshot=(lambda name: save_screen(windows_screenshots(), name)) if _has_pillow() else None)
        case _:
            return _linux(env)
