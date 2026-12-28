"""Words that show the numbers on controls, take them away, and press a control by its number."""

import re
from dataclasses import dataclass

from .shortcut import sentence

SHOW = sentence(r"show (?:me )?(?:the )?numbers", r"显示(?:数字|编号)")
HIDE = sentence(r"hide (?:the )?numbers", r"隐藏(?:数字|编号)")
_NUMBER = r"(?: on)?(?: number)? (?P<name>[1-9][0-9]?)"
_NUMBER_ZH = r" ?(?P<name_zh>[1-9][0-9]?)(?: ?号)?"


@dataclass(frozen=True)
class Way:
    """How a control is pressed: the words, the driver's option for it, and what the person reads."""

    words: re.Pattern[str]
    option: str
    step: str
    step_zh: str
    done: str
    done_zh: str


WAYS = (
    Way(sentence(f"click{_NUMBER}", f"(?:点击|单击|点一下){_NUMBER_ZH}"), "", "press", "按下“{name}”", "pressed", "已按下“{name}”。"),
    Way(sentence(f"double[- ]click{_NUMBER}", f"双击{_NUMBER_ZH}"), "ClickOption(count=2)",
        "doubleClick", "双击“{name}”", "doubleClicked", "已双击“{name}”。"),
    Way(sentence(f"right[- ]click{_NUMBER}", f"(?:右击|右键(?:点击|单击)){_NUMBER_ZH}"), 'ClickOption(button="right")',
        "rightClick", "右键点击“{name}”", "rightClicked", "已右键点击“{name}”。"),
)


def clicked(text: str) -> tuple[Way, int] | None:
    """The number that is asked to be clicked and how, when that is the whole request."""
    for way in WAYS:
        if (heard := way.words.fullmatch(text)) is not None:
            return way, int(heard["name"] or heard["name_zh"])
    return None
