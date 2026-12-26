"""The screen lock, dark mode, a screenshot and the battery."""

import re
from collections.abc import Callable

from ..messages import Message
from .local import Computer, Local, Reply
from .shortcut import sentence

_DARK = r"(?:深色|暗黑|暗色|黑暗)模式"
_ON = r"(?:打开|开启|切换到|切到|换成|使用)"


def _lock(heard: re.Match[str], computer: Computer) -> Reply | None:
    if computer.system.lock is None:
        return None
    computer.system.lock()
    return Reply(Message("done.lock"), "正在锁定屏幕。")


def _set_dark(dark: bool) -> Callable[[re.Match[str], Computer], Reply | None]:
    def do(heard: re.Match[str], computer: Computer) -> Reply | None:
        if computer.system.set_dark is None:
            return None
        computer.system.set_dark(dark)
        return Reply(Message("done.darkOn"), "深色模式已打开。") if dark else Reply(Message("done.darkOff"), "深色模式已关闭。")
    return do


def _screenshot(heard: re.Match[str], computer: Computer) -> Reply | None:
    if computer.system.screenshot is None:
        return None
    saved = computer.system.screenshot(f"Screenshot {computer.now():%Y-%m-%d %H%M%S}.png")
    return Reply(Message("done.screenshot", file=saved.name, folder=saved.parent.name), f"已将 {saved.name} 保存到 {saved.parent.name}。")


def _battery(heard: re.Match[str], computer: Computer) -> Reply | None:
    if computer.system.battery is None:
        return None
    level = computer.system.battery()
    if level is None:
        return Reply(Message("done.noBattery"), "这台电脑没有电池。")
    return Reply(Message("done.battery", percent=level), f"电池电量为 {level}%。")


COMMANDS = (
    Local("lock", sentence(r"lock (?:the |my )?(?:screen|computer|pc|laptop)", r"锁屏|锁定(?:屏幕|电脑)|(?:把)?(?:屏幕|电脑)锁(?:上|定|起来)"),
          Reply(Message("step.lock"), "锁定屏幕"), _lock, acts=True, offered=lambda computer: computer.system.lock is not None),
    Local("dark", sentence(r"(?:turn on|enable|switch to|use) (?:the )?dark mode|(?:turn |switch )?(?:the )?dark mode(?: on)?", rf"{_ON}?{_DARK}"),
          Reply(Message("step.darkOn"), "打开深色模式"), _set_dark(True), acts=True, offered=lambda computer: computer.system.set_dark is not None),
    Local("light", sentence(r"(?:turn off|disable) (?:the )?dark mode|(?:turn |switch )?(?:the )?dark mode off|(?:turn on|enable|switch to|use) (?:the )?light mode|light mode(?: on)?",
                            rf"(?:关闭|关掉|退出){_DARK}|{_ON}?(?:浅色|亮色|明亮)模式"),
          Reply(Message("step.darkOff"), "关闭深色模式"), _set_dark(False), acts=True, offered=lambda computer: computer.system.set_dark is not None),
    Local("screenshot", sentence(r"(?:(?:take|make|grab) a )?screen ?shot(?: of (?:the|my) (?:whole |entire )?screen)?", r"截(?:个|一?张)?(?:屏|图)|截取屏幕|屏幕截图"),
          Reply(Message("step.screenshot"), "截取屏幕"), _screenshot, acts=True, offered=lambda computer: computer.system.screenshot is not None),
    Local("battery", sentence(r"how much (?:battery|charge)(?: (?:is left|is there|do i have(?: left)?))?\??|(?:what(?:'s| is) (?:the|my) )?battery(?: level| percentage| charge)?\??",
                              r"(?:现在)?(?:还有|还剩|剩)多少电\??|(?:电池)?电量(?:还)?(?:(?:有|剩)?多少)?\??"),
          Reply(Message("step.battery"), "查看电池电量"), _battery, acts=False, offered=lambda computer: computer.system.battery is not None),
)
