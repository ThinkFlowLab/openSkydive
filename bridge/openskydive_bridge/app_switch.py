"""Switch to a uniquely named running app."""

import re
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from . import foreground, instant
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


def _windows(name: str) -> Switch | None:
    view = foreground.app_shower("win32")
    if not isinstance(view, foreground.WindowsShow):
        return None
    original = view.active()
    target = view.named_window(name)
    if target is None:
        return None

    return _windows_switch(view, name, original, target)


def _windows_switch(view: foreground.WindowsShow, name: str, original: tuple[int, int] | None, target: tuple[int, int]) -> Switch:
    def show(allowed: Callable[[], bool]) -> bool:
        def current() -> bool:
            return (allowed() and view.named_window(name) == target and original is not None
                    and view.active() in (original, target) and allowed())

        if view.active() != target and not view.bring(target[1], current):
            return False
        return current() and view.active() == target and allowed()

    return show


def for_platform(platform: str) -> Resolver | None:
    if platform == "win32":
        return _windows
    return resolve if platform == "darwin" else None
