"""Save one screenshot as a private PNG."""

from __future__ import annotations

import importlib.util
import os
import subprocess
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from . import screen_stream as screen
from .windows_folders import known_folder

if importlib.util.find_spec("PIL"):
    from PIL import Image, ImageGrab, features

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
        return _save(picture, folder, now, allowed)


def _main_display() -> tuple[int, screen.Rect] | None:
    for display in screen.list_displays():
        if display["main"]:
            return display["id"], (display["x"], display["y"], display["width"], display["height"])
    return None


def save_mac_screen(allowed: Callable[[], bool]) -> Path:
    _check(allowed)
    main = _main_display()
    if main is None:
        raise screen.ScreenStreamUnavailable("No main display")
    display, region = main
    _check(allowed)
    args = ["--require-access", "--display", str(display)]
    with screen.ScreenStream(region=region, extra_args=args, start_timeout=1.5) as stream:
        _check(allowed)
        if (stream.display_id, stream.region) != main:
            raise screen.ScreenStreamError("Unexpected display")
        frame = stream.wait_newer(0, 0.6)
        if frame is None:
            raise TimeoutError("No screen frame")
    _check(allowed)
    if _main_display() != main:
        raise screen.ScreenStreamError("Main display changed")
    with frame.image() as picture:
        return _save(picture, Path.home() / "Desktop", datetime.now(), allowed)


def _save(picture: Image.Image, folder: Path, now: datetime, allowed: Callable[[], bool]) -> Path:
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


def windows_screenshots(flags: int) -> Path:
    return known_folder(_SCREENSHOTS, flags, "Screenshots")


def _windows_folder() -> Path:
    return windows_screenshots(0x8000)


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
    if platform == "darwin":
        return save_mac_screen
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
