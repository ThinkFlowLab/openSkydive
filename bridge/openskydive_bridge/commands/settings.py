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

_ON, _OFF = r"(?:打开|开启|启用)", r"(?:关闭|关掉|禁用)"


def _radio(name: str, words: str, words_zh: str, on: tuple[Reply, Reply], off: tuple[Reply, Reply], off_question: Reply) -> tuple[Setting, Setting]:
    return (Setting(f"{name}_on", sentence(rf"(?:turn|switch) (?:the |my )?(?:{words}) (?:back )?on", rf"(?:turn on|switch on|enable) (?:the |my )?(?:{words})",
                                           rf"(?:{words}) on", rf"{_ON}(?:{words_zh})", rf"把(?:{words_zh})打开"), *on, None),
            Setting(f"{name}_off", sentence(rf"(?:turn|switch) (?:the |my )?(?:{words}) off", rf"(?:turn off|switch off|disable) (?:the |my )?(?:{words})",
                                            rf"(?:{words}) off", rf"{_OFF}(?:{words_zh})", rf"把(?:{words_zh})(?:关闭|关掉)"), *off, off_question))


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
    *_radio("wifi", "wi-?fi", "wi-?fi|无线网络|无线网", (Reply(Message("step.wifiOn"), "打开 Wi-Fi"), Reply(Message("done.wifiOn"), "Wi-Fi 已打开。")),
            (Reply(Message("step.wifiOff"), "关闭 Wi-Fi"), Reply(Message("done.wifiOff"), "Wi-Fi 已关闭。")),
            Reply(Message("step.wifiOffAsked"), "关闭 Wi-Fi，没有其他网络连接时云端语音和模型会停止工作，要继续吗")),
    *_radio("bluetooth", "bluetooth", "蓝牙", (Reply(Message("step.bluetoothOn"), "打开蓝牙"), Reply(Message("done.bluetoothOn"), "蓝牙已打开。")),
            (Reply(Message("step.bluetoothOff"), "关闭蓝牙"), Reply(Message("done.bluetoothOff"), "蓝牙已关闭。")),
            Reply(Message("step.bluetoothOffAsked"), "关闭蓝牙，蓝牙键盘、鼠标和耳机会断开连接，要继续吗")),
)


def requested(said: str) -> Setting | None:
    return next((setting for setting in SETTINGS if setting.words.fullmatch(said)), None)
