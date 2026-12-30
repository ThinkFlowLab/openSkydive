"""Whole requests for timers, wall-clock alarms and local reminders."""

import re
from datetime import time
from fractions import Fraction
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..voice_numbers import one_form, reads_two_ways

MAX_DELAY = 7 * 86400
Operation = Literal["list", "remaining", "stop", "snooze", "snooze_timer"]
_OPERATIONS: dict[str, Operation] = {
    "list timers": "list", "list my timers": "list", "查看计时器": "list",
    "how long is left": "remaining", "how long is left on the timer": "remaining", "计时器还剩多久": "remaining",
    "stop the timer": "stop", "cancel the timer": "stop", "取消计时器": "stop", "停止计时器": "stop",
    "snooze the timer": "snooze_timer", "计时器稍后提醒": "snooze_timer",
    "snooze the alarm": "snooze", "闹钟稍后提醒": "snooze",
}
_SCALE = {
    "second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400,
    "秒": 1, "分钟": 60, "小时": 3600, "个小时": 3600, "天": 86400,
}
_SPOKEN = {
    "a": Fraction(1), "an": Fraction(1),
    "half a": Fraction(1, 2), "half an": Fraction(1, 2), "a half": Fraction(1, 2), "半": Fraction(1, 2),
}
_DECIMAL = r"[0-9]{1,6}\.[0-9]{1,2}"
# The fewest words before a unit: the text of a reminder may name a unit too ("in two hours to take a min to rest").
_EN = r"[0-9]{1,6}|[a-z]+(?:[ -][a-z]+){0,4}?"
_EN_UNIT = r"(second|sec|minute|min|hour|hr|day)s?"
_ZH = r"[0-9]{1,6}|[零一二两三四五六七八九十百千万]{1,10}|半(?! *天)"  # 半天 is also "a good while"
_ZH_UNIT = r"(秒|分钟|个?小时|天)"
_TIMER = (
    re.compile(rf"(?:(?:set|start) a )?timer for ({_EN}) {_EN_UNIT}", re.I | re.ASCII),
    # 一个半小时 is an hour and a half, or one timer of half an hour.
    re.compile(rf"设置(?:一个(?! *半))? *({_ZH}) *{_ZH_UNIT}的?(?:计时器|倒计时)"),
    re.compile(rf"倒计时 *({_ZH}) *{_ZH_UNIT}"),
)
_REMINDER = (
    re.compile(rf"remind +me +in +({_DECIMAL}|{_EN}) {_EN_UNIT} +to +(.+)", re.I | re.ASCII),
    re.compile(rf"({_DECIMAL}|{_ZH}) *{_ZH_UNIT}后提醒我 *(.+)"),
)
_ALARM = (re.compile(r"set an alarm for (.+)", re.I | re.ASCII), re.compile(r"设置(.+?)的?闹钟"))


class Request(BaseModel):
    model_config = ConfigDict(frozen=True)
    kind: Literal["timer", "alarm", "reminder"] | Operation
    seconds: int | None = Field(default=None, gt=0, le=MAX_DELAY)
    at: time | None = None
    text: str = Field(default="", repr=False)


def _quantity(text: str) -> int | None:
    if reads_two_ways(text) or re.search(r"[一二两三四五六七八九]{2}|零[百千万]|zero", text.lower()):
        return None
    parts = one_form(text)
    if len(parts) != 1 or not parts[0].isdecimal():
        return None
    return int(parts[0])


def _amount(text: str) -> Fraction | None:
    if spoken := _SPOKEN.get(text.lower()):
        return spoken
    if re.fullmatch(_DECIMAL, text):
        return Fraction(text)
    whole = _quantity(text)
    return None if whole is None else Fraction(whole)


def _relative(match: re.Match[str]) -> Request | None:
    amount = _amount(match[1])
    if not amount:
        return None
    exact = amount * _SCALE[match[2].lower()]
    if exact > MAX_DELAY or exact.denominator != 1:
        return None
    seconds = int(exact)
    if len(match.groups()) == 2:
        return Request(kind="timer", seconds=seconds)
    return Request(kind="reminder", seconds=seconds, text=match[3])


def _twelve(hour: int, minute: int, afternoon: bool) -> time | None:
    if 1 <= hour <= 12 and minute < 60:
        return time(hour % 12 + 12 * afternoon, minute)
    return None


def _clock(words: str) -> time | None:
    if m := re.fullmatch(r"([01]?[0-9]|2[0-3]):([0-5][0-9])", words):
        return time(int(m[1]), int(m[2]))
    if m := re.fullmatch(r"([0-9]{1,2})(?::([0-9]{2}))? *(am|pm)", words.lower()):
        return _twelve(int(m[1]), int(m[2] or 0), m[3] == "pm")
    if m := re.fullmatch(r"(上午|下午)([0-9一二两三四五六七八九十]{1,2})点(半)?", words):
        return _twelve(_quantity(m[2]) or 0, 30 if m[3] else 0, m[1] == "下午")
    return None


def parse(words: str) -> Request | None:
    said = words.strip()
    if len(said) > 160 or not said.isprintable():
        return None
    if operation := _operation(said):
        return Request(kind=operation)
    for pattern in (*_TIMER, *_REMINDER):
        if match := pattern.fullmatch(said):
            return _relative(match)
    for pattern in _ALARM:
        if match := pattern.fullmatch(said):
            at = _clock(match[1])
            return Request(kind="alarm", at=at) if at else None
    return None


def _operation(words: str) -> Operation | None:
    return _OPERATIONS.get(words.strip().lower().rstrip("?？"))


def lists_schedule(words: str) -> bool:
    return _operation(words) == "list"


def reminder(words: str) -> bool:
    """Recognize a reminder even when its duration cannot be parsed."""
    text = words.lstrip()
    if re.match(r"remind\s+me\s+in\b", text, re.I):
        return True
    return re.match(
        r"(?:请\s*)?(?:在\s*)?[\d零一二两三四五六七八九十百千万半几多点个分秒钟小时天周星期月年刻.\s+-]+后\s*提醒\s*我",
        text,
    ) is not None
