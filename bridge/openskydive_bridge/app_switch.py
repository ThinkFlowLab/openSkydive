"""Switch to a uniquely named running app on macOS."""

import os
import re
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from . import foreground, instant, x11
from .computer_media import settled

Switch = Callable[[Callable[[], bool]], bool]
Resolver = Callable[[str], Switch | None]
_SWITCH = re.compile(r"(?:switch to |切换到 *)([\w][\w .+&'()-]*)", re.I)


def switch_name(text: str) -> str | None:
    match = _SWITCH.fullmatch(instant.whole_command(text) or "")
    if not match or instant.match(text) is not None:
        return None
    name = match[1]
    if not text.strip().endswith(name):
        return None
    if re.search(r"\b(?:and|then)\b|然后|接着|标签页", name, re.I):
        return None
    return name


@dataclass(frozen=True)
class MacTarget:
    label: str
    pid: int
    path: str
    bundle: str


def _records(listing: str) -> Iterator[tuple[str, str]]:
    starts = list(foreground._ENTRY.finditer(listing))
    for index, entry in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(listing)
        block = listing[entry.end():end]
        if 'type="Foreground"' in block:
            yield entry[1], block


def _target(label: str, path: str, block: str) -> MacTarget | None:
    bundle = foreground._value(foreground._ENTRY_ID.search(block))
    pid = foreground._value(foreground._PID.search(block))
    if not bundle or bundle == foreground.OWN_BUNDLE_ID or not pid or not int(pid):
        return None
    if not path.startswith("/") or not path.endswith(".app"):
        return None
    return MacTarget(label, int(pid), path, bundle)


def named_mac(listing: str, name: str) -> MacTarget | None:
    found = None
    for label, block in _records(listing):
        path = foreground._value(foreground._ENTRY_PATH.search(block)) or ""
        if name.casefold() not in (label.casefold(), Path(path).stem.casefold()):
            continue
        if found is not None or (found := _target(label, path, block)) is None:
            return None
    return found


def lookup(name: str) -> MacTarget | None:
    try:
        listing = subprocess.run(["/usr/bin/lsappinfo", "list"], check=True, capture_output=True, text=True, timeout=1)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return named_mac(listing.stdout, name)


def activate(name: str, target: MacTarget, allowed: Callable[[], bool]) -> bool:
    front = foreground.MacForeground()
    active = front.front()
    if not allowed() or lookup(name) != target or not allowed():
        return False
    if active == target.pid:
        return front.front() == target.pid and allowed()
    try:
        subprocess.run(["/usr/bin/open", "-a", target.path], check=True, capture_output=True, timeout=1)
    except subprocess.SubprocessError as error:
        raise OSError("cannot confirm activation") from error
    return settled(lambda: front.front() == target.pid) and allowed()


def resolve(name: str) -> Switch | None:
    target = lookup(name)
    if target is None:
        return None

    def show(allowed: Callable[[], bool]) -> bool:
        return allowed() and activate(name, target, allowed)

    return show


_XDOTOOL = "/usr/bin/xdotool"


@dataclass(frozen=True)
class LinuxTarget:
    window: int
    pid: int
    program: str
    app_class: str


def _candidate(display: x11.Display, front: foreground.X11Front, window: int, name: str) -> LinuxTarget | None:
    pid = front._pid(window)
    program = instant._linux_program(pid) if pid else None
    app_class = next(reversed(display.texts(window, "WM_CLASS")), "")
    if not program or not pid or program.casefold() == foreground.OWN_PROGRAM:
        if app_class.casefold() == name:
            raise ValueError("unverified window with matching class")
        return None
    if name not in (program.casefold(), app_class.casefold()):
        return None
    return LinuxTarget(window, pid, program, app_class)


def _named(display: x11.Display, name: str) -> LinuxTarget | None:
    windows = display.cardinals(display.root, "_NET_CLIENT_LIST")
    # X11 property reads stop at 1,024 entries. A partial list cannot establish uniqueness.
    if not windows or len(windows) >= 1024:
        return None
    front = foreground.X11Front(display)
    matches = [
        target for window in windows
        if (target := _candidate(display, front, window, name)) is not None
    ]
    return matches[0] if len(matches) == 1 else None


def _linux_window(name: str) -> LinuxTarget | None:
    display = x11.open_display()
    if display is None:
        return None
    try:
        if display.atom("_NET_ACTIVE_WINDOW") not in (display.cardinals(display.root, "_NET_SUPPORTED") or []):
            return None
        return _named(display, name)
    except (OSError, ValueError):
        return None
    finally:
        display.close()


def _ask_linux(display: x11.Display, name: str, target: LinuxTarget, allowed: Callable[[], bool]) -> bool:
    if not allowed() or _named(display, name) != target or not allowed():
        return False
    subprocess.run([_XDOTOOL, "windowactivate", str(target.window)], check=True, timeout=1, capture_output=True)
    return settled(lambda: not allowed() or _in_front(display, target))


def _in_front(display: x11.Display, target: LinuxTarget) -> bool:
    return display.cardinals(display.root, "_NET_ACTIVE_WINDOW") == [target.window]


def _activate_linux(name: str, target: LinuxTarget, allowed: Callable[[], bool]) -> bool:
    display = x11.open_display()
    if display is None:
        return False
    try:
        if not _in_front(display, target) and not _ask_linux(display, name, target, allowed):
            return False
        return allowed() and _named(display, name) == target and _in_front(display, target) and allowed()
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    finally:
        display.close()


def _linux(name: str) -> Switch | None:
    key = name.casefold()
    target = _linux_window(key)
    if target is None:
        return None
    return lambda allowed: _activate_linux(key, target, allowed)


def for_platform(platform: str) -> Resolver | None:
    if platform == "linux" and x11.session_problem() is None and os.access(_XDOTOOL, os.X_OK):
        return _linux
    return resolve if platform == "darwin" else None
