"""Hide a single running Mac app by its process and bundle identity."""

import re
import subprocess
from collections.abc import Callable
from pathlib import Path

from . import app_switch, instant, screen_stream

_HIDE = re.compile(r"(?:hide |隐藏 *)([\w][\w .+&'()-]*)", re.I)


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


def _hide(helper: Path, target: app_switch.MacTarget) -> bool:
    try:
        answer = subprocess.run([str(helper), "--hide-app", str(target.pid), target.bundle, target.path],
                                capture_output=True, check=True, text=True, timeout=2)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return False
    return answer.stdout.strip() == "true"


def resolve(name: str) -> app_switch.Switch | None:
    helper = screen_stream.bundled_helper() or screen_stream.DEFAULT_HELPER
    if not helper.is_file():
        return None
    target = app_switch.lookup(name)
    if target is None:
        return None

    def hide(allowed: Callable[[], bool]) -> bool:
        return allowed() and app_switch.lookup(name) == target and allowed() and _hide(helper, target)

    return hide


def for_platform(platform: str) -> app_switch.Resolver | None:
    return resolve if platform == "darwin" else None
