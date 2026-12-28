"""Hide a single running Mac app by its process and bundle identity."""

import re
import subprocess
from collections.abc import Callable

from . import app_switch, instant

_HIDE = re.compile(r"(?:hide |隐藏 *)([\w][\w .+&'()-]*)", re.I)
_MAC = """
use framework "AppKit"
on run args
    set proc to current application's NSRunningApplication's runningApplicationWithProcessIdentifier:((item 1 of args) as integer)
    if proc is missing value then return false
    considering case
        if (proc's bundleIdentifier() as text) is not (item 2 of args) then return false
        if (proc's bundleURL()'s |path|() as text) is not (item 3 of args) then return false
    end considering
    if proc's isTerminated() then return false
    if proc's isHidden() then return true
    if not (proc's hide()) then return false
    repeat 20 times
        current application's NSRunLoop's currentRunLoop()'s runUntilDate:(current application's NSDate's dateWithTimeIntervalSinceNow:0.025)
        if proc's isTerminated() then return false
        if proc's isHidden() then return true
    end repeat
    return false
end run
"""


def requested(text: str) -> str | None:
    match = _HIDE.fullmatch(instant.whole_command(text) or "")
    if not match:
        return None
    name = match[1]
    if not text.strip().endswith(name):
        return None
    if name in {"所有应用", "全部应用"} or re.search(r"\b(?:and|then)\b|然后|接着|标签页", name, re.I):
        return None
    return name


def _hide(target: app_switch.MacTarget) -> bool:
    try:
        answer = subprocess.run(["/usr/bin/osascript", "-e", _MAC, str(target.pid), target.bundle, target.path],
                                capture_output=True, check=True, text=True, timeout=2)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return False
    return answer.stdout.strip() == "true"


def resolve(name: str) -> app_switch.Switch | None:
    target = app_switch.lookup(name)
    if target is None:
        return None

    def hide(allowed: Callable[[], bool]) -> bool:
        return allowed() and app_switch.lookup(name) == target and allowed() and _hide(target)

    return hide


def for_platform(platform: str) -> app_switch.Resolver | None:
    return resolve if platform == "darwin" else None
