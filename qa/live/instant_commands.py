"""The commands that instant_browser.py tries in a real browser, and how it judges each from what the page shows.

A new instant command gets a line in ``STEPS``: what is said, and what must be true of the page afterwards."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, Protocol

TABS = 3  # the window under test has tabs T1 to T3
SLACK = 3  # px a page's width may differ at the same zoom


@dataclass(frozen=True)
class Step:
    words: str
    tabs: int = 0  # how many tabs further the browser must be
    zoom: Literal["", "in", "out", "base"] = ""
    asks_model: bool = False
    mode: Literal["act", "dry"] = "act"


@dataclass(frozen=True)
class Page:
    tab: int
    width: int  # of the page in its own pixels: smaller when zoomed in


@dataclass(frozen=True)
class Seen:
    page: Page
    ending: str
    model_calls: int
    elsewhere: int  # events from the browser window that no command is for


STEPS = (
    Step("next tab", tabs=1),
    Step("next tab", tabs=1),
    Step("previous tab", tabs=-1),
    Step("下一个标签页", tabs=1),
    Step("go to the next tab", tabs=1),
    Step("上一个标签页", tabs=-1),
    Step("zoom in", zoom="in"),
    Step("放大", zoom="in"),
    Step("zoom out", zoom="out"),
    Step("reset zoom", zoom="base"),
    Step("缩小", zoom="out"),
    Step("恢复默认大小", zoom="base"),
    Step("next tab", mode="dry"),
    Step("next tab and reload", asks_model=True),
    Step("next tab", tabs=1),
)


class PageEvent(Protocol):
    win: str
    tab: str
    visible: bool | None
    width: int | None


def page_of(events: Iterable[PageEvent]) -> Page | None:
    """What the window under test shows: the last page in it that said it is visible."""
    shown = [event for event in events if event.win == "W2" and event.visible and event.width]
    return Page(int(shown[-1].tab[1:]), shown[-1].width) if shown else None


def _zoom_fault(step: Step, first: Page, before: Page, now: Page) -> str:
    match step.zoom:
        case "in":
            return "" if now.width < before.width - SLACK else "the page did not zoom in"
        case "out":
            return "" if now.width > before.width + SLACK else "the page did not zoom out"
        case "base":
            return "" if abs(now.width - first.width) <= SLACK else "the zoom is not back"
        case _:
            return "" if abs(now.width - before.width) <= SLACK else "the zoom changed"


def faults(step: Step, first: Page, before: Page, now: Seen) -> list[str]:
    """What is wrong after ``step``; ``first``: the page as the run began, whose zoom a reset goes back to."""
    want = (before.tab - 1 + step.tabs) % TABS + 1
    found = [
        "" if now.ending == "done" else f"it ended with {now.ending}",
        "" if now.page.tab == want else f"tab {now.page.tab} is showing, not tab {want}",
        _zoom_fault(step, first, before, now.page),
        "another window changed" if now.elsewhere else "",
    ]
    if step.asks_model:
        found.append("" if now.model_calls else "the model was not asked")
    elif now.model_calls:
        found.append(f"the model was asked {now.model_calls} time(s)")
    return [fault for fault in found if fault]
