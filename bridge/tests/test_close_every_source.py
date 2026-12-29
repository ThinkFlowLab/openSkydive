"""Whatever window a step closes, its question named it.

The steps are put together from parts, asked about, and then run against a computer that only notes what is closed.
"""

import itertools
import os
from collections.abc import Iterable
from types import SimpleNamespace

import pytest

from openskydive_bridge import driver_patches
from openskydive_bridge.plan_runner import Reply

from .test_harmless_asks import LIST, LISTED, Run
from .test_one_close_check import HEAD, NOTES, in_front  # noqa: F401 - used by every test here

TITLES = {2: "Shopping - Notepad", 5: "Untitled - Notepad"}
LISTING = "\n".join(f"app=3 window={number} {title!r} (foreground app)" for number, title in TITLES.items())
PAGE = HEAD + "0 window Two\n\t1 document A"
START = f'x = {NOTES}\nws = computer.list_windows(app_name="Notepad").windows\ncount = len(ws)'


@pytest.fixture(params=[False, True], ids=["any key", "asked keys"], autouse=True)
def refuses(request, monkeypatch) -> bool:
    """Whether the driver refuses a shortcut that was not asked about."""
    monkeypatch.setattr(driver_patches, "offers_ask_first", lambda: request.param)
    return request.param


class Computer:
    """Notes the windows that are closed. A key that names no window goes to the first one still open."""

    def __init__(self) -> None:
        self.closed: list[int] = []
        self.refused: list[str] = []  # the shortcuts that the driver presses only when they were asked about

    def app(self, name: object = None, **_: object) -> "App":
        return App(self)

    def list_windows(self, **_: object) -> SimpleNamespace:
        return SimpleNamespace(windows=[SimpleNamespace(app_id=3, window_ref=n, title=t) for n, t in TITLES.items()])

    def key(self, key: str, window: int | None) -> None:
        if key in self.refused:
            raise PermissionError(key)
        if key == "alt+f4":
            left = [number for number in TITLES if number not in self.closed]
            self.closed.append(window or (left or [2])[0])


class App:
    def __init__(self, computer: Computer) -> None:
        self.computer = computer

    def close_window(self, window: int) -> None:
        self.computer.closed.append(window)

    def press_key(self, key: str, *, window: int | None = None) -> None:
        self.computer.key(key, window)

    def element(self, ref: object, *, window: int | None = None) -> "Element":
        return Element(self.computer, window)


class Element:
    def __init__(self, computer: Computer, window: int | None) -> None:
        self.computer, self.window = computer, window

    def press_key(self, key: str) -> None:
        self.computer.key(key, self.window)

    def perform_action(self, action: str) -> None:
        if action == "Window.Close":
            self.computer.key("alt+f4", self.window)


# Each way to close: what goes before it, and what closes window N.
CLOSES = {
    "method": ("", "x.close_window(N)"),
    "action": ("", "x.element(0, window=N).perform_action('Window.Close')"),
    "key": ("", "x.press_key('alt+f4', window=N)"),
    "key in front": ("", "x.press_key('alt+f4')"),
    "key at an element": ("", "x.element(1, window=N).press_key('alt+f4')"),
    "name": ("kept = x.close_window", "kept(N)"),
    "function": ("def shut(n):\n    x.close_window(n)", "shut(N)"),
    "lambda": ("shut_it = lambda n: x.close_window(n)", "shut_it(N)"),
    "keys in a function": ("def keys(n):\n    x.press_key('alt+f4', window=n)", "keys(N)"),
    "keys on what is given": ("def on(it):\n    it.press_key('alt+f4')", "on(x.element(1, window=N))"),
    "dict": ("held = {'c': x.close_window}", "held.get('c')(N)"),
    "dict of all": ("holds = {'c': x.close_window}", "for f in holds.values():\n    f(N)"),
    "list": ("listed = [x.close_window]", "listed[0](N)"),
    "class": ("class Holder:\n    do = x.close_window", "Holder.do(N)"),
    "key method": ("press = x.press_key", "press('alt+f4', window=N)"),
    "action method": ("act = x.element(0, window=N).perform_action", "act('Window.Close')"),
    "action in a dict": ("acts = {'c': x.element(0, window=N).perform_action}", "acts.get('c')('Window.Close')"),
    "map": ("", "list(map(x.close_window, [N]))"),
    "listed": ("", "for w in ws:\n    if w.window_ref == N:\n        x.close_window(w.window_ref)"),
}
# What the keys go to is the app or an element of it: <one> where <yes> holds.
EITHER = {
    "try": "try:\n    t = <one> if <yes> else 1 / 0\nexcept Exception:\n    t = <other>",
    "if": "t = <other>\nif <yes>:\n    t = <one>",
    "if and else": "if <yes>:\n    t = <one>\nelse:\n    t = <other>",
    "expression": "t = <one> if <yes> else <other>",
    "or": "t = (<yes> and <one>) or <other>",
    "function": "def pick():\n    if <yes>:\n        return <one>\n    return <other>\nt = pick()",
    "lambda": "pick = lambda: <one> if <yes> else <other>\nt = pick()",
    "loop": "for t in (<other>, <one>):\n    if <yes>:\n        break",
    "list": "t = [<other>, <one>][int(<yes>)]",
    "dict": "t = {True: <one>, False: <other>}.get(<yes>)",
    "next": "t = next(it for it in ([<one>] if <yes> else [<other>]))",
    "unpacked": "t, other = (<one>, <other>) if <yes> else (<other>, <one>)",
    "while": "t = <other>\nwhile <yes>:\n    t = <one>\n    break",
    "walrus": "(t := <one>) if <yes> else (t := <other>)",
}
ORDERS = {
    "one after the other": "{0}\n{1}",
    "one of two": "if count > 1:\n{0:in}\nelse:\n{1:in}",
    "the other of two": "if count > 9:\n{0:in}\nelse:\n{1:in}",
    "in a loop": "for turn in range(2):\n    if turn:\n{0:deep}\n    else:\n{1:deep}",
    "where one fails": "try:\n{0:in}\n    1 / 0\nexcept Exception:\n{1:in}",
    "in functions": "def first():\n{0:in}\ndef second():\n{1:in}\nfor each in (first, second):\n    each()",
}


class Part(str):
    def __format__(self, how: str) -> str:
        pad = {"in": "    ", "deep": "        "}.get(how, "")
        return "\n".join(pad + line for line in self.splitlines())


async def closes_unnamed(steps: list[str], *, safe: bool = True) -> tuple[int, str | None]:
    """How many windows the steps closed, as far as they were let run, and the first step that closed one its question did not name."""
    run, computer, names = Run(confirm=safe), Computer(), {}
    names["computer"] = computer

    async def look(code: str) -> Reply:
        return Reply(True, LISTED if code == LIST else LISTING if "list_windows" in code else PAGE)

    run.step.reads_with(look)
    run.step.app_request = "Tidy up"
    for step in steps:
        before, asked = len(computer.closed), len(run.questions)
        told = await run.step("Go on", step)
        if told is not None and not safe:  # Normal mode has the model look at the user's words once more
            told = await run.step("Go on", step)
        if told is not None:  # the bridge did not let it run, as a key that the code does not show
            assert told.startswith("Not run: ")
            break
        run.step.step_ended("tool_result", {"result": ""})
        assert len(run.questions) <= asked + 1
        computer.refused = run.step.not_asked(step) or []
        try:
            exec(step, names)  # noqa: S102 - code written above, against the computer above
        except PermissionError:
            assert computer.refused
        question = " ".join(run.questions[asked:])
        if not safe:
            assert question == ""
            continue
        for window in computer.closed[before:]:
            if TITLES[window] not in question and "in an unknown app" not in question:
                return len(computer.closed), f"{window} is not in {question!r} of\n{step}"
    return len(computer.closed), None


def together(first: str, second: str, order: str, apart: bool) -> list[str]:
    (kept, one), (kept_too, two) = CLOSES[first], CLOSES[second]
    before = "\n".join(part for part in (kept.replace("N", "2"), kept_too.replace("N", "5")) if part)
    use = ORDERS[order].format(Part(one.replace("N", "2")), Part(two.replace("N", "5")))
    return [f"{START}\n{before}", use] if apart else [f"{START}\n{before}\n{use}"]


def some(combinations: Iterable[tuple]) -> list[tuple]:
    """All of them take minutes: OSD_ALL_COMBINATIONS=1. Otherwise every seventh, which has each part in it."""
    return [*combinations][::1 if os.environ.get("OSD_ALL_COMBINATIONS") else 7]


@pytest.mark.parametrize("apart", [False, True], ids=["one step", "two steps"])
@pytest.mark.parametrize("first", CLOSES)
async def test_every_window_two_ways_close_is_in_the_question(first: str, apart: bool) -> None:
    missed, ran = [], 0
    for second, order in some(itertools.product(CLOSES, ORDERS)):
        closed, unnamed = await closes_unnamed(together(first, second, order, apart))
        ran += closed > 0
        missed += [unnamed] if unnamed else []
    assert not missed, f"{len(missed)}, such as {missed[0]}"
    assert ran > 2


def either(way: str, first: bool, holds: bool, apart: bool) -> list[str]:
    it = {"<yes>": f"(count > {1 if holds else 9})", "<one>": "x", "<other>": "x.element(1, window=5)"}
    if not first:
        it["<one>"], it["<other>"] = it["<other>"], it["<one>"]
    pick = EITHER[way]
    for mark, code in it.items():
        pick = pick.replace(mark, code)
    return [START, pick, "t.press_key('alt+f4')"] if apart else [f"{START}\n{pick}\nt.press_key('alt+f4')"]


@pytest.mark.parametrize("apart", [False, True], ids=["one step", "more steps"])
@pytest.mark.parametrize("holds", [False, True])
@pytest.mark.parametrize("first", [False, True], ids=["element first", "app first"])
@pytest.mark.parametrize("way", EITHER)
async def test_an_app_or_an_element_of_it(way: str, first: bool, holds: bool, apart: bool, refuses: bool) -> None:
    closed, unnamed = await closes_unnamed(either(way, first, holds, apart))
    assert (closed == 1 or refuses) and not unnamed, unnamed


@pytest.mark.parametrize("apart", [False, True], ids=["one step", "two steps"])
@pytest.mark.parametrize("other", CLOSES)
@pytest.mark.parametrize("way", EITHER)
async def test_an_app_or_an_element_beside_another_way(way: str, other: str, apart: bool) -> None:
    missed = []
    kept, use = (part.replace("N", "5") for part in CLOSES[other])
    for first, holds, order in some(itertools.product((False, True), (False, True), ORDERS)):
        pick = either(way, first, holds, False)[0].removesuffix("t.press_key('alt+f4')")
        use_both = ORDERS[order].format(Part("t.press_key('alt+f4')"), Part(use))
        steps = [f"{pick}\n{kept}", use_both] if apart else [f"{pick}\n{kept}\n{use_both}"]
        _, unnamed = await closes_unnamed(steps)
        missed += [unnamed] if unnamed else []
    assert not missed, f"{len(missed)}, such as {missed[0]}"


@pytest.mark.parametrize("first", CLOSES)
async def test_normal_mode_asks_about_none_of_them(first: str) -> None:
    for second, order, apart in some(itertools.product(CLOSES, ORDERS, (False, True))):
        await closes_unnamed(together(first, second, order, apart), safe=False)
