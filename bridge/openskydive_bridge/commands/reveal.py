"""Scrolling to one text of the page, with an action of the element that shows it."""

import re

from ..controls import on_the_page
from .aimed import ARTICLE, Aimed, Native

# Words that say a place, a purpose or a second request. In quotes they are the text itself.
_PLACES = re.compile(
    r"(?:very )?(?:top|bottom|start|beginning|end|middle|center|centre|half|halfway|left|right|up|down)(?: (?:of|side|edge|down|up)\b.*)?|\d+ ?%.*"
    r"|(?:next|previous|first|second|third|last|other) (?:one|section|page|heading|paragraph|part|chapter|link|button|image|picture|result|comment|item|entry)"
    r"|(?:page|line|slide|chapter|section) (?:number )?(?:\d[\d.]*|one|two|three|four|five|six|seven|eight|nine|ten)(?: of .*)?"
    r"|(?:see|find|show|view|read|load|get|look|check|reveal|make)\b.*"
    r"|(?:页面)?的?最?(?:顶|底|左|右|上|下|中|开头|结尾|末尾|最后|一半)(?:部|边|面|方|侧|端|间)?|[上下]一?[页节章段个].*|第.{1,3}[页节章段个].*|(?:能?看|出现|直到).*")
_MORE = re.compile(r"[,;?、。]|\. |& | &|\b(?:and|or|then|after|before|while|until|unless|if)\b|然后|接着|并且|如果|之后|以后|[再并后](?:点|按|打开|选)")


def _says_more(heard: re.Match[str]) -> bool:
    if heard["straight"] or heard["curved"] or heard["corner"]:
        return False
    return _PLACES.fullmatch(heard["name"]) is not None or _MORE.search(heard["name"]) is not None


COMMANDS = (
    Aimed(
        "reveal",
        re.compile(rf"(?:scroll (?:back )?(?:down |up )?to {ARTICLE}|(?:[向往][上下])?滚动?到 ?)"
                   r'(?:(?P<straight>")|(?P<curved>“)|(?P<corner>「))?(?P<name>[^"“”「」]*[^"“”「」 ])(?(straight)")(?(curved)”)(?(corner)」)'),
        on_the_page,
        step="scrollTo", step_zh="滚动到“{name}”", done="scrolledTo", done_zh="“{name}”已在可见区域。",
        satisfied=lambda text: not text.offscreen,
        not_seen="scrollToAsked", not_seen_zh="已请求浏览器滚动到“{name}”，但 openSkydive 未能确认它已显示。",
        changed="scrollToChanged", unsure="scrollToUnsure",
        unless=_says_more, only_browsers=True,
        # On a Mac the driver's tree does not say which texts are out of view.
        native={"darwin": Native("AXScrollToVisible", False), "win32": Native("ScrollItem.ScrollIntoView", True)},
    ),
)
