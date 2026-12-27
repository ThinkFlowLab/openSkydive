"""Local PNG capture on Windows and X11."""

import ctypes
import importlib.util
import os
import subprocess
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

if importlib.util.find_spec("PIL"):
    from PIL import ImageGrab, features

Capture = Callable[[Callable[[], bool]], Path]
_SCREENSHOTS = UUID("B7BEDE81-DF94-4682-A7D8-57A52620B86F").bytes_le


def _private(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


def _check(allowed: Callable[[], bool]) -> None:
    if not allowed():
        raise PermissionError("screen capture interrupted")


def save_screen(folder: Path, now: datetime, allowed: Callable[[], bool], display: str | None) -> Path:
    _check(allowed)
    with ImageGrab.grab(all_screens=True, xdisplay=display) as picture:
        _check(allowed)
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        target = folder / f"Screenshot {now:%Y-%m-%d %H%M%S}.png"
        with TemporaryDirectory(dir=folder) as staging:
            pending = Path(staging) / "screen.png"
            with open(pending, "xb", opener=_private) as stream:
                _check(allowed)
                picture.save(stream, "PNG")
            _check(allowed)
            target.hardlink_to(pending)
    return target


def _windows_folder() -> Path:
    found = ctypes.c_void_p()
    folder = ctypes.create_string_buffer(_SCREENSHOTS)
    try:
        if ctypes.windll.shell32.SHGetKnownFolderPath(folder, 0x8000, None, ctypes.byref(found)) != 0 or not found.value:
            raise OSError("Screenshots folder unavailable")
        return Path(ctypes.wstring_at(found.value))
    finally:
        if found.value:
            ctypes.windll.ole32.CoTaskMemFree(found)


def _linux_folder() -> Path:
    try:
        name = subprocess.run(["xdg-user-dir", "PICTURES"], check=True, capture_output=True, text=True, timeout=2).stdout.removesuffix("\n")
    except FileNotFoundError:
        return Path.home() / "Pictures" / "Screenshots"
    if not Path(name).is_absolute():
        raise OSError("Pictures folder unavailable")
    return Path(name) / "Screenshots"


def capture_for(platform: str, env: Mapping[str, str]) -> Capture | None:
    if not importlib.util.find_spec("PIL"):
        return None
    if platform == "win32":
        folder, display = _windows_folder, None
    elif platform == "linux" and env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY") and env.get("XDG_SESSION_TYPE") != "wayland":
        if not features.check_feature("xcb"):
            return None
        folder, display = _linux_folder, env["DISPLAY"]
    else:
        return None

    def capture(allowed: Callable[[], bool]) -> Path:
        _check(allowed)
        return save_screen(folder(), datetime.now(), allowed, display)

    return capture
