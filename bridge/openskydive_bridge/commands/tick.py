"""Ticking and unticking a checkbox or a switch by its name, only when it is in the other state."""

import re

from ..controls import checkbox
from .aimed import ARTICLE, NAME, Aimed

_BOX = r"(?P<suffix> (?:check ?box|box|option)| ?(?:复选框|选项))?"


COMMANDS = (
    Aimed(
        "tick",
        re.compile(rf"(?:(?:tick|check) {ARTICLE}|勾选|勾上){NAME}{_BOX}"),
        checkbox,
        step="tick", step_zh="勾选“{name}”", done="ticked", done_zh="“{name}”已勾选。",
        satisfied=lambda box: box.on is True, already="alreadyTicked", already_zh="“{name}”本来就已勾选，没有按下任何东西。",
    ),
    Aimed(
        "untick",
        re.compile(rf"(?:(?:untick|uncheck) {ARTICLE}|取消勾选|去掉勾选){NAME}{_BOX}"),
        checkbox,
        step="untick", step_zh="取消勾选“{name}”", done="unticked", done_zh="“{name}”已取消勾选。",
        satisfied=lambda box: box.on is False, already="alreadyUnticked", already_zh="“{name}”没有勾选，没有按下任何东西。",
    ),
)
