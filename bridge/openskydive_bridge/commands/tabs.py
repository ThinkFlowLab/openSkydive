"""Browser tabs."""

from .shortcut import Shortcut, everywhere, sentence

COMMANDS = (
    Shortcut(
        "next_tab",
        sentence(r"(?:(?:go|switch) to )?(?:the )?next tab", r"(?:切换?到?|切到?)?下一个?(?:标签页?|tab)"),
        everywhere("ctrl+tab"),
        step="nextTab", step_zh="切换到下一个标签页", done="nextTab", done_zh="已切换到下一个标签页。",
        retitles=True,
    ),
    Shortcut(
        "prev_tab",
        sentence(r"(?:(?:go|switch) to )?(?:the )?(?:previous|prev) tab", r"(?:切换?到?|切到?)?上一个?(?:标签页?|tab)"),
        everywhere("ctrl+shift+tab"),
        step="previousTab", step_zh="切换到上一个标签页", done="previousTab", done_zh="已切换到上一个标签页。",
        retitles=True,
    ),
)
