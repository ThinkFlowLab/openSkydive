"""Scrolling, with the keys for it: they reach the page without a picture of the screen."""

from .shortcut import Shortcut, everywhere, sentence

COMMANDS = (
    Shortcut(
        "scroll_down",
        sentence(r"(?:scroll|page|go) down(?: (?:a|one) page)?|scroll", r"(?:向|往)?下(?:滚动?|翻)(?:一?页)?|(?:页面)?(?:向|往)下"),
        everywhere("pagedown"),
        step="scrollDown", step_zh="向下滚动", done="scrollDown", done_zh="已向下滚动。",
    ),
    Shortcut(
        "scroll_up",
        sentence(r"(?:scroll|page|go) (?:back )?up(?: (?:a|one) page)?", r"(?:向|往)?上(?:滚动?|翻)(?:一?页)?|(?:页面)?(?:向|往)上"),
        everywhere("pageup"),
        step="scrollUp", step_zh="向上滚动", done="scrollUp", done_zh="已向上滚动。",
    ),
    Shortcut(
        "scroll_down_little",
        sentence(r"(?:scroll )?down (?:a (?:little|bit|little bit|touch)|slightly)|scroll a (?:little|bit)(?: down)?", r"(?:向|往)?下(?:滚动?|翻)?一?点儿?"),
        everywhere("down"),
        step="scrollDownLittle", step_zh="向下滚动一点", done="scrollDownLittle", done_zh="已向下滚动一点。",
        times=4,
    ),
    Shortcut(
        "scroll_up_little",
        sentence(r"(?:scroll )?up (?:a (?:little|bit|little bit|touch)|slightly)|scroll a (?:little|bit) up", r"(?:向|往)?上(?:滚动?|翻)?一?点儿?"),
        everywhere("up"),
        step="scrollUpLittle", step_zh="向上滚动一点", done="scrollUpLittle", done_zh="已向上滚动一点。",
        times=4,
    ),
    Shortcut(
        "scroll_top",
        sentence(r"(?:scroll|go|jump)(?: back)?(?: up)?(?: all the way)? to the (?:very )?top(?: of the page)?|scroll all the way up|back to top", r"(?:滚动?|回|翻)?到(?:页面)?(?:最顶部|顶部|最上面|最上方|开头)|回到?顶部"),
        {"darwin": "cmd+up", "win32": "home"},
        step="scrollTop", step_zh="滚动到顶部", done="scrollTop", done_zh="已滚动到顶部。",
    ),
    Shortcut(
        "scroll_bottom",
        sentence(r"(?:scroll|go|jump)(?: down)?(?: all the way)? to the (?:very )?(?:bottom|end)(?: of the page)?|scroll all the way down", r"(?:滚动?|翻)?到(?:页面)?(?:最底部|底部|最下面|最下方|末尾)"),
        {"darwin": "cmd+down", "win32": "end"},
        step="scrollBottom", step_zh="滚动到底部", done="scrollBottom", done_zh="已滚动到底部。",
    ),
)
