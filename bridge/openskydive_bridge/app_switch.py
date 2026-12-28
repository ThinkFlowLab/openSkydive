"""Switch to a uniquely named running app."""

import os
import re
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from . import foreground, instant, mac_activation, x11
from .computer_media import TAKES_WITHIN_S, settled

Switch = Callable[[Callable[[], bool]], bool]
Resolver = Callable[[str], Switch | None]
_SCRIPT_WITHIN_S = 1.5  # a switch is given up after 3 s (local_agent.ANSWERS_WITHIN_S)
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
        mac_activation.bring_forward(target.path, allowed, _SCRIPT_WITHIN_S)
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
    classes: tuple[str, ...]

    @property
    def app_class(self) -> str:
        return next(reversed(self.classes), "").casefold()


def _candidate(display: x11.Display, front: foreground.X11Front, window: int) -> LinuxTarget | str:
    pid = front._pid(window)
    program = instant._linux_program(pid) if pid else None
    classes = tuple(display.texts(window, "WM_CLASS"))
    if not program or not pid or program.casefold() == foreground.OWN_PROGRAM:
        return next(reversed(classes), "").casefold()
    return LinuxTarget(window, pid, program, classes)


def _unique(entries: list[LinuxTarget | str], name: str) -> LinuxTarget | None:
    unresolved = {item for item in entries if isinstance(item, str)}
    matches = [item for item in entries if isinstance(item, LinuxTarget) and name in (item.program.casefold(), item.app_class)]
    if len(matches) != 1 or name in unresolved or matches[0].app_class in unresolved:
        return None
    return matches[0]


def _active(display: x11.Display) -> tuple[int, int] | None:
    windows = display.cardinals(display.root, "_NET_ACTIVE_WINDOW")
    if not windows or not windows[0]:
        return None
    pid = foreground.X11Front(display)._pid(windows[0])
    return (windows[0], pid) if pid else None


def _named(display: x11.Display, name: str) -> LinuxTarget | None:
    windows = display.cardinals(display.root, "_NET_CLIENT_LIST")
    # X11 property reads stop at 1,024 entries. A partial list cannot establish uniqueness.
    if not windows or len(windows) >= 1024:
        return None
    front = foreground.X11Front(display)
    return _unique([_candidate(display, front, window) for window in windows], name)


@dataclass(frozen=True)
class LinuxSwitch:
    name: str
    target: LinuxTarget
    original: tuple[int, int]


def _linux_window(name: str) -> LinuxSwitch | None:
    display = x11.open_display()
    if display is None:
        return None
    try:
        if display.atom("_NET_ACTIVE_WINDOW") not in (display.cardinals(display.root, "_NET_SUPPORTED") or []):
            return None
        original = _active(display)
        target = _named(display, name)
        return LinuxSwitch(name, target, original) if target and original else None
    except (OSError, ValueError):
        return None
    finally:
        display.close()


def first_focus() -> bool:
    if x11.session_problem() is not None:
        return False
    display = x11.open_display()
    if display is None:
        return False
    try:
        return display.wait_for_switch(0, TAKES_WITHIN_S)
    finally:
        display.close()


def linux_in_front(name: str) -> bool:
    if x11.session_problem() is not None:
        return False
    window = _linux_window(name.casefold())
    return window is not None and window.original == (window.target.window, window.target.pid)


def _ask_linux(display: x11.Display, request: LinuxSwitch, allowed: Callable[[], bool]) -> bool:
    target = request.target
    if not allowed() or _named(display, request.name) != target:
        return False
    current = _active(display)
    if current == (target.window, target.pid):
        return True
    if current != request.original or not allowed():
        return False
    subprocess.run([_XDOTOOL, "windowactivate", str(target.window)], check=True, timeout=1, capture_output=True)
    return settled(lambda: not allowed() or _in_front(display, target))


def _in_front(display: x11.Display, target: LinuxTarget) -> bool:
    return display.cardinals(display.root, "_NET_ACTIVE_WINDOW") == [target.window]


def _activate_linux(request: LinuxSwitch, allowed: Callable[[], bool]) -> bool:
    target = request.target
    display = x11.open_display()
    if display is None:
        return False
    try:
        if not _in_front(display, target) and not _ask_linux(display, request, allowed):
            return False
        return allowed() and _named(display, request.name) == target and _in_front(display, target) and allowed()
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    finally:
        display.close()


def _linux(name: str) -> Switch | None:
    request = _linux_window(name.casefold())
    if request is None:
        return None
    return lambda allowed: _activate_linux(request, allowed)


def _windows(name: str) -> Switch | None:
    view = foreground.app_shower("win32")
    if not isinstance(view, foreground.WindowsShow):
        return None
    original = view.active()
    target = view.named_window(name)
    if target is None:
        return None

    return _windows_switch(view, lambda: view.named_window(name) == target, original, target)


def next_window() -> Switch | None:
    view = foreground.app_shower("win32")
    if not isinstance(view, foreground.WindowsShow):
        return None
    original, target = view.active(), view.next_window()
    if target is None:
        return None

    def still_next() -> bool:
        return view.active() in (target, None) or view.next_window() == target

    return _windows_switch(view, still_next, original, target)


def _windows_switch(view: foreground.WindowsShow, found: Callable[[], bool], original: tuple[int, int] | None, target: tuple[int, int]) -> Switch:
    expected = original, target, None  # no window is in front while the focus changes hands

    def show(allowed: Callable[[], bool]) -> bool:
        def current() -> bool:
            return allowed() and found() and original is not None and view.active() in expected and allowed()

        if view.active() != target and not view.bring(target[1], current):
            return False
        return current() and view.active() == target and allowed()

    return show


def for_platform(platform: str) -> Resolver | None:
    if platform == "linux" and x11.session_problem() is None and os.access(_XDOTOOL, os.X_OK):
        return _linux
    if platform == "win32":
        return _windows
    return resolve if platform == "darwin" else None
