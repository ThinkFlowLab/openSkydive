"""Put the windows of two named apps side by side on Windows."""

import re
from collections.abc import Callable

from . import app_switch, foreground, instant, window_tile
from .commands.websites import Page
from .messages import Message

_NAME = r"[\w][\w .+&'()-]*?"
_AND = r"(?:, *(?:and )?| and )"
_PAIRS = tuple(re.compile(pattern, re.I) for pattern in (
    rf"(?:put )?(?P<left>{_NAME}) (?:on the )?left{_AND}(?P<right>{_NAME}) (?:on the )?right",
    rf"(?:put )?(?P<right>{_NAME}) (?:on the )?right{_AND}(?P<left>{_NAME}) (?:on the )?left",
    rf"(?:把 *)?(?P<left>{_NAME}) *(?:放在?|在)?左边?[,，] *(?:把 *)?(?P<right>{_NAME}) *(?:放在?|在)?右边?",
    rf"(?:把 *)?(?P<right>{_NAME}) *(?:放在?|在)?右边?[,，] *(?:把 *)?(?P<left>{_NAME}) *(?:放在?|在)?左边?",
))
_NO_NAME = re.compile(r"\b(?:and|then|it|this|that|window|half|the|not|never|don't|dont)\b|然后|接着|窗口|半屏|^(?:别|不要|不用|请勿|勿)", re.I)
Pair = tuple[str, str]
Resolver = Callable[[Pair], app_switch.Switch | None]


def requested(text: str) -> Pair | None:
    command = instant.whole_command(text) or ""
    for pattern in _PAIRS:
        if (match := pattern.fullmatch(command)) and not any(map(_NO_NAME.search, match.groups())):
            return match["left"], match["right"]
    return None


def page(pair: Pair, chinese: bool) -> Page:
    left, right = pair
    title, result = Message("step.windowPair", left=left, right=right), Message("done.windowPair", left=left, right=right)
    if chinese:
        title, result = title.worded(f"把“{left}”放在左边，“{right}”放在右边"), result.worded(f"“{left}”在左边，“{right}”在右边。")
    return Page(f"{left}, {right}", title, result, chinese)


def for_platform(system: str, move: app_switch.Resolver | None) -> Resolver | None:
    """``move``: what puts the window in front on a half."""
    switch = app_switch.for_platform(system) if system == "win32" else None
    return None if switch is None or move is None else lambda pair: _resolve(pair, switch, move)


def _resolve(pair: Pair, switch: app_switch.Resolver, move: app_switch.Resolver) -> app_switch.Switch | None:
    view = foreground.app_shower("win32")
    if not isinstance(view, foreground.WindowsShow):
        return None
    left, right = map(view.named_window, pair)
    if left is None or right is None or left == right or not window_tile.on_one_screen(view._user32, (left[1], right[1])):
        return None

    def apply(allowed: Callable[[], bool]) -> bool:
        return all(_placed(name, half, switch, move, allowed) for name, half in ((pair[1], "right"), (pair[0], "left")))

    return apply


def _placed(name: str, half: str, switch: app_switch.Resolver, move: app_switch.Resolver, allowed: Callable[[], bool]) -> bool:
    show = switch(name)
    if show is None or not show(allowed):
        return False
    place = move(half) or move(f"already {half}")
    return place is not None and place(allowed)
