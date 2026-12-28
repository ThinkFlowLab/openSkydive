"""The commands that instant_browser.py tries in a real browser, and how it judges each from what the browser shows.

A new instant command gets a line in ``STEPS``: what is said, and what must have changed. Nothing else may change."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

SLACK = 3  # px a page's width may differ at the same zoom
ONE_ZOOM = 1.2  # Chrome's steps near 100 % change the width by less than this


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
    values: str = ""  # of the page's controls: its lists, number, slider and buttons
    view: int = 0  # the height that is seen of the page
    pressed: tuple[str, ...] = ()
    ticked: tuple[str, ...] = ()
    side: int = 0
    active: str = ""  # what has the keyboard on the page Two with named controls
    texts: tuple[str, ...] = ()  # those of the texts far down the page Two that are wholly in view

    @property
    def position(self) -> tuple[int, int]:
        return self.side, self.scroll


@dataclass(frozen=True)
class Window:
    tabs: tuple[str, ...]  # in the order in which they were opened
    front: Tab


@dataclass(frozen=True)
class Seen:
    window: Window
    ending: str
    model_calls: int
    said: str  # what the bar says at the end
    others_changed: bool  # another window of the browser shows something else than before
    moments: tuple[datetime, ...] = ()
    seconds: float = 0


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
        right = {"in": width < was - SLACK and was < width * ONE_ZOOM, "out": width > was + SLACK and width < was * ONE_ZOOM, "base": abs(width - first.front.width) <= SLACK}[way]
        return _said(right, f"the zoom is wrong: {was} px wide before, {width} now") or _same(
            now.front, before.front, but=("width", "scroll", "bottom", "view"))
    return change


def scrolls(way: Literal["down", "up", "top", "bottom"]) -> Change:
    def change(first: Window, before: Window, now: Window) -> str:
        place, was = now.front.scroll, before.front.scroll
        right = {"down": place > was, "up": place < was, "top": place == 0 < was,
                 "bottom": was < place and place >= now.front.bottom - SLACK}[way]
        return _said(right, f"scrolled from {was} to {place}") or _same(now.front, before.front, but=("scroll",))
    return change


def scroll_after_bookmark(first: Window, before: Window, now: Window) -> str:
    # Dismissing Chrome's bookmark popup returns focus to the page on Windows.
    page = replace(before, front=replace(before.front, focused=True))
    return scrolls("down")(first, page, now)


def scrolls_a_page(way: Literal["down", "up"]) -> Change:
    """By most of what is seen, and by less than all of it: no line is passed over."""
    def change(first: Window, before: Window, now: Window) -> str:
        far, view = abs(now.front.scroll - before.front.scroll), now.front.view
        return scrolls(way)(first, before, now) or _said(view / 2 < far < view, f"moved {far} of the {view} px that are seen")
    return change


def loads_again(first: Window, before: Window, now: Window) -> str:
    return _said(now.front.loaded != before.front.loaded, "the page was not loaded again") or _same(
        now.front, before.front, but=("loaded", "scroll", "text", "bottom", "view"))  # a bar of Opera's own moves by 2 px


def leaves_the_page(first: Window, before: Window, now: Window) -> str:
    """The keys now go to a field of the browser: its address bar, or its search on the page."""
    return _said(not now.front.focused, "the page still has the keys") or _same(now.front, before.front, but=("focused", "bottom", "view"))


def text(value: str) -> Change:
    def change(first: Window, before: Window, now: Window) -> str:
        return _said(now.front.text == value, f"the field says {now.front.text!r}, not {value!r}") or _same(
            now.front, before.front, but=("text",))
    return change


@dataclass(frozen=True)
class Step:
    words: str
    change: Change
    asks: bool = False  # openSkydive asks first; the run says yes
    asks_model: bool = False
    mode: Literal["act", "dry"] = "act"
    contains: str = ""
    keyboard_in: str = ""  # the control of the page Two that gets the keyboard first (instant_pages.CONTROLS)
    alone: bool = False
    says: str = ""  # A trailing space marks the prefix of a time or date.
    calendar: Callable[[datetime], str] | None = None
    opens_a_bubble: bool = False  # Chrome shows a small window of its own over the page
    bookmarks: bool = False  # judged once Chrome has quit: until then it writes its bookmarks to their file when it likes
    continuous: Literal["up", "down"] | None = None


def december(now: datetime) -> tuple[str, int]:
    today = now.date()
    day = today.replace(month=12, day=24)
    if day < today:
        day = day.replace(year=today.year + 1)
    return day.isoformat(), (day - today).days


def days_left(now: datetime) -> str:
    day, count = december(now)
    return f"{count} {'day' if count == 1 else 'days'} until {day}."


def days_left_zh(now: datetime) -> str:
    day, count = december(now)
    return f"距离 {day} 还有 {count} 天。"


# The window under test opens with the pages One (reached from Before), Two and Three; Three has a text field with "abc".
WARM_UP = Step("reset zoom", nothing, opens_a_bubble=True)  # not judged: it starts the driver (instant_live.warm_up)
STEPS = (
    Step("next tab", shows("Two")),
    Step("next tab", shows("Three")),
    Step("previous tab", shows("Two")),
    Step("下一个标签页", shows("Three")),
    Step("go to the next tab", shows("One")),
    Step("上一个标签页", shows("Three")),
    Step("tab 2", shows("Two")),
    Step("切换到第一个标签页", shows("One")),
    Step("go to the last tab", shows("Three")),
    Step("the first tab", shows("One")),
    Step("zoom in", zooms("in"), opens_a_bubble=True),
    Step("放大", zooms("in"), opens_a_bubble=True),
    Step("zoom out", zooms("out"), opens_a_bubble=True),
    Step("reset zoom", zooms("base"), opens_a_bubble=True),
    Step("缩小", zooms("out"), opens_a_bubble=True),
    Step("恢复默认大小", zooms("base"), opens_a_bubble=True),
    Step("scroll down", scrolls("down")),
    Step("scroll down a little", scrolls("down")),
    Step("往上一点", scrolls("up")),
    Step("scroll up", scrolls("up")),
    Step("滚动到底部", scrolls("bottom")),
    Step("scroll to the top", scrolls("top")),
    Step("keep scrolling", scrolls("bottom"), continuous="down"),
    Step("继续向上滚动", scrolls("top"), continuous="up"),
    Step("What is 12 times 7?", nothing, says="84."),
    Step("80的百分之15是多少", nothing, says="12。"),
    Step("5 miles in km", nothing, says="8.04672 km."),
    Step("what time is it?", nothing, says="It is "),
    Step("what's the date?", nothing, says="Today is "),
    Step("几点了", nothing, says="现在是 "),
    Step("今天星期几", nothing, says="今天是 "),
    Step("what time is it in Tokyo?", nothing, calendar=lambda now: f"Tokyo, {now.astimezone(ZoneInfo('Asia/Tokyo')):%Y-%m-%d %H:%M}."),
    Step("伦敦现在几点", nothing, calendar=lambda now: f"伦敦，{now.astimezone(ZoneInfo('Europe/London')):%Y-%m-%d %H:%M}。"),
    Step("how many days until 24 December?", nothing, calendar=days_left),
    Step("到12月24日还有几天", nothing, calendar=days_left_zh),
    Step("weather in London", nothing, mode="dry", says="Preview a weather request for London from MET Norway."),
    Step("伦敦天气如何", nothing, mode="dry", says="预览：向挪威气象局查询伦敦的天气。"),
    Step("next tab", nothing, mode="dry"),
    Step("next tab and reload", nothing, asks_model=True),
    Step("refresh the page", loads_again),
    Step("刷新页面", loads_again),
    Step("go back", shows("Before")),
    Step("前进", shows("One")),
    Step("bookmark this page", shows("One"), opens_a_bubble=True, bookmarks=True),
    Step("scroll down", scroll_after_bookmark),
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
    Step("scroll down", scrolls("down")),
    Step("关闭标签页", tabs(-1, "Two"), asks=True),
    Step("reopen the closed tab", tabs(+1, "Three")),
    Step("show the downloads page", tabs(+1, "Download history")),
    Step("open the history", tabs(+1, "History")),
    Step("tab one", shows("One")),
    Step("地址栏", leaves_the_page),
    Step("tab two", shows("Two")),
    Step("find on this page", leaves_the_page),
)


TAKES_HOME_AND_END = ("list", "closed list", "number", "slider", "text")  # there they change the control or do nothing
LETS_THEM_SCROLL = ("page", "button", "check box", "link", "radio")


def sideways(right: bool) -> Change:
    def change(first: Window, before: Window, now: Window) -> str:
        distance = now.front.side - before.front.side
        return (_said(distance > 0 if right else distance < 0, f"horizontal movement was {distance}")
                or _same(now.front, before.front, but=("side",)))
    return change


SIDEWAYS = (
    Step("scroll left", sideways(False), keyboard_in="wide slider"),
    Step("向右滚动", sideways(True), keyboard_in="wide number"),
    Step("向左滚动", sideways(False), keyboard_in="wide number"),
    Step("scroll right", sideways(True), keyboard_in="wide slider"),
)


def scrolling(platform: str) -> tuple[Step, ...]:
    """Each way to scroll with each control that could take the keys instead. No control may change."""
    steps = [Step("tab 2", shows("Two")), *SIDEWAYS]
    for control in (*TAKES_HOME_AND_END, *LETS_THEM_SCROLL):
        to_the_model = platform == "win32" and control in TAKES_HOME_AND_END
        for words, way in (("scroll to the top", "top"), ("滚动到底部", "bottom")):
            steps.append(Step(words, nothing if to_the_model else scrolls(way), asks_model=to_the_model, keyboard_in=control))
    for control in (*TAKES_HOME_AND_END, "radio"):
        steps.append(Step("scroll down", scrolls_a_page("down"), keyboard_in=control))
        steps.append(Step("往上一点", scrolls("up"), keyboard_in=control))
    steps.append(Step("keep scrolling up", scrolls("top"), continuous="up", keyboard_in="slider"))
    steps.append(Step("继续向下滚动", scrolls("bottom"), continuous="down", keyboard_in="number"))
    steps.append(Step("scroll down", scrolls_a_page("down"), keyboard_in="number at right"))
    to_write_in = platform == "win32"
    steps.append(Step("scroll to the top", nothing if to_write_in else scrolls("top"), asks_model=to_write_in, keyboard_in="a page to write in"))
    steps.append(Step("scroll to the bottom", scrolls("bottom"), keyboard_in="a very long page"))
    steps.append(Step("scroll down", scrolls_a_page("down"), keyboard_in="the page beside a strip"))
    steps.append(Step("scroll down", nothing, keyboard_in="number beside a strip"))
    return (*steps, Step("scroll up", scrolls_a_page("up"), keyboard_in="slider"), Step("scroll down a little", scrolls("down"), keyboard_in="slider"),
            Step("scroll down", scrolls_a_page("down"), keyboard_in="only an area scrolls"), Step("tab 1", shows("One")))


def steps_for(platform: str) -> tuple[Step, ...]:
    if platform != "linux":
        return (*scrolling(platform), *STEPS)
    wheel = {"keep scrolling", "继续向上滚动", "scroll down", "scroll down a little", "往上一点", "scroll up", "滚动到底部", "scroll to the top"}
    steps = [replace(step, change=nothing, asks_model=True, continuous=None) if step.words in wheel else step for step in STEPS[:-1]]
    steps.extend(Step(step.words, nothing, asks_model=True) for step in SIDEWAYS)
    return (*steps, Step("tab one", shows("One"), alone=True), Step("tab 2", shows("Two"), alone=True), replace(STEPS[-1], alone=True))


def brave_steps(steps: tuple[Step, ...]) -> tuple[Step, ...]:
    return tuple(replace(step, change=tabs(+1, "Downloads")) if step.words == "show the downloads page" else step for step in steps)


@dataclass(frozen=True)
class Differs:
    """How a browser differs from Chrome: its new tab, and what the model gets because its keys are not known."""

    new_tab: str
    to_the_model: frozenset[str]
    on_a_mac: frozenset[str] = frozenset()  # and there these too
    unmoved: str = ""  # where a turn of the wheel moves nothing, and the bar says that it is not sure


_NOT_KNOWN = frozenset({"bookmark this page", "show the downloads page", "open the history"})
OTHERS = {
    # It gives a second turn soon after the first to the same part of the page.
    "firefox": Differs("New Tab", _NOT_KNOWN - {"bookmark this page"}, on_a_mac=frozenset({"scroll to the top", "scroll to the bottom", "滚动到底部"}),
                       unmoved="the page beside a strip"),
    "opera": Differs("Speed Dial", _NOT_KNOWN | {"go to the last tab"}, on_a_mac=frozenset({"find on this page"})),
}


def other_steps(steps: tuple[Step, ...], browser: str, platform: str) -> tuple[Step, ...]:
    differs = OTHERS[browser]
    to_the_model = differs.to_the_model | (differs.on_a_mac if platform == "darwin" else frozenset())

    def adapted(step: Step) -> Step:
        if step.words in to_the_model:
            return replace(step, change=nothing, asks_model=True, opens_a_bubble=False, bookmarks=False)
        if step.keyboard_in and step.keyboard_in == differs.unmoved:
            return replace(step, change=nothing, contains="unconfirmed")
        return replace(step, change=tabs(+1, differs.new_tab)) if step.words == "open a new tab" else step

    return tuple(map(adapted, steps))


def edge_steps(steps: tuple[Step, ...], panel_visible: Callable[[str, str], bool]) -> tuple[Step, ...]:
    panels = {"show the downloads page": "Downloads", "open the history": "History"}

    def opens(panel: str) -> Change:
        def change(first: Window, before: Window, now: Window) -> str:
            return (nothing(first, before, replace(now, front=replace(now.front, focused=before.front.focused)))
                    or _said(panel_visible(panel, before.front.name), f"Edge did not show {panel}"))
        return change

    return tuple(replace(step, change=opens(panels[step.words])) if step.words in panels else step for step in steps)


def _reply_matches(step: Step, now: Seen) -> bool:
    if step.calendar:
        return any(now.said == step.calendar(when) for when in now.moments)
    return now.said.startswith(step.says) if step.says.endswith(" ") else not step.says or step.says == now.said


def _movement(step: Step, first: Window, before: Window, now: Seen) -> str:
    problem = step.change(first, before, now.window)
    if problem and step.continuous and now.seconds >= 30:
        moved = now.window.front.scroll - before.front.scroll
        distance = moved if step.continuous == "down" else -moved
        if distance >= before.front.view > 0:
            return scrolls(step.continuous)(first, before, now.window)
    return problem


def faults(step: Step, first: Window, before: Window, now: Seen) -> list[str]:
    """What is wrong after ``step``; ``first``: the window as the run began."""
    correct = _reply_matches(step, now)
    found = [
        _said(now.ending == "done", f"it ended with {now.ending}"),
        _said(step.contains in now.said, f"unexpected reply: {now.said!r}"),
        _movement(step, first, before, now),
        _said(not now.others_changed, "another window changed"),
        _said(correct, f"unexpected calendar answer: {now.said!r}" if step.calendar else f"it said {now.said!r}, not {step.says!r}"),
    ]
    if step.asks_model:
        found.append(_said(now.model_calls > 0, "the model was not asked"))
    else:
        found.append(_said(now.model_calls == 0, f"the model was asked {now.model_calls} time(s)"))
    return [fault for fault in found if fault]


def lost_bookmarks(steps: Iterable[Step], kept: int) -> list[str]:
    """The words that were to make a bookmark, unless Chrome's file has one for each."""
    said = [step.words for step in steps if step.bookmarks]
    return said if kept != len(said) else []

def presses(name: str, *, ticked: tuple[str, ...] | None = None) -> Change:
    def change(first: Window, before: Window, now: Window) -> str:
        checked = before.front.ticked if ticked is None else ticked
        expected = replace(before.front, pressed=(*before.front.pressed, name), ticked=checked, focused=now.front.focused,
                           active=now.front.active)
        return nothing(first, replace(before, front=expected), now)
    return change


def selects_existing(name: str) -> Change:
    def change(first: Window, before: Window, now: Window) -> str:
        return _said(before.tabs == now.tabs, "the tabs changed") or shows(name)(first, before, now)
    return change


BY_NAME = (
    Step("next tab", shows("Two")),
    Step("click count up", presses("Count up")),
    Step("点击“Count up”按钮", presses("Count up")),
    Step("press the more news link", presses("More news")),
    Step("click delete draft", presses("Delete draft"), asks=True),
    Step("click twin", nothing, asks_model=True),
    Step("click locked", nothing, asks_model=True),
    Step("click secret code", nothing, asks_model=True),
    Step("click home", nothing, asks_model=True),  # a hidden button of the browser, not on the page
    Step("click count up", nothing, mode="dry", contains="Count up"),
    Step("tick rush order", presses("Rush order", ticked=("Rush order", "Gift wrap")), contains="is ticked"),
    Step("勾选“Rush order”", nothing, contains="本来就已勾选"),
    Step("untick the gift wrap checkbox", presses("Gift wrap", ticked=("Rush order",)), contains="not ticked any more"),
    Step("取消勾选 Gift wrap", nothing, contains="没有勾选"),
    Step("勾选 Gift wrap", presses("Gift wrap", ticked=("Rush order", "Gift wrap")), says="“Gift wrap”已勾选。"),
    Step("取消勾选“Gift wrap”", presses("Gift wrap", ticked=("Rush order",)), says="“Gift wrap”已取消勾选。"),
    Step("tick count up", nothing, asks_model=True),  # it is no checkbox
    Step("go to the three tab", selects_existing("Three")),
    Step("切换到 Two 标签页", selects_existing("Two")),
    Step("go to the two tab", nothing, contains="already showing"),
    Step("go to the four tab", nothing, asks_model=True),
)


def reveals(*names: str) -> Change:
    def change(first: Window, before: Window, now: Window) -> str:
        return (_said(now.front.scroll != before.front.scroll, "the page did not move") or _said(now.front.texts == names, f"{now.front.texts} in view, not {names}")
                or nothing(first, replace(before, front=replace(before.front, scroll=now.front.scroll, texts=now.front.texts)), now))
    return change


def reveal_steps(platform: str) -> tuple[Step, ...]:
    """Texts far down the page Two. A Mac does not say whether a text is in view."""
    told, told_zh = ("is in view", "已在可见区域") if platform == "win32" else ("did not confirm", "未能确认")
    return (
        Step("scroll to delivery dates", reveals("Delivery dates"), contains=told),
        Step("滚动到“运费说明”", reveals("运费说明"), contains=told_zh),
        Step("scroll to “Delivery dates”", reveals("Delivery dates"), contains=told),
        Step("scroll to folded words", reveals(), contains="did not confirm"),
        Step("scroll to delivery dates", nothing, mode="dry", contains="Delivery dates"),
        Step("scroll to twin", nothing, asks_model=True),
        Step("scroll to delivery dates and click it", nothing, asks_model=True),
    )


def _by_the_model(steps: Iterable[Step]) -> tuple[Step, ...]:
    return tuple(Step(step.words, nothing, asks_model=True, mode=step.mode) for step in steps)


def named_steps(platform: str, flags: tuple[str, ...]) -> tuple[Step, ...]:
    reveal = reveal_steps(platform)
    if platform != "linux":
        return (*BY_NAME, *reveal)
    if "--force-renderer-accessibility" in flags:
        return (*BY_NAME, *_by_the_model(reveal))
    return (BY_NAME[0], *_by_the_model((*BY_NAME[1:], *reveal)))
