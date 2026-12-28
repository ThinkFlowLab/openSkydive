"""The brightness of the screen: which words change it, and to what."""

import re
from collections.abc import Iterable
from typing import Literal

from ..messages import Message
from .answers import Reply
from .shortcut import sentence
from .sound import _BIT, _NUMBER, _PERCENT, STEP, number

Wish = Literal["up", "down"] | int
DARKEST = 1  # percent: 0 can turn the light of the screen off
_SCREEN = r"(?:the |my )?(?:screen|display)"
_THE = rf"(?:{_SCREEN} brightness|(?:the )?brightness of {_SCREEN})"  # brightness alone can be that of a picture or a video
_ZH, _MORE = r"屏幕?的?亮度", r"(?:一?点儿?|一些)"
_WAYS: tuple[tuple[Wish, re.Pattern[str]], ...] = (
    ("up", sentence(rf"make {_SCREEN}(?: a (?:little|bit))? brighter", rf"brighten {_SCREEN}{_BIT}", rf"turn {_THE} up{_BIT}", rf"turn up {_THE}{_BIT}",
                    rf"(?:increase|raise) {_THE}{_BIT}", rf"{_THE} up",
                    rf"(?:调高|提高|增加)(?:一点)?{_ZH}", rf"把?{_ZH}调[高大]{_MORE}?", rf"{_ZH}[高大]{_MORE}", rf"把?屏幕调亮{_MORE}?", rf"屏幕亮{_MORE}", r"调亮屏幕")),
    ("down", sentence(rf"make {_SCREEN}(?: a (?:little|bit))? dimmer", rf"dim {_SCREEN}{_BIT}", rf"turn {_THE} down{_BIT}", rf"turn down {_THE}{_BIT}",
                      rf"(?:lower|reduce|decrease) {_THE}{_BIT}", rf"{_THE} down",
                      rf"(?:调低|降低|减少)(?:一点)?{_ZH}", rf"把?{_ZH}调[低小]{_MORE}?", rf"{_ZH}[低小]{_MORE}", rf"把?屏幕调暗{_MORE}?", rf"屏幕暗{_MORE}", r"调暗屏幕")),
)
_TO = sentence(rf"(?:(?:set|turn|put) )?{_THE}(?: up| down)? (?:to|at) (?P<a>{_NUMBER}){_PERCENT}", rf"set {_THE} (?P<b>{_NUMBER}){_PERCENT}",
               rf"{_THE} (?P<c>{_NUMBER})(?: ?%| percent)", rf"把?{_ZH}[调设开]?[到为成](?:百分之)?(?P<d>{_NUMBER})%?")
_TITLES = {"up": Reply(Message("step.brighter"), "调高屏幕亮度"), "down": Reply(Message("step.dimmer"), "调低屏幕亮度")}
_SET = Reply(Message("step.brightness"), "调整屏幕亮度")


def requested(said: str) -> Wish | None:
    if heard := _TO.fullmatch(said):
        return number(next(filter(None, heard.groups()))) or None
    return next((wish for wish, words in _WAYS if words.fullmatch(said)), None)


def title(wish: Wish) -> Reply:
    return _SET if isinstance(wish, int) else _TITLES[wish]


def result(percent: int) -> Reply:
    return Reply(Message("done.brightness", percent=percent), f"屏幕亮度为 {percent}%。")


def target(wish: Wish, now: int, levels: Iterable[int]) -> int:
    """The level of the screen that is meant. One that goes no further stays where it is."""
    lit = [level for level in levels if level >= DARKEST]
    match wish:
        case "up":
            wanted, lit = now + STEP, [level for level in lit if level > now]
        case "down":
            wanted, lit = now - STEP, [level for level in lit if level < now]
        case percent:
            wanted = percent
    return min(lit, key=lambda level: abs(level - wanted), default=now)
