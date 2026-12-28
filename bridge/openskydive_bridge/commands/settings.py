"""Settings of the computer that a whole request can change: its words, and what the person reads."""

import re
from dataclasses import dataclass

from ..messages import Message
from .answers import Reply
from .shortcut import sentence


@dataclass(frozen=True)
class Setting:
    key: str
    words: re.Pattern[str]
    title: Reply
    result: Reply


def _output(key: str, device: str, device_zh: str, title: Reply, result: Reply) -> Setting:
    the_device = rf"(?:my |the )?(?:{device})"
    return Setting(key, sentence(rf"use {the_device}", rf"(?:switch|change) (?:(?:the )?(?:sound|audio)(?: output)? )?to {the_device}",
                                 rf"play (?:the )?(?:sound|audio) (?:through|on|over) {the_device}",
                                 rf"(?:使用|改用|用|切换到|切到|换成)(?:我的)?(?:{device_zh})",
                                 rf"把?(?:声音|音频)(?:输出)?(?:切换到|切到|换到|改到)(?:我的)?(?:{device_zh})"), title, result)


SETTINGS = (
    _output("headphones", "headphones?|headset|earphones|earbuds", "耳机|耳麦", Reply(Message("step.useHeadphones"), "使用耳机播放声音"),
            Reply(Message("done.useHeadphones"), "声音输出已设为耳机。")),
    _output("speakers", "speakers", "扬声器|音箱|喇叭", Reply(Message("step.useSpeakers"), "使用扬声器播放声音"),
            Reply(Message("done.useSpeakers"), "声音输出已设为扬声器。")),
)


def requested(said: str) -> Setting | None:
    return next((setting for setting in SETTINGS if setting.words.fullmatch(said)), None)
