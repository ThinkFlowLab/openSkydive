"""Ticking and unticking a checkbox or a switch by its name, only when it is in the other state."""

import re

from ..controls import Control, named
from .aimed import NAME, Aimed

_BOX = r"(?: (?:check ?box|box|option)| ?(?:复选框|选项))?"


def _box(tree: str, name: str, kind: str | None) -> Control | None:
    """The one checkbox with this name, if the driver says whether it is ticked."""
    found = named(tree, name, "checkbox")
    return found if found is not None and found.on is not None else None


COMMANDS = (
    Aimed(
        "tick",
        re.compile(rf"(?:(?:tick|check)(?: the)? |勾选|勾上){NAME}{_BOX}"),
        _box,
        step="tick", step_zh="勾选“{name}”", done="ticked", done_zh="“{name}”已勾选。",
        satisfied=lambda box: box.on is True, already="alreadyTicked", already_zh="“{name}”本来就已勾选，没有按下任何东西。",
    ),
    Aimed(
        "untick",
        re.compile(rf"(?:(?:untick|uncheck)(?: the)? |取消勾选|去掉勾选){NAME}{_BOX}"),
        _box,
        step="untick", step_zh="取消勾选“{name}”", done="unticked", done_zh="“{name}”已取消勾选。",
        satisfied=lambda box: box.on is False, already="alreadyUnticked", already_zh="“{name}”没有勾选，没有按下任何东西。",
    ),
)
