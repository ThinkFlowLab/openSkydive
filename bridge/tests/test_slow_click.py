"""qa/live/slow_click.py: a click that an app answers late or loses, with the real brain and a pretend window."""

import asyncio
import re

import pytest

pytest.importorskip("httpx", reason="httpx comes with the agent and the mcp and gpt-live extras")

from openskydive_bridge import live_brain  # noqa: E402
from openskydive_bridge.live_brain import LiveBrain, wires  # noqa: E402
from openskydive_bridge.preamble import _PREAMBLES  # noqa: E402

from . import live_path  # noqa: E402, F401 - makes qa/live importable
from .test_live_brain import SYSTEM, TOOLS, png, result  # noqa: E402
from slow_click import TASK, TITLE, Shopper, decide, judge, table  # noqa: E402
from slow_click import result as came_to  # noqa: E402

THINKS_S = 0.6  # how long the model takes to answer
LISTS_S, PICTURES_S = 0.8, 0.2  # how long the driver takes for the window's list and then for its picture
FOCUS = "(reports focus) "
LOOKED_AT = "Tree: full\n\t3 web area (reports focus) Slow mug shop\n\t4 text Mugs: 0\n\t5 button Add a mug"


class Window:
    """The mug shop as the driver shows it, on a clock of its own that only sleeps, reads and answers move."""

    def __init__(self, counts: bool, after: float, picture_first: bool = False) -> None:
        self.picture_first = picture_first  # as on Windows; elsewhere the driver takes the list first
        self.now, self.mugs, self.first = 0.0, 0, None
        self.first_counts, self.after = counts, after
        self.listed: dict[int, str] = {}  # what the last read listed
        self.clicked: list[float] = []
        self.picture = png(100, 100)

    def _shown(self, at: float) -> int:
        return self.mugs if self.first is not None and at >= self.first + self.after else 0

    def _click(self) -> str:
        self.clicked.append(self.now)
        self.mugs += self.first is not None or self.first_counts
        self.first = self.now if self.first is None else self.first
        return "Action [dispatched]: #1 Window 0 / click.\n"

    def _read(self, full: bool) -> str:
        if self.picture_first:
            self._take_picture()
        shown = self._shown(self.now)
        self.now += LISTS_S
        clicked = self.first is not None
        listed = {3: f"web area {'' if clicked else FOCUS}Slow mug shop", 4: f"text Mugs: {shown}",
                  5: f"button {FOCUS if clicked else ''}Add a mug"}
        if shown != self._shown(self.now):  # the page answered meanwhile: a part of the list is new, or gone
            listed[6] = f"status Mugs: {self._shown(self.now)}" if self.picture_first else "text <unavailable>"
        before, self.listed = self.listed, listed
        if not self.picture_first:
            self._take_picture()
        if full or not before:
            return "Tree: full\n" + "\n".join(f"\t{number} {words}" for number, words in listed.items())
        changed = [f"~\t{number} {words}" for number, words in listed.items() if before.get(number) != words]
        return "\n".join(["Tree: diff", *changed]) if changed else "Tree: unchanged"

    def _take_picture(self) -> None:
        self.picture = png(100, 100 + self._shown(self.now))
        self.now += PICTURES_S

    def run(self, code: str) -> tuple[str, str | None]:
        """What the driver answers to this code: its text and, after a read, the window's picture."""
        if "list_apps" in code:
            return f"app=2 'chrome' (running) · 1 window '{TITLE}'", None
        said = ""
        for line in code.splitlines():
            if re.search(r"\.click\(|perform_action", line):
                said += self._click()
            elif line.startswith("time.sleep("):
                self.now += float(line[11:-1])
            elif line.strip().startswith("app.read(") and "Tree:" not in said:
                said += self._read("full=True" in line)
        return said, self.picture


async def shop(window: Window, at: list[int] | None) -> list[str]:
    """Runs the task to its end. Returns the code of every call."""
    model = Shopper()
    model.at = at
    env = model.env
    brain = LiveBrain(env, wires(env, None), clock=lambda: window.now)
    history, ran, asked = [SYSTEM, {"role": "user", "content": _PREAMBLES["act"] + "\n\n" + TASK}], [], 0
    try:
        while calls := (await brain.ask(history, TOOLS)).calls:
            window.now += THINKS_S * (model.asked - asked)
            asked = model.asked
            for call in calls:
                ran.append(call["args"]["code"])
                history += result(call["id"], *window.run(ran[-1]))
            assert len(ran) < 30, "the task does not end"
    finally:
        await brain.close()
        model.close()
    return ran


@pytest.mark.parametrize("at", [None, [500, 500]], ids=["element", "point"])
@pytest.mark.parametrize("counts, after", [(True, 0.0), (True, 1.6), (False, 0.0)], ids=["now", "slow", "lost"])
def test_one_mug_is_added_when_the_first_click_shows_late_or_is_lost(counts, after, at):
    window = Window(counts, after)
    asyncio.run(shop(window, at))
    assert window.mugs == 1


@pytest.mark.parametrize("picture_first", [False, True])
@pytest.mark.parametrize("after", [step / 10 for step in range(0, 26)])
def test_one_mug_is_added_whenever_the_page_answers_even_in_the_middle_of_a_read(after, picture_first):
    window = Window(True, after, picture_first)
    asyncio.run(shop(window, None))
    assert window.mugs == 1


def test_a_click_that_shows_at_once_is_read_once():
    ran = asyncio.run(shop(Window(True, 0.0), None))
    assert len(ran) == 3 and ran[-1].count("app.read(") == 2  # the apps, a look, the click with its read (and that read's fallback)


def test_a_lost_click_is_read_again_for_no_more_than_three_seconds():
    window = Window(False, 0.0)
    asyncio.run(shop(window, None))
    first, second = window.clicked
    assert 3.0 <= second - first <= 3.0 + live_brain.SETTLE + LISTS_S + PICTURES_S + THINKS_S


# ---- the stand-in and the judging ----------------------------------------------------------------------------------

LISTED = {"role": "user", "content": f"app=2 'chrome' (running) · 1 window '{TITLE}'"}
LOOKED = {"role": "tool", "content": LOOKED_AT}


def clicked(times: int) -> dict:
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "click"}}] * times}


@pytest.mark.parametrize("told, action", [
    ([], ("apps", {})),
    ([LISTED], ("look", {"app": 2})),
    ([LISTED, LOOKED], ("click", {"app": 2, "title": "Add a mug", "element": 5})),
    ([LISTED, LOOKED, clicked(1), {"role": "tool", "content": "Tree: unchanged"}], ("click", {"app": 2, "title": "Add a mug", "element": 5})),
    ([LISTED, LOOKED, clicked(1), {"role": "tool", "content": "~\t4 text Mugs: 1"}], ("finish", {"answer": "The page shows 1."})),
    ([LISTED, LOOKED, clicked(4)], ("finish", {"answer": "The page shows 0."})),
])
def test_the_stand_in_clicks_until_it_is_shown_a_mug(told, action):
    assert decide([SYSTEM, *told], None) == action


@pytest.mark.parametrize("ended, counted, came", [
    ("done", [True], "right"), ("done", [False, True], "right"), ("done", [True, True], "too many"), ("done", [False], "none"),
    ("done", [], "broken"), ("paused", [True], "broken"),
])
def test_a_trial_is_judged_by_what_the_page_counted(ended, counted, came):
    assert came_to(ended, [{"counted": c} for c in counted]) == came


@pytest.mark.parametrize("results, code", [(["right", "right"], 0), (["right", "too many"], 1), (["none"], 1),
                                           (["too many", "broken"], 2), ([], 2)])
def test_a_run_with_a_broken_trial_says_nothing(results, code):
    rows = [{"kind": "slow", "aim": "point", "result": r, "seconds": 3.0} for r in results]
    assert judge(rows) == code
    assert all(r in table(rows) for r in results)
