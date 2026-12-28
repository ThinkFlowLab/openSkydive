"""Where the video of the browser in front should play: by how much, or from which time."""

import re
from dataclasses import dataclass
from typing import Literal

from ..messages import Message
from .answers import Reply
from .shortcut import sentence
from .timers import _quantity

_EN = r"(?:[0-9]{1,4}|[a-z]+(?:[ -][a-z]+)?) (?:second|sec|minute|min)s?"
_ZH = r"(?:[0-9]{1,4}|[一二两三四五六七八九十]{1,3}) ?(?:秒钟?|分钟)"
_AMOUNT = re.compile(r"(.+?) ?(?:(?P<seconds>seconds?|secs?|秒钟?)|minutes?|mins?|分钟)")
_CLOCK = r"(?:[0-9]{1,2}:)?[0-9]{1,2}:[0-9]{2}"
_SPOKEN = r"[0-9]{1,3} minutes?(?: (?:and )?[0-9]{1,2} seconds?)?|[0-9]{1,3} ?分(?:钟|[0-9]{1,2} ?秒)?"
_VIDEO = r"(?: (?:in|of) (?:the|this) video)?"

_FORWARD = sentence(rf"(?:skip|(?:skip|go|jump) (?:ahead|forward)|(?:fast )?forward)(?: by)? (?P<en>{_EN}){_VIDEO}", rf"(?:快进|前进|向前跳|往前跳|跳过) ?(?P<zh>{_ZH})")
_BACK = sentence(rf"(?:(?:skip|go|jump) back|rewind)(?: by)? (?P<en>{_EN}){_VIDEO}", rf"(?:快退|后退|倒退|往回跳|回退) ?(?P<zh>{_ZH})")
_TO = sentence(rf"(?:go|jump|skip) to (?P<en>{_CLOCK}|{_SPOKEN}){_VIDEO}", rf"(?:视频)?(?:跳到|跳转到|快进到|后退到) ?(?P<zh>{_CLOCK}|{_SPOKEN})")
_START = sentence(r"start over|(?:start|play) (?:the|this) video (?:over|from the (?:beginning|start))|restart (?:the|this) video",
                  r"从头(?:开始)?(?:播放|看)(?:视频)?|重新播放(?:这个)?视频")

Way = Literal["by", "to"]
CLEAR_S = 0.5  # what a player's own clock can be off by


@dataclass(frozen=True)
class Seek:
    way: Way
    seconds: int
    title: Message
    chinese: bool

    def place(self, now: float, end: float) -> float | None:
        """The second it leads to. None where the video has no such second."""
        wanted = max(0.0, now + self.seconds) if self.way == "by" else self.seconds
        return wanted if wanted < end else None


def moved(before: float, now: float, place: float, played: float, near: float) -> bool:
    """Whether a video went to ``place``. By itself it can have played on for up to ``played`` seconds, or have stood still."""
    def off(start: float) -> float:
        return max(start - now, now - start - played, 0.0)

    return off(place) <= near and (abs(before - place) < CLEAR_S or off(before) > off(place) + CLEAR_S)


def clock(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{rest:02}" if hours else f"{minutes}:{rest:02}"


def _amount(words: str) -> int | None:
    heard = _AMOUNT.fullmatch(words)
    number = _quantity(heard[1]) if heard else None
    return number * (1 if heard["seconds"] else 60) if number else None


def _time(words: str) -> int | None:
    parts = [int(part) for part in re.findall("[0-9]+", words)]
    if ":" not in words and not re.search("second|秒", words):
        parts.append(0)
    *hours, minutes, seconds = parts
    if seconds > 59 or hours and minutes > 59:
        return None
    return sum(hours) * 3600 + minutes * 60 + seconds


def _seek(way: Way, seconds: int | None, code: str, title: str, chinese: bool) -> Seek | None:
    if seconds is None:
        return None
    message, shown = Message(f"step.{code}", time=clock(abs(seconds))), title.format(time=clock(abs(seconds)))
    return Seek(way, seconds, Reply(message, shown).spoken(chinese), chinese)


def request(words: str, chinese: bool) -> Seek | None:
    said = words.casefold()
    if _START.fullmatch(said):
        return _seek("to", 0, "videoStart", "从头播放视频", chinese)
    if heard := _FORWARD.fullmatch(said):
        return _seek("by", _amount(heard["en"] or heard["zh"]), "videoForward", "视频快进 {time}", chinese)
    if (heard := _BACK.fullmatch(said)) and (seconds := _amount(heard["en"] or heard["zh"])):
        return _seek("by", -seconds, "videoBack", "视频后退 {time}", chinese)
    if heard := _TO.fullmatch(said):
        return _seek("to", _time(heard["en"] or heard["zh"]), "videoTo", "视频跳到 {time}", chinese)
    return None
