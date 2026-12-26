"""The commands that instant_browser.py tries in a real browser, and how it judges each from what the browser shows.

A new instant command gets a line in ``STEPS``: what is said, and what must have changed. Nothing else may change."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

SLACK = 3  # px a page's width may differ at the same zoom


@dataclass(frozen=True)
class Tab:
    """One tab as the browser reports it. ``loaded`` differs after each load; ``text`` is what is in the page's text field."""

    name: str
    width: int = 0  # of the page in its own pixels: smaller when zoomed in
    scroll: int = 0
    bottom: int = 0  # the furthest it scrolls
    loaded: float = 0.0
    text: str = ""
    focused: bool = True  # whether keys reach the page, and not the browser's own fields
    pressed: tuple[str, ...] = ()  # the names of the buttons and links pressed since the page loaded
    ticked: tuple[str, ...] = ()  # the names of the checkboxes that are ticked


@dataclass(frozen=True)
class Window:
    tabs: tuple[str, ...]  # in the order in which they were opened
    front: Tab
    bookmarks: int = 0


@dataclass(frozen=True)
class Seen:
    window: Window
    ending: str
    said: str
    model_calls: int
    others_changed: bool  # another window of the browser shows something else than before


# (at the start of the run, before the command, after it) -> what is wrong, or ""
Change = Callable[[Window, Window, Window], str]


def _said(right: bool, wrong: str) -> str:
    return "" if right else wrong


def _same(tab: Tab, before: Tab, *, but: tuple[str, ...]) -> str:
    """Which of the page's properties changed that the command is not for."""
    kept = replace(tab, **{name: getattr(before, name) for name in but})
    if abs(kept.width - before.width) <= SLACK:
        kept = replace(kept, width=before.width)
    changed = [name for name in vars(before) if getattr(kept, name) != getattr(before, name)]
    return f"the page's {', '.join(changed)} changed" if changed else ""


def nothing(first: Window, before: Window, now: Window) -> str:
    return _said(now.tabs == before.tabs, "the tabs changed") or _same(now.front, before.front, but=())


def shows(name: str) -> Change:
    """This page is in front, and there are as many tabs as before."""
    def change(first: Window, before: Window, now: Window) -> str:
        return (_said(now.front.name.casefold() == name.casefold(), f"{now.front.name} is showing, not {name}")
                or _said(len(now.tabs) == len(before.tabs), "the number of tabs changed"))
    return change


def tabs(more: int, name: str) -> Change:
    """There are so many more tabs, and this page is in front."""
    def change(first: Window, before: Window, now: Window) -> str:
        return (_said(len(now.tabs) - len(before.tabs) == more, f"{len(now.tabs) - len(before.tabs):+} tabs, not {more:+}")
                or _said(now.front.name.casefold() == name.casefold(), f"{now.front.name} is showing, not {name}"))
    return change


def zooms(way: Literal["in", "out", "base"]) -> Change:
    def change(first: Window, before: Window, now: Window) -> str:
        width, was = now.front.width, before.front.width
        right = {"in": width < was - SLACK, "out": width > was + SLACK, "base": abs(width - first.front.width) <= SLACK}[way]
        return _said(right, f"the zoom is wrong: {was} px wide before, {width} now") or _same(
            now.front, before.front, but=("width", "scroll", "bottom"))
    return change


def scrolls(way: Literal["down", "up", "top", "bottom"]) -> Change:
    def change(first: Window, before: Window, now: Window) -> str:
        place, was = now.front.scroll, before.front.scroll
        right = {"down": place > was, "up": place < was, "top": place == 0 < was,
                 "bottom": was < place and place >= now.front.bottom - SLACK}[way]
        return _said(right, f"scrolled from {was} to {place}") or _same(now.front, before.front, but=("scroll",))
    return change


def loads_again(first: Window, before: Window, now: Window) -> str:
    return _said(now.front.loaded != before.front.loaded, "the page was not loaded again") or _same(
        now.front, before.front, but=("loaded", "scroll", "text"))


def leaves_the_page(first: Window, before: Window, now: Window) -> str:
    """The keys now go to a field of the browser: its address bar, or its search on the page."""
    return _said(not now.front.focused, "the page still has the keys") or _same(now.front, before.front, but=("focused",))


def text(value: str) -> Change:
    def change(first: Window, before: Window, now: Window) -> str:
        return _said(now.front.text == value, f"the field says {now.front.text!r}, not {value!r}") or _same(
            now.front, before.front, but=("text",))
    return change


def bookmarks(first: Window, before: Window, now: Window) -> str:
    return _said(now.bookmarks == before.bookmarks + 1, "there is no new bookmark")


def presses(name: str) -> Change:
    """This button or link of the page was pressed, once, and nothing else."""
    def change(first: Window, before: Window, now: Window) -> str:
        new = now.front.pressed[len(before.front.pressed):]
        return _said(new == (name,), f"pressed: {', '.join(new) or 'nothing'}, not {name}") or _same(
            now.front, before.front, but=("pressed", "focused"))
    return change


def ticks(*names: str) -> Change:
    """These checkboxes are ticked now and no other, and nothing else changed."""
    def change(first: Window, before: Window, now: Window) -> str:
        return _said(now.front.ticked == names, f"ticked: {', '.join(now.front.ticked) or 'nothing'}") or _same(
            now.front, before.front, but=("ticked", "focused"))
    return change


@dataclass(frozen=True)
class Step:
    words: str
    change: Change
    asks: bool = False  # openSkydive asks first; the run says yes
    asks_model: bool = False
    mode: Literal["act", "dry"] = "act"
    says: str = ""  # what must be in the words at the end, where the page cannot tell
    on: str = ""  # the page that is brought to the front before it; "": the one that is there


# On page Two (instant_pages.CONTROLS). They come first because no key has to work for them.
BY_NAME = (
    Step("click count up", presses("Count up"), on="Two"),
    Step("点击“Count up”按钮", presses("Count up")),
    Step("press the more news link", presses("More news")),
    Step("click delete draft", presses("Delete draft"), asks=True),
    Step("click twin", nothing, asks_model=True),
    Step("click locked", nothing, asks_model=True),
    Step("click secret code", nothing, asks_model=True),
    Step("click home", nothing, asks_model=True),  # a hidden button of the browser, not on the page
    Step("click count up", nothing, mode="dry", says="Count up"),
    Step("tick rush order", ticks("Rush order", "Gift wrap"), says="is ticked"),
    Step("勾选“Rush order”", nothing, says="本来就已勾选"),
    Step("untick the gift wrap checkbox", ticks("Rush order"), says="not ticked any more"),
    Step("取消勾选 Gift wrap", nothing, says="没有勾选"),
    Step("tick count up", nothing, asks_model=True),  # it is no checkbox
    Step("go to the three tab", shows("Three")),
    Step("切换到 Two 标签页", shows("Two")),
    Step("go to the two tab", nothing, says="already showing"),
    Step("go to the four tab", nothing, asks_model=True),
)

# The window under test opens with the pages One (reached from Before), Two and Three; Three has a text field with "abc".
STEPS = (
    *BY_NAME,
    Step("next tab", shows("Two"), on="One"),
    Step("next tab", shows("Three")),
    Step("previous tab", shows("Two")),
    Step("下一个标签页", shows("Three")),
    Step("go to the next tab", shows("One")),
    Step("上一个标签页", shows("Three")),
    Step("tab 2", shows("Two")),
    Step("切换到第一个标签页", shows("One")),
    Step("go to the last tab", shows("Three")),
    Step("the first tab", shows("One")),
    Step("zoom in", zooms("in")),
    Step("放大", zooms("in")),
    Step("zoom out", zooms("out")),
    Step("reset zoom", zooms("base")),
    Step("缩小", zooms("out")),
    Step("恢复默认大小", zooms("base")),
    Step("scroll down", scrolls("down")),
    Step("scroll down a little", scrolls("down")),
    Step("往上一点", scrolls("up")),
    Step("scroll up", scrolls("up")),
    Step("滚动到底部", scrolls("bottom")),
    Step("scroll to the top", scrolls("top")),
    Step("next tab", nothing, mode="dry"),
    Step("next tab and reload", nothing, asks_model=True),
    Step("refresh the page", loads_again),
    Step("刷新页面", loads_again),
    Step("go back", shows("Before")),
    Step("前进", shows("One")),
    Step("bookmark this page", bookmarks),
    Step("tab 3", shows("Three")),
    Step("select all", nothing),
    Step("copy that", nothing),
    Step("粘贴", text("abc")),
    Step("paste", text("abcabc")),
    Step("undo", text("abc")),
    Step("重做", text("abcabc")),
    Step("全选", nothing),
    Step("cut that", text("")),
    Step("撤销", text("abcabc")),
    Step("open a new tab", tabs(+1, "New Tab")),
    Step("close this tab", tabs(-1, "Three"), asks=True),
    Step("关闭标签页", tabs(-1, "Two"), asks=True),
    Step("reopen the closed tab", tabs(+1, "Three")),
    Step("show my downloads", tabs(+1, "Download history")),
    Step("open the history", tabs(+1, "History")),
    Step("tab one", shows("One")),
    Step("地址栏", leaves_the_page),
    Step("tab two", shows("Two")),
    Step("find on this page", leaves_the_page),
)


def faults(step: Step, first: Window, before: Window, now: Seen) -> list[str]:
    """What is wrong after ``step``; ``first``: the window as the run began."""
    found = [
        _said(now.ending == "done", f"it ended with {now.ending}"),
        _said(step.says in now.said, f"it said {now.said!r}"),
        step.change(first, before, now.window),
        _said(not now.others_changed, "another window changed"),
    ]
    if step.asks_model:
        found.append(_said(now.model_calls > 0, "the model was not asked"))
    else:
        found.append(_said(now.model_calls == 0, f"the model was asked {now.model_calls} time(s)"))
    return [fault for fault in found if fault]
