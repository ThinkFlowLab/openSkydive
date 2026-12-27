"""The sound of the computer: which words change it, and to what."""

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Protocol

from ..messages import Message
from .answers import Reply
from .shortcut import sentence

STEP = 10  # percent, for louder and quieter
NEAR = 2  # percent that an output may round a volume


@dataclass(frozen=True)
class Level:
    percent: int
    muted: bool


class NoSound(Exception):
    """No output whose sound can be read or set, or it did not take the change. The text is for a log."""


class Sound(Protocol):
    """Each method raises ``NoSound``."""

    def level(self) -> Level: ...
    def set_percent(self, wanted: int, now: int) -> None: ...
    def set_muted(self, muted: bool) -> None: ...


@dataclass(frozen=True)
class Change:
    action: str
    words: re.Pattern[str]
    title: Reply
    wants: Callable[[re.Match[str], Level], Level | None]  # None: these words are for the model after all
    done: Callable[[Level], Reply]
    may_mean_the_answer: bool  # "it" can be what the model just did
    key: Reply  # what the person can press for it
    quiet: bool  # cloud voice says nothing of it: it is heard, or shown when nothing plays, and after "mute" nothing can be heard


_ONES = {word: value for value, word in enumerate("zero one two three four five six seven eight nine".split())}
_TEENS = {word: value for value, word in enumerate(
    "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), 10)}
_TENS = {word: value for value, word in zip(range(20, 100, 10), "twenty thirty forty fifty sixty seventy eighty ninety".split())}
_WORDS = _ONES | _TEENS | _TENS | {
    f"{tens}{gap}{one}": _TENS[tens] + _ONES[one] for tens in _TENS for one in _ONES if one != "zero" for gap in " -"
} | dict.fromkeys(("hundred", "a hundred", "one hundred", "full", "max", "maximum", "最大"), 100) | dict.fromkeys(("half", "一半"), 50)
_DIGITS = "零一二三四五六七八九"
_WORDS |= {(_DIGITS[tens] if tens > 1 else "") + ("十" if tens else "") + (_DIGITS[ones] if ones or not tens else ""): tens * 10 + ones
           for tens in range(10) for ones in range(10)} | {"一百": 100}
_NUMBER = "|".join((r"\d{1,3}", *sorted(_WORDS, key=len, reverse=True)))


def number(words: str) -> int | None:
    """A percentage in digits or in words, or None when it is more than all."""
    value = _WORDS[words] if words in _WORDS else int(words)
    return value if value <= 100 else None


def stayed(before: Level, wanted: Level, now: Level) -> bool:
    """Whether the output did not take a change. A level that is neither is somebody's own, and what is told."""
    kept_percent = abs(now.percent - before.percent) <= NEAR < abs(now.percent - wanted.percent)
    return kept_percent or (now.muted == before.muted != wanted.muted)


def _louder(heard: re.Match[str], now: Level) -> Level:
    return Level(max(now.percent, min(100, now.percent + STEP)), muted=False)  # Linux can play at more than 100 %


def _muted(heard: re.Match[str], now: Level) -> Level:
    return replace(now, muted=True)


def _unmuted(heard: re.Match[str], now: Level) -> Level:
    return replace(now, muted=False)


def _quieter(heard: re.Match[str], now: Level) -> Level:
    return replace(now, percent=max(0, now.percent - STEP))


def _to(heard: re.Match[str], now: Level) -> Level | None:
    wanted = number(next(filter(None, heard.groups())))
    return None if wanted is None else Level(wanted, muted=False)


def _volume(level: Level) -> Reply:
    return Reply(Message("done.volume", percent=level.percent), f"音量为 {level.percent}%。")


_UP, _DOWN = Reply(Message("step.louder"), "调大音量"), Reply(Message("step.quieter"), "调小音量")
_SET = Reply(Message("step.volume"), "调整音量")
_PERCENT = r"(?: ?%| percent)?"
_BIT = r"(?: a (?:little|bit))?"
_THE_SOUND = r"(?:the )?(?:volume|sound)"
_OUTPUT = r"(?: (?:the )?(?:sound|volume|computer|speakers?))?"
_VOLUME_KEYS, _MUTE_KEY = Reply(Message("step.volumeKeys"), "音量键"), Reply(Message("step.muteKey"), "静音键")
CHANGES = (
    Change("louder", sentence(r"(?:a (?:little|bit) )?louder", rf"turn {_THE_SOUND} up{_BIT}", rf"turn up {_THE_SOUND}{_BIT}", r"volume up",
                              r"(?:大声|响)一?点儿?", r"(?:调大|调高|增大|提高)(?:一点)?(?:音量|声音)", r"(?:音量|声音)调?[大高]一?点儿?", r"把(?:音量|声音)调[大高](?:一?点儿?)?"),
           _UP, _louder, _volume, may_mean_the_answer=False, key=_VOLUME_KEYS, quiet=True),
    Change("louder_it", sentence(r"make it (?:a (?:little|bit) )?louder", rf"turn it up{_BIT}"), _UP, _louder, _volume, may_mean_the_answer=True, key=_VOLUME_KEYS, quiet=True),
    Change("quieter", sentence(r"(?:a (?:little|bit) )?quieter", rf"turn {_THE_SOUND} down{_BIT}", rf"turn down {_THE_SOUND}{_BIT}", r"volume down",
                               r"小声一?点儿?", r"(?:调小|调低|减小|降低)(?:一点)?(?:音量|声音)", r"(?:音量|声音)调?[小低]一?点儿?", r"把(?:音量|声音)调[小低](?:一?点儿?)?"),
           _DOWN, _quieter, _volume, may_mean_the_answer=False, key=_VOLUME_KEYS, quiet=True),
    Change("quieter_it", sentence(r"make it (?:a (?:little|bit) )?quieter", rf"turn it down{_BIT}"), _DOWN, _quieter, _volume,
           may_mean_the_answer=True, key=_VOLUME_KEYS, quiet=True),
    Change("volume", sentence(rf"(?:(?:set|turn|put) )?(?:the )?(?:volume|sound)(?: up| down)? (?:to|at) (?P<a>{_NUMBER}){_PERCENT}",
                              rf"turn (?:up|down) {_THE_SOUND} to (?P<b>{_NUMBER}){_PERCENT}",
                              rf"(?:set|turn|put) (?:the )?volume (?P<c>{_NUMBER}){_PERCENT}", rf"(?:the )?volume (?P<d>{_NUMBER})(?: ?%| percent)",
                              rf"把?(?:(?:音量|声音)[调设开]?[到为成]|音量)(?:百分之)?(?P<e>{_NUMBER})%?"),
           _SET, _to, _volume, may_mean_the_answer=False, key=_VOLUME_KEYS, quiet=True),
    Change("volume_or_book", sentence(rf"(?:the )?volume (?P<a>{_NUMBER})"), _SET, _to, _volume, may_mean_the_answer=True, key=_VOLUME_KEYS, quiet=True),
    Change("mute", sentence(rf"mute{_OUTPUT}", r"turn (?:the )?sound off|turn off (?:the )?sound", r"静音|关[掉闭]?声音"),
           Reply(Message("step.mute"), "静音"), _muted,
           lambda level: Reply(Message("done.muted"), "电脑已静音，麦克风没有静音。"), may_mean_the_answer=False, key=_MUTE_KEY, quiet=True),
    Change("unmute", sentence(rf"unmute{_OUTPUT}", r"turn (?:the )?sound (?:back )?on|turn on (?:the )?sound", r"取消静音|打?开声音"),
           Reply(Message("step.unmute"), "取消静音"), _unmuted,
           lambda level: Reply(Message("done.unmuted"), "电脑的声音已打开，麦克风没有变化。"), may_mean_the_answer=False, key=_MUTE_KEY, quiet=False),
)
