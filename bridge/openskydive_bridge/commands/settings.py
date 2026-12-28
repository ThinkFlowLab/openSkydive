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
    question: Reply | None  # what is asked before it, always


def _output(key: str, device: str, device_zh: str, title: Reply, result: Reply) -> Setting:
    the_device = rf"(?:my |the )?(?:{device})"
    return Setting(key, sentence(rf"use {the_device}", rf"(?:switch|change) (?:(?:the )?(?:sound|audio)(?: output)? )?to {the_device}",
                                 rf"(?:使用|改用|用|切换到|切到|换成)(?:我的)?(?:{device_zh})",
                                 rf"把?(?:声音|音频)(?:输出)?(?:切换到|切到|换到|改到)(?:我的)?(?:{device_zh})"), title, result, None)


_COMPUTER = r"(?:the |my |this )?(?:computer|pc|laptop|mac)"
_DND, _DND_ZH = r"(?:the )?do not disturb(?: mode)?", r"(?:勿扰|免打扰|请勿打扰)(?:模式)?"

_TO_SLEEP = Reply(Message("step.sleep"), "让电脑进入睡眠")
_SLEEP = Setting("sleep", sentence(rf"put {_COMPUTER} to sleep", rf"make {_COMPUTER} (?:go to )?sleep",
                                   r"(?:让|使)电脑(?:进入)?睡眠(?:状态|模式)?", r"把电脑(?:设为|切换到)睡眠(?:状态|模式)?"),
                 _TO_SLEEP, Reply(Message("done.sleep"), "已请求电脑进入睡眠。"), _TO_SLEEP)

SETTINGS = (
    _output("headphones", "headphones?|earphones|earbuds", "耳机", Reply(Message("step.useHeadphones"), "使用耳机播放声音"),
            Reply(Message("done.useHeadphones"), "声音输出已设为耳机。")),
    _output("speakers", "speakers", "扬声器|音箱|喇叭", Reply(Message("step.useSpeakers"), "使用扬声器播放声音"),
            Reply(Message("done.useSpeakers"), "声音输出已设为扬声器。")),
    Setting("dnd_on", sentence(rf"(?:turn on|enable) {_DND}", rf"(?:turn )?{_DND} on", rf"(?:打开|开启|启用){_DND_ZH}"),
            Reply(Message("step.dndOn"), "打开勿扰模式"), Reply(Message("done.dndOn"), "勿扰模式已打开。"), None),
    Setting("dnd_off", sentence(rf"(?:turn off|disable) {_DND}", rf"(?:turn )?{_DND} off", rf"(?:关闭|关掉|退出){_DND_ZH}"),
            Reply(Message("step.dndOff"), "关闭勿扰模式"), Reply(Message("done.dndOff"), "勿扰模式已关闭。"), None),
    _SLEEP,
)


def requested(said: str) -> Setting | None:
    return next((setting for setting in SETTINGS if setting.words.fullmatch(said)), None)
