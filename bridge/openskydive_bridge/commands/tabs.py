"""Browser tabs."""

from .shortcut import OPERA, Shortcut, by_system, ctrl_or_cmd, everywhere, sentence

_BY_LAST_USE = (*OPERA, "vivaldi")  # their Ctrl+Tab goes to the tab used before
_NUMBERS = (
    ("first", "one", "一"),
    ("second", "two", "二"),
    ("third", "three", "三"),
    ("fourth", "four", "四"),
    ("fifth", "five", "五"),
    ("sixth", "six", "六"),
    ("seventh", "seven", "七"),
    ("eighth", "eight", "八"),
)


def _to_tab(number: int) -> dict[str, str]:
    """Firefox and Chromium both accept Alt plus a tab number on Linux."""
    return ctrl_or_cmd(str(number)) | {"linux": f"alt+{number}"}


def _numbered(number: int, ordinal: str, cardinal: str, chinese: str) -> Shortcut:
    """Tab 1 to 8 by its place; Ctrl+9 is the last tab, whatever its number."""
    return Shortcut(
        f"tab_{number}",
        sentence(
            rf"(?:(?:go|switch) to )?(?:tab (?:number )?(?:{number}|{cardinal})|the {ordinal} tab)",
            rf"(?:切换?到?|切到?)?第(?:{number}|{chinese})个?(?:标签页?|tab)",
        ),
        _to_tab(number),
        step=f"tab{number}", step_zh=f"切换到第 {number} 个标签页", done=f"tab{number}", done_zh=f"已切换到第 {number} 个标签页。",
        retitles=True,
    )


COMMANDS = (
    Shortcut(
        "next_tab",
        sentence(r"(?:(?:go|switch) to )?(?:the )?next tab", r"(?:切换?到?|切到?)?下一个?(?:标签页?|tab)"),
        everywhere("ctrl+tab"),
        keys_in=dict.fromkeys(_BY_LAST_USE, by_system("cmd+alt+right", "ctrl+page_down")),
        step="nextTab", step_zh="切换到下一个标签页", done="nextTab", done_zh="已切换到下一个标签页。",
        retitles=True,
    ),
    Shortcut(
        "prev_tab",
        sentence(r"(?:(?:go|switch) to )?(?:the )?(?:previous|prev) tab", r"(?:切换?到?|切到?)?上一个?(?:标签页?|tab)"),
        everywhere("ctrl+shift+tab"),
        keys_in=dict.fromkeys(_BY_LAST_USE, by_system("cmd+alt+left", "ctrl+page_up")),
        step="previousTab", step_zh="切换到上一个标签页", done="previousTab", done_zh="已切换到上一个标签页。",
        retitles=True,
    ),
    Shortcut(
        "new_tab",
        sentence(r"(?:open )?(?:a )?new tab", r"(?:新建|打开|新开|开)(?:一个)?(?:新的?)?(?:标签页?|tab)"),
        ctrl_or_cmd("t"),
        step="newTab", step_zh="新建标签页", done="newTab", done_zh="已新建标签页。",
        retitles=True,
    ),
    Shortcut(
        "close_tab",
        sentence(r"close (?:the|this|the current|this current) tab|close tab", r"关闭?(?:掉)?(?:这个|当前)?(?:标签页?|tab)"),
        ctrl_or_cmd("w"),
        step="closeTab", step_zh="关闭当前标签页", done="closeTab", done_zh="已关闭标签页。",
        retitles=True,
    ),
    Shortcut(
        "reopen_tab",
        sentence(r"(?:reopen|restore|bring back) (?:the |that |my )?(?:last |closed |last closed )?tab", r"(?:重新打开|恢复)(?:刚才|刚刚)?(?:关闭的?)?(?:标签页?|tab)"),
        ctrl_or_cmd("shift+t"),
        step="reopenTab", step_zh="重新打开关闭的标签页", done="reopenTab", done_zh="已重新打开关闭的标签页。",
        retitles=True,
    ),
    Shortcut(
        "last_tab",
        sentence(r"(?:(?:go|switch) to )?the last tab", r"(?:切换?到?|切到?)?最后一?个?(?:标签页?|tab)"),
        _to_tab(9),
        keys_in=dict.fromkeys(OPERA, {}),
        step="lastTab", step_zh="切换到最后一个标签页", done="lastTab", done_zh="已切换到最后一个标签页。",
        retitles=True,
    ),
    *(_numbered(number, *names) for number, names in enumerate(_NUMBERS, 1)),
)
