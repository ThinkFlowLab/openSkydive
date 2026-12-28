"""Scrolling, with the wheel where it goes far enough: Page Down and the arrows would change a list or a slider that has the keyboard."""

import asyncio
from dataclasses import replace
from time import monotonic

from .shortcut import GECKO, Shortcut, Way, Wheel, sentence

_PAGE = {"darwin": 0.65, "win32": 0.9}  # Mac page height includes the browser bars.
_LITTLE = {"darwin": 0.25, "win32": 0.3}
# Fractional Windows UI Automation scrolls can reset the other axis in Chromium.
_SIDEWAYS = {"darwin": _LITTLE["darwin"], "win32": 1}
_FARTHER_THAN_ANY_PAGE = 10_000  # the driver counts in 32 bits: a window of 2000 px could turn a million


def turns_in(browser: str, platform: str, way: Way) -> Way:
    """Firefox on Windows goes by lines of text: half as far as Chrome in 16 px. With twice the turns, 20 px goes past a page."""
    if browser.casefold() in ("firefox", "mozilla firefox") and platform == "win32" and isinstance(way, Wheel) and way.direction in ("up", "down"):
        return replace(way, pages=way.pages * 1.5)
    return way


CONTINUOUS = (
    Shortcut(
        "scroll_keep_down", sentence(r"keep scrolling(?: down)?", r"继续(?:向下|往下)?滚动"),
        {system: Wheel("down", pages) for system, pages in _LITTLE.items()},
        step="keepDown", step_zh="持续向下滚动，最多30秒", done="keptDown", done_zh="已向下滚动并停止。",
    ),
    Shortcut(
        "scroll_keep_up", sentence(r"keep scrolling up", r"继续(?:向上|往上)滚动"),
        {system: Wheel("up", pages) for system, pages in _LITTLE.items()},
        step="keepUp", step_zh="持续向上滚动，最多30秒", done="keptUp", done_zh="已向上滚动并停止。",
    ),
)
INTERVALS = (0.25, 0.6, 1.2)


class Scrolling:
    def __init__(self) -> None:
        self._stop = asyncio.Event()
        self._quiet = asyncio.Event()
        self._quiet.set()
        self._until = monotonic() + 30
        self._speed = 1
        self.voice_epoch = object()

    def stop(self) -> None:
        self._stop.set()
        self._quiet.set()

    def speaking(self, paused: bool) -> None:
        if paused:
            self.voice_epoch = object()
            self._quiet.clear()
        else:
            self._quiet.set()

    async def ready_to_scroll(self) -> bool:
        while not self._quiet.is_set() and self.active():
            try:
                await asyncio.wait_for(self._quiet.wait(), self._until - monotonic())
            except TimeoutError:
                self.stop()
        return self.active()

    def active(self) -> bool:
        return not self._stop.is_set() and monotonic() < self._until

    def steer(self, words: str) -> bool:
        if not self.active():
            return False
        match words:
            case "faster" | "快一点" | "快点":
                self._speed = max(0, self._speed - 1)
            case "slower" | "慢一点" | "慢点":
                self._speed = min(len(INTERVALS) - 1, self._speed + 1)
            case "stop" | "stop scrolling" | "停止" | "停" | "停止滚动":
                self.stop()
            case _:
                return False
        return True

    async def again(self) -> bool:
        try:
            await asyncio.wait_for(self._stop.wait(), INTERVALS[self._speed])
        except TimeoutError:
            return self.active()
        return False


COMMANDS = (
    *CONTINUOUS,
    Shortcut(
        "scroll_right", sentence(r"scroll right", r"(?:向|往)右滚动?"),
        {system: Wheel("right", pages) for system, pages in _SIDEWAYS.items()},
        step="scrollRight", step_zh="向右滚动", done="scrollRight", done_zh="已向右滚动。",
    ),
    Shortcut(
        "scroll_left", sentence(r"scroll left", r"(?:向|往)左滚动?"),
        {system: Wheel("left", pages) for system, pages in _SIDEWAYS.items()},
        step="scrollLeft", step_zh="向左滚动", done="scrollLeft", done_zh="已向左滚动。",
    ),
    Shortcut(
        "scroll_down",
        sentence(r"(?:scroll|page|go) down(?: (?:a|one) page)?|scroll", r"(?:向|往)?下(?:滚动?|翻)(?:一?页)?|(?:页面)?(?:向|往)下"),
        {system: Wheel("down", pages) for system, pages in _PAGE.items()},
        step="scrollDown", step_zh="向下滚动", done="scrollDown", done_zh="已向下滚动。",
    ),
    Shortcut(
        "scroll_up",
        sentence(r"(?:scroll|page|go) (?:back )?up(?: (?:a|one) page)?", r"(?:向|往)?上(?:滚动?|翻)(?:一?页)?|(?:页面)?(?:向|往)上"),
        {system: Wheel("up", pages) for system, pages in _PAGE.items()},
        step="scrollUp", step_zh="向上滚动", done="scrollUp", done_zh="已向上滚动。",
    ),
    Shortcut(
        "scroll_down_little",
        sentence(r"(?:scroll )?down (?:a (?:little|bit|little bit|touch)|slightly)|scroll a (?:little|bit)(?: down)?", r"(?:向|往)?下(?:滚动?|翻)?一?点儿?"),
        {system: Wheel("down", pages) for system, pages in _LITTLE.items()},
        step="scrollDownLittle", step_zh="向下滚动一点", done="scrollDownLittle", done_zh="已向下滚动一点。",
    ),
    Shortcut(
        "scroll_up_little",
        sentence(r"(?:scroll )?up (?:a (?:little|bit|little bit|touch)|slightly)|scroll a (?:little|bit) up", r"(?:向|往)?上(?:滚动?|翻)?一?点儿?"),
        {system: Wheel("up", pages) for system, pages in _LITTLE.items()},
        step="scrollUpLittle", step_zh="向上滚动一点", done="scrollUpLittle", done_zh="已向上滚动一点。",
    ),
    Shortcut(
        "scroll_top",
        sentence(r"(?:scroll|go|jump)(?: back)?(?: up)?(?: all the way)? to the (?:very )?top(?: of the page)?|scroll all the way up|back to top", r"(?:滚动?|回|翻)?到(?:页面)?(?:最顶部|顶部|最上面|最上方|开头)|回到?顶部"),
        {"darwin": Wheel("up", _FARTHER_THAN_ANY_PAGE), "win32": "home"},
        keys_in=dict.fromkeys(GECKO, {"win32": "home"}),  # one turn of the wheel moves by a page at most there
        step="scrollTop", step_zh="滚动到顶部", done="scrollTop", done_zh="已滚动到顶部。",
    ),
    Shortcut(
        "scroll_bottom",
        sentence(r"(?:scroll|go|jump)(?: down)?(?: all the way)? to the (?:very )?(?:bottom|end)(?: of the page)?|scroll all the way down", r"(?:滚动?|翻)?到(?:页面)?(?:最底部|底部|最下面|最下方|末尾)"),
        {"darwin": Wheel("down", _FARTHER_THAN_ANY_PAGE), "win32": "end"},
        keys_in=dict.fromkeys(GECKO, {"win32": "end"}),
        step="scrollBottom", step_zh="滚动到底部", done="scrollBottom", done_zh="已滚动到底部。",
    ),
)
