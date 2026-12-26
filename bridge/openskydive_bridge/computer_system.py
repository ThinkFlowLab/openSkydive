"""Lock, dark mode and screenshots, each through what the system documents for it. On macOS the agent does what is missing here."""

import ctypes
import importlib.util
import re
import shutil
from collections.abc import Mapping
from ctypes import c_wchar_p
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from .commands.local import CannotDo, System
from .mac_automation import SystemEvents, set_mac_dark
from .system_tool import asked, settled
from .windows_shell import SCREENSHOTS, known_folder

if TYPE_CHECKING:
    from PIL.Image import Image

LOCKS_WITHIN_S = 5.0
_COLOURS = ("org.gnome.desktop.interface", "color-scheme")


def _screen() -> "Image":
    from PIL import ImageGrab  # not in every install of the bridge

    return ImageGrab.grab(all_screens=True)


def save_screen(folder: Path, name: str) -> Path:
    picture = _screen()
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / name).open("xb") as file:
        picture.save(file, "PNG")
    return folder / name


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
    if not settled(lambda: asked("loginctl", "show-session", session, "--property=LockedHint", "--value") == "yes", LOCKS_WITHIN_S):
        raise CannotDo("the desktop did not lock")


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
        dark_needs=None,
        screenshot=(lambda name: save_screen(linux_screenshots(), name)) if x11 and _has_pillow() else None,
    )


def _has_pillow() -> bool:
    return importlib.util.find_spec("PIL") is not None


_THEME = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
_EVERY_WINDOW, _SETTING_CHANGED, _SKIP_HUNG = 0xFFFF, 0x001A, 0x0002


def _lock_windows() -> None:
    if not ctypes.windll.user32.LockWorkStation():
        raise CannotDo("LockWorkStation refused")


def _set_windows_dark(dark: bool) -> None:
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _THEME, access=winreg.KEY_READ | winreg.KEY_WRITE) as key:
        for part in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(key, part, 0, winreg.REG_DWORD, int(not dark))
    ctypes.windll.user32.SendMessageTimeoutW(_EVERY_WINDOW, _SETTING_CHANGED, None, c_wchar_p("ImmersiveColorSet"), _SKIP_HUNG, 1000, None)


def computer_system(platform: str, env: Mapping[str, str]) -> System:
    match platform:
        case "darwin":
            return System(lock=None, set_dark=set_mac_dark, dark_needs=SystemEvents(), screenshot=None)
        case "win32":
            return System(lock=_lock_windows, set_dark=_set_windows_dark, dark_needs=None,
                          screenshot=(lambda name: save_screen(known_folder(SCREENSHOTS), name)) if _has_pillow() else None)
        case _:
            return _linux(env)
