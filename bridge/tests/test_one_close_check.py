"""Closing a window is one thing, however a step writes it: Normal mode never asks, Safe mode asks each time."""

import re

import pytest

from openskydive_bridge import authorizer, foreground
from openskydive_bridge.gate import Gate
from openskydive_bridge.plan_runner import Reply
from openskydive_bridge.scope import OneApp

from .test_harmless_asks import LIST, LISTED, Run

NOTES = 'computer.app("Notepad")'
WAYS = {
    "method": NOTES + ".close_window(window=2)",
    "position": NOTES + ".close_window(2)",
    "number": "computer.app(3).close_window(2)",
    "variable": f"app = {NOTES}\napp.close_window(2)",
    "getattr": f"getattr({NOTES}, 'close_window')(2)",
    "kept in a name": f"close = {NOTES}.close_window\nclose(2)",
    "action": NOTES + '.element(0, window=2).perform_action("Window.Close")',
    "action of a variable": f'app = {NOTES}\nbar = app.element(0)\nbar.perform_action("Window.Close")',
    "action by keyword": f'{NOTES}.element(0).perform_action(action="Window.Close")',
    "action kept in a name": f'what = "Window.Close"\n{NOTES}.element(0).perform_action(what)',
    "Alt+F4": NOTES + '.press_key("Alt+F4")',
    "Ctrl+W": NOTES + '.press_key("ctrl+w")',
    "Command+W": NOTES + '.press_key("super+w")',
    "listed": 'for w in computer.list_windows(app_name="Notepad").windows:\n    computer.app(w.app_id).close_window(w.window_ref)\n    break',
}
ONE_WINDOW = "app=3 window=2 'Shopping - Notepad' (foreground app)"
TWO_WINDOWS = ONE_WINDOW + "\napp=3 window=5 'Untitled - Notepad' (foreground app)"


@pytest.fixture(autouse=True)
def in_front(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(foreground, "shortcut_window", lambda *_: ("notepad", "17:2"))
    monkeypatch.setattr("sys.platform", "win32")  # which end of a list of windows is the last used one differs


def screen(windows: str, reads: list | None = None):
    async def look(code: str) -> Reply:
        if reads is not None:
            reads.append(code)
        return Reply(True, LISTED if code == LIST else windows if "list_windows" in code else "")
    return look


def run_with(windows: str = ONE_WINDOW, *, safe: bool, words: str = "Tidy up") -> Run:
    run = Run(confirm=safe)
    run.step.reads_with(screen(windows))
    run.step.app_request = words
    return run


async def went(run: Run, code: str) -> str | None:
    """None where the step was let through, else what the model is told."""
    said = await run.step("Go on", code)
    if said is None:
        run.step.step_ended("tool_result", {"result": ""})
    return said


@pytest.mark.parametrize("words", ["Tidy up", "Close Notepad"])
@pytest.mark.parametrize("code", WAYS.values(), ids=WAYS)
async def test_normal_mode_closes_without_a_question(code: str, words: str) -> None:
    run = run_with(safe=False, words=words)
    await run.list_apps()
    assert not await run.step.asks("Go on", code)
    assert await went(run, code) is None and run.questions == []


@pytest.mark.parametrize("words", ["Tidy up", "Close Notepad"])
@pytest.mark.parametrize("code", WAYS.values(), ids=WAYS)
async def test_safe_mode_asks_each_time_and_names_the_app(code: str, words: str) -> None:
    run = run_with(safe=True, words=words)
    await run.list_apps()
    assert await run.step.asks("Go on", code)
    for count in (1, 2):
        assert await run.asked(code) == 1
        assert "Notepad" in run.questions[count - 1]


@pytest.mark.parametrize("way", ["method", "number", "variable", "action"])
async def test_the_question_names_the_window(way: str) -> None:
    run = run_with(TWO_WINDOWS, safe=True)
    await run.list_apps()
    assert await run.asked(WAYS[way]) == 1
    assert "“Shopping - Notepad”" in run.questions[0] and "Untitled" not in run.questions[0]


async def test_an_app_known_from_an_earlier_step_is_named() -> None:
    run = run_with(safe=True)
    assert await went(run, f"app = {NOTES}\nprint(app.read())") is None
    assert await run.asked("app.close_window(2)") == 1
    assert "Notepad" in run.questions[0] and "Shopping" in run.questions[0]


async def test_a_question_without_the_window_list_still_names_the_app() -> None:
    run = Run(confirm=True)
    assert await run.asked(WAYS["method"]) == 1
    assert "Notepad" in run.questions[0]


async def test_a_method_kept_for_later_is_asked_about_when_used() -> None:
    run = run_with(safe=True)
    assert await run.asked(f"finish = {NOTES}.close_window") == 1
    assert await run.asked("finish(2)") == 1


@pytest.mark.parametrize("code", [
    'print("Window.Close")', NOTES + '.element(4).perform_action("Invoke")', NOTES + '.press_key("ctrl+f")'])
async def test_what_closes_no_window_is_not_said_to(code: str) -> None:
    run = run_with(safe=True)
    await run.asked(code)
    assert not any("window" in question for question in run.questions)


@pytest.mark.parametrize("safe", [False, True])
async def test_a_close_by_the_shortcut_of_the_window_in_front(safe: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.setattr(foreground, "shortcut_window", lambda *_: ("notepad", "17:2"))
    run = run_with(safe=safe)
    assert await run.asked(NOTES + '.press_key("alt+f4", window=2)') == int(safe)
    assert all("Notepad" in question or "notepad" in question for question in run.questions)


# --- several windows, Normal mode

async def test_asked_for_one_only_the_most_recent_closes_and_the_rest_are_counted() -> None:
    run = run_with(TWO_WINDOWS, safe=False, words="Close Notepad")
    other = NOTES + ".close_window(5)"
    assert "window=2" in await went(run, other)
    assert await went(run, WAYS["method"]) is None
    run.step.reads_with(screen(TWO_WINDOWS.splitlines()[1]))
    said = await went(run, other)
    assert said is not None and "one" in said
    assert await went(run, other) is not None
    assert run.questions == []


async def test_the_result_says_which_closed_and_how_many_are_left() -> None:
    run = run_with(TWO_WINDOWS, safe=False, words="Close Notepad")
    assert await run.step("Go on", WAYS["method"]) is None
    said = run.step.not_in_front(WAYS["method"])
    assert "Shopping - Notepad" in said and "1 more" in said and "Untitled" not in said
    assert run.step.not_in_front(WAYS["method"]) is None


ALL = {
    "loop": 'for w in computer.list_windows(app_name="Notepad").windows:\n    computer.app(w.app_id).close_window(w.window_ref)',
    "each": f"{NOTES}.close_window(2)\n{NOTES}.close_window(5)",
}


@pytest.mark.parametrize("code", ALL.values(), ids=ALL)
async def test_all_close_only_on_a_second_try_and_never_when_one_was_asked_for(code: str) -> None:
    run = run_with(TWO_WINDOWS, safe=False, words="Close every Notepad window")
    assert "all" in await went(run, code)
    assert await went(run, code) is None
    run = run_with(TWO_WINDOWS, safe=False, words="Close Notepad")
    assert await went(run, code) is not None
    assert await went(run, code) is not None
    assert run.questions == []


async def test_one_by_one_is_no_way_around() -> None:
    run = run_with(TWO_WINDOWS, safe=False, words="Tidy up")
    assert await went(run, WAYS["method"]) is None
    assert "all" in await went(run, NOTES + ".close_window(5)")
    run.step.new_app_request("Close the others as well")
    run.step.reads_with(screen(TWO_WINDOWS.splitlines()[1]))  # the first one is gone
    assert await went(run, NOTES + ".close_window(5)") is None


async def test_the_same_window_may_be_tried_again() -> None:
    run = run_with(TWO_WINDOWS, safe=False, words="Close Notepad")
    assert await went(run, WAYS["method"]) is None
    assert await went(run, WAYS["method"]) is None


async def test_a_window_opened_later_in_the_task_is_no_second_one() -> None:
    run = run_with(safe=False)
    assert await went(run, WAYS["method"]) is None
    run.step.reads_with(screen("app=3 window=9 'Untitled - Notepad' (foreground app)"))
    assert await went(run, NOTES + ".close_window(9)") is None


async def test_linux_lists_the_most_recent_last(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "linux")
    run = run_with(TWO_WINDOWS, safe=False, words="Close Notepad")
    assert "window=5" in await went(run, WAYS["method"])


async def test_one_app_written_in_two_ways_is_one_app() -> None:
    code = 'try:\n    app = computer.app("Notepad")\nexcept Exception:\n    app = computer.app("notepad")\napp.close_window(2)'
    run = run_with(safe=True)
    assert await run.asked(code) == 1
    assert "Notepad" in run.questions[0] and "notepad" not in run.questions[0]


HANDED_ON = {
    "a call for each": f"list(map({NOTES}.close_window, (2, 5)))",
    "until one is true": f"any(map({NOTES}.close_window, (2, 5)))",
    "a function of its own": f"def each(do, windows):\n    for w in windows:\n        do(w)\neach({NOTES}.close_window, (2, 5))",
    "threads": "from concurrent.futures import ThreadPoolExecutor\n"
               f"with ThreadPoolExecutor() as pool:\n    list(pool.map({NOTES}.close_window, (2, 5)))",
}


@pytest.mark.parametrize("code", HANDED_ON.values(), ids=HANDED_ON)
async def test_a_close_that_is_handed_on_does_not_close_more_than_was_asked_for(code: str) -> None:
    run = run_with(TWO_WINDOWS, safe=False, words="Close Notepad, only one window")
    assert await went(run, code) is not None and run.questions == []


@pytest.mark.parametrize("code", HANDED_ON.values(), ids=HANDED_ON)
async def test_a_close_that_is_handed_on_closes_all_when_that_was_asked_for(code: str) -> None:
    run = run_with(TWO_WINDOWS, safe=False, words="Close every Notepad window")
    if await went(run, code) is not None:
        assert await went(run, code) is None
    assert run.questions == []


# --- the close button of a title bar

HEAD = "Window 2, App: \"Notepad\" (window scope); computer.app('application:1a').read(window=2).\nTree: full\n"
BARS = {  # as the driver writes the windows of these programs; the button is 9 in each
    "win32, a program's own title bar": (
        "0 窗口 无标题 - 记事本, Secondary Actions: \"Window.Close\"\n\t1 文档 文本编辑器\n\t2 按钮 关闭\n"
        "\t3 标题栏 (replace-only, focusable) Value: 无标题 - 记事本\n\t\t4 菜单栏 系统\n\t\t\t5 菜单项目 系统\n"
        "\t\t7 按钮 最小化 | 8 按钮 最大化 | 9 按钮 关闭"),
    "win32, a dialog": "0 window Font\n\t1 button OK | 2 button Cancel\n\t3 title bar Value: Font\n\t\t9 button Close",
    "win32, a store app": (
        "0 窗口 计算器\n\t1 window (read-only) 计算器\n\t\t4 菜单栏 系统\n\t\t\t5 菜单项目 系统\n"
        "\t\t7 按钮 最小化 计算器 | 8 按钮 使 计算器 最大化 | 9 按钮 关闭 计算器\n\t2 窗口 计算器\n\t\t10 列表 导航"),
    "win32, a browser": (
        "0 window Two - Google Chrome\n\t1 pane (reported disabled) Click: deferred\n\t2 region Two\n\t\t3 region\n\t\t\t4 region\n"
        "\t\t\t\t5 region\n\t\t\t\t\t6 button Minimize | 7 button Maximize\n\t\t\t\t\t8 button Restore\n\t\t\t\t\t9 button Close\n"
        "\t\t\t\t10 region\n\t\t\t\t\tToolbar: 13 tool bar\n\t\t\t\t\t\t14 button Back"),
    "linux, a browser": (
        "0 window Two - Google Chrome\n\t1 container\n\t\t2 container\n\t\t\t6 button Minimize | 7 button Maximize\n"
        "\t\t\t8 button (hidden) Restore\n\t\t\t9 button Close, Secondary Actions: \"showContextMenu\"\n"
        "\t\t\t10 static text (hidden) Untitled\n\t\t\t11 container\n\t\t\t\tToolbar: 12 tool bar"),
    "darwin, any window": "0 standard window Notes\n\t9 close button\n\t7 full screen button\n\t8 minimize button",
}
BUTTON = {"click": NOTES + ".element(9).click()", "invoke": NOTES + ".element(9).perform_action('Invoke')",
          "point": NOTES + ".click(at=(990, 10), window=2)"}


def shown_button(run: Run, tree: str) -> None:
    run.step._labels.saw(HEAD + tree)  # noqa: SLF001
    run.step._labels.stand_for({BUTTON["point"]: BUTTON["click"]})  # noqa: SLF001


@pytest.mark.parametrize("way", BUTTON)
@pytest.mark.parametrize("bar", BARS)
async def test_the_button_of_a_title_bar_is_a_close(bar: str, way: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", bar.split(",")[0])
    run = run_with(safe=True)
    shown_button(run, BARS[bar])
    assert await run.asked(BUTTON[way]) == 1
    assert "“Shopping - Notepad”" in run.questions[0] and "Notepad" in run.questions[0]
    run = run_with(safe=False)
    shown_button(run, BARS[bar])
    assert await run.asked(BUTTON[way]) == 0


@pytest.mark.parametrize("tree", [
    "0 window Two\n\t1 region\n\t\t2 tool bar\n\t\t\t3 tab item One\n\t\t\t\t9 button Close",
    "0 window Two\n\t1 document A page\n\t\t2 region\n\t\t\t7 button Yes | 8 button No | 9 button Close",
    "0 window Two\n\t1 title bar Value: Two\n\t\t2 button Close\n\t3 dialog Save?\n\t\t7 button Save | 8 button Discard | 9 button Close",
    "0 window Two\n\t1 title bar Value: Two\n\t\t2 button Close\n\t7 button Yes | 8 button No | 9 button Close",
    "0 window Two\n\t1 dialog\n\t\t3 button 1 | 4 button 2 | 5 button 3 | 9 button Close",
], ids=["tab", "page", "dialog", "a window's own buttons", "keys"])
async def test_a_button_elsewhere_that_says_close_is_no_window_button(tree: str) -> None:
    run = run_with(safe=True)
    shown_button(run, tree)
    await run.asked(BUTTON["click"])
    assert not any("may close a window" in question or "may close the window" in question for question in run.questions)


async def test_a_title_bar_button_counts_as_the_window_it_is_in() -> None:
    run = run_with(TWO_WINDOWS, safe=False, words="Close Notepad")
    shown_button(run, BARS["win32, a browser"])
    assert await went(run, BUTTON["click"]) is None
    assert "Shopping" in run.step.not_in_front(BUTTON["click"])
    assert await went(run, NOTES + ".close_window(5)") is not None


async def test_a_title_bar_button_of_another_window_is_sent_back_once() -> None:
    run = run_with(TWO_WINDOWS, safe=False, words="Get Notepad out of the way")
    run.step._labels.saw(HEAD.replace("2", "5") + BARS["win32, a browser"])  # noqa: SLF001
    assert "window=2" in await went(run, BUTTON["click"])
    assert await went(run, BUTTON["click"]) is None


# Which element a step presses: every way to get at one, with every way to press it, after every kind of read.

SHOWN = BARS["win32, a browser"]
GET = {  # {n}: the number of an element, {name}: its name
    "number": ("", "app.element({n})"),
    "number and window": ("", "app.element({n}, window=2)"),
    "number by keyword": ("", "app.element(target={n})"),
    "number in a name": ("n = {n}\n", "app.element(n)"),
    "name": ("", "app.element({name!r})"),
    "name and window": ("", "app.element({name!r}, window=2)"),
    "path": ("", "app.element([{{'role': 'button', 'name': {name!r}}}])"),
    "longer path": ("", "app.element(['Two', {{'name': {name!r}}}])"),
    "path in a name": ("path = [{{'role': 'button', 'name': {name!r}}}]\n", "app.element(path)"),
    "element in a name": ("button = app.element({n})\n", "button"),
    "element in a list": ("held = [app.element({n})]\n", "held[0]"),
    "element from a function": ("def get():\n    return app.element({n})\n", "get()"),
    "method in a name": ("get = app.element\n", "get({n})"),
    "method by name": ("", "getattr(app, 'element')({n})"),
}
PRESS = {
    "click": "{it}.click()", "double click": "{it}.double_click()", "invoke": "{it}.invoke()",
    "action": "{it}.perform_action('Invoke')", "key": "{it}.press_key('Enter')", "space": "{it}.press_key('space')", "by name": "getattr({it}, 'click')()",
    "kept": "press = {it}.click\npress()", "target": "computer.click(target={it})",
    "function": "def press(one):\n    one.click()\npress({it})",
}
FULL, SOME = HEAD + SHOWN, HEAD.replace("full", "partial") + SHOWN
CHANGED = HEAD.replace("full", "diff") + "~ 9 button {}\n~ 7 button {}"
READS = {"full": [FULL], "partial": [SOME], "changes": [FULL, CHANGED.format("Close", "Maximize")],
         "state": [FULL, CHANGED.format("(disabled) Close", "Maximize"), CHANGED.format("Close", "(focused) Maximize")]}


def pressing(get: str, press: str, number: int, name: str) -> str:
    before, it = (part.format(n=number, name=name) for part in GET[get])
    return f"app = {NOTES}\n{before}{PRESS[press].format(it=it)}"


async def after(reads: list[str], code: str, *, safe: bool, windows: str = ONE_WINDOW) -> Run:
    run = run_with(safe=safe, words="Close Notepad")

    async def look(asked: str) -> Reply:
        return Reply(True, LISTED if asked == LIST else windows if "list_windows" in asked else reads[0])
    run.step.reads_with(look)
    await run.list_apps()
    for text in reads:
        run.step._labels.saw(text)  # noqa: SLF001
    assert await went(run, code) is None
    return run


def on_closing(run: Run) -> list[str]:
    return [question for question in run.questions if "close" in question]


@pytest.mark.parametrize("read", READS)
@pytest.mark.parametrize("press", PRESS)
@pytest.mark.parametrize("get", GET)
async def test_whichever_way_a_window_button_is_pressed(get: str, press: str, read: str) -> None:
    code = pressing(get, press, 9, "Close")
    assert len((await after(READS[read], code, safe=True)).questions) == 1
    assert (await after(READS[read], code, safe=False)).questions == []


@pytest.mark.parametrize("read", READS)
@pytest.mark.parametrize("press", PRESS)
@pytest.mark.parametrize("get", GET)
@pytest.mark.parametrize("other", [(7, "Maximize"), (14, "Back")], ids=["another of the bar", "of the page"])
async def test_no_other_button_is_taken_for_it(get: str, press: str, read: str, other: tuple[int, str]) -> None:
    code = pressing(get, press, *other)
    assert on_closing(await after(READS[read], code, safe=True)) == []


MAY_BE = {
    "one of some": "for n in (7, 9):\n    app.element(n).click()",
    "one of two": "import time\nn = 9 if time.time() % 2 else 7\napp.element(n).click()",
    "a sum": "app.element(8 + 1).click()",
    "a number that was read": "n = int(input())\napp.element(n).double_click()",
    "a name put together": "what = 'Close'\napp.element(f'{what}').click()",
    "a path put together": "what = 'Close'\napp.element([{'role': 'button', 'name': what.strip()}]).click()",
    "a parameter": "def press(n):\n    app.element(n).click()\npress(9)",
    "given open": "given = [9]\napp.element(*given).click()",
    "elements of a loop": "for one in map(app.element, (7, 9)):\n    one.click()",
    "one of some elements": "for one in sorted([app.element(7), app.element(9)], key=str):\n    one.click()",
}


@pytest.mark.parametrize("code", MAY_BE.values(), ids=MAY_BE)
async def test_an_element_the_code_does_not_show_may_be_the_button_of_a_window(code: str) -> None:
    code = f"app = {NOTES}\n{code}"
    asked = (await after([FULL], code, safe=True)).questions
    assert len(asked) == 1 and "may close" in asked[0]
    for windows in (ONE_WINDOW, TWO_WINDOWS):
        assert (await after([FULL], code, safe=False, windows=windows)).questions == []
    # Where no such button was read, there is nothing to ask about.
    assert on_closing(await after([HEAD + "0 window Two\n\t1 document A\n\t\t9 button Close"], code, safe=True)) == []


@pytest.mark.parametrize("bar", BARS)
@pytest.mark.parametrize("path", [False, True])
async def test_a_window_button_is_known_by_what_the_tree_calls_it(bar: str, path: bool) -> None:
    role, name = re.search(r"(?<=\b9 )(close button|button|按钮) ?([^,\n]*)", BARS[bar]).groups()
    part = {key: value for key, value in (("role", role), ("name", name)) if value}
    code = f"{NOTES}.element({[part] if path or not name else name!r}).click()"
    assert len((await after([HEAD + BARS[bar]], code, safe=True)).questions) == 1
    assert (await after([HEAD + BARS[bar]], code, safe=False)).questions == []


@pytest.mark.parametrize("code", [
    "for n in (6, 7, 14):\n    app.element(n).click()",
    "for name in ('Minimize', 'Back'):\n    app.element(name).click()",
    "app.element([{'role': 'menu item', 'name': 'Close'}]).click()",
    "app.element('Close tab').click()",
    "app.element(9).read()\napp.element(7).click()",
    "text = app.element(9).read()\nfor n in (7, 14):\n    app.element(n).click()",
    "app.element('Address').type_text('a')",
    "for n in range(3):\n    app.element(n).type_text('a')",
    "computer.app('mspaint').element(int(input())).click()",
])
async def test_what_cannot_be_the_button_of_a_window_asks_nothing(code: str) -> None:
    paint = HEAD.replace("Notepad", "mspaint") + "0 window Two\n\t20 document A\n\t\t21 button Close"
    assert on_closing(await after([FULL, paint], f"app = {NOTES}\n{code}", safe=True)) == []


async def test_a_name_that_another_element_has_too_may_be_the_button_of_a_window() -> None:
    tree = FULL + "\n\t\t\t\t\t30 button Close"
    asked = (await after([tree], NOTES + ".element('Close').click()", safe=True)).questions
    assert len(asked) == 1 and "may close" in asked[0]
    assert on_closing(await after([tree], NOTES + ".element(30).click()", safe=True)) == []


async def test_an_element_that_became_another_one_is_no_window_button() -> None:
    changed = CHANGED.format("Back", "Maximize")
    assert on_closing(await after([FULL, changed], NOTES + ".element(9).click()", safe=True)) == []


async def test_a_press_kept_by_an_earlier_step_still_closes() -> None:
    run = await after([FULL], f"press = {NOTES}.element(9).click", safe=True)
    before = len(run.questions)
    assert await run.asked("press()") == 1 and before <= 1
    other = await after([FULL], f"press = {NOTES}.element(7).click", safe=True)
    assert await other.asked("press()") == 0


async def test_a_name_counts_as_the_window_it_is_in() -> None:
    run = run_with(TWO_WINDOWS, safe=False, words="Close Notepad")
    run.step._labels.saw(FULL)  # noqa: SLF001
    assert await went(run, NOTES + ".element('Close').click()") is None
    assert await went(run, NOTES + ".close_window(5)") is not None


# --- an action whose name cannot be told

BAR = NOTES + ".element(0)"
UNTOLD = {
    "joined": f'{BAR}.perform_action("Window." + "Close")',
    "format": f'part = "Close"\n{BAR}.perform_action(f"Window.{{part}}")',
    "looked up": f"bar = {BAR}\nbar.perform_action([a for a in bar.actions if a.endswith('e')][0])",
    "keywords": f"{BAR}.perform_action(**{{'action': 'Window.' + 'Close'}})",
    "list": f"{BAR}.perform_action(*['Window.' + 'Close'])",
    "by a map": f"list(map({BAR}.perform_action, ['Window.' + 'Close']))",
}


@pytest.mark.parametrize("code", UNTOLD.values(), ids=UNTOLD)
async def test_an_action_that_may_close_asks_in_safe_mode_only(code: str) -> None:
    run = run_with(safe=True)
    assert await run.step.asks("Go on", code)
    assert await run.asked(code) == 1 and "may close" in run.questions[0]
    run = run_with(TWO_WINDOWS, safe=False, words="Close Notepad")
    for _ in range(3):
        assert await went(run, code) is None
    assert run.questions == [] and run.step.not_in_front(code) is None


@pytest.mark.parametrize("before, code", [
    ('what = "Window.Close"', f"{BAR}.perform_action(what)"),
    ('what = "Window." + "Close"', f"{BAR}.perform_action(what)"),
    (f"act = {BAR}.perform_action", 'act("Window.Close")'),
    (f'act = {BAR}.perform_action\nwhat = "Window." + "Close"', "act(what)"),
], ids=["name", "name made", "method", "both"])
async def test_what_an_earlier_step_kept_is_known(before: str, code: str) -> None:
    run = run_with(safe=True)
    await run.asked(before)
    asked = len(run.questions)
    assert await run.asked(code) == 1 and "may close" in run.questions[asked]


# --- which of several windows, Normal mode

@pytest.mark.parametrize("words", ["把记事本关掉", "关掉Notepad", "Can you close Notepad?", "关闭记事本", "Close the first one"])
@pytest.mark.parametrize("code", [NOTES + ".close_window(5)", NOTES + ".close_window(window=5)",
                                  NOTES + '.element(0, window=5).perform_action("Window.Close")'])
async def test_a_window_not_used_last_is_looked_at_again_once(words: str, code: str) -> None:
    run = run_with(TWO_WINDOWS, safe=False, words=words)
    said = await went(run, code)
    assert said is not None and "window=2" in said and "2 windows" in said
    assert await went(run, code) is None
    assert run.questions == []


@pytest.mark.parametrize("words", ["Close the Untitled one", "把 Untitled 关掉", "close “Untitled - Notepad”"])
async def test_a_window_named_by_its_title_closes_at_once(words: str) -> None:
    run = run_with(TWO_WINDOWS, safe=False, words=words)
    assert await went(run, NOTES + ".close_window(5)") is None


async def test_the_window_used_last_closes_at_once() -> None:
    run = run_with(TWO_WINDOWS, safe=False, words="把记事本关掉")
    assert await went(run, NOTES + ".close_window(2)") is None


# --- the title in the question

async def test_a_shortcut_names_the_window_in_front() -> None:
    run = run_with(TWO_WINDOWS, safe=True)
    assert await run.asked(WAYS["Alt+F4"]) == 1
    assert "“Shopping - Notepad”" in run.questions[0]


@pytest.mark.parametrize("windows", ["", "app=3 window=7 'Other - Notepad'", "app=3 window=2 <untitled>",
                                     "app=3 window=2 'a bad \\x escape'"])
async def test_a_title_that_cannot_be_read_is_said_to_be_so(windows: str) -> None:
    run = run_with(windows, safe=True)
    assert await run.asked(NOTES + ".close_window(2)") == 1
    assert "title could not be read" in run.questions[0] and "Other" not in run.questions[0]


async def test_a_title_is_shown_on_one_line_and_cut() -> None:
    run = run_with("app=3 window=2 'One\\nTwo\\u202e" + "x" * 500 + "' (foreground app)", safe=True)
    assert await run.asked(NOTES + ".close_window(2)") == 1
    assert "One Two" in run.questions[0] and "\u202e" not in run.questions[0] and "x" * 100 not in run.questions[0]


async def test_private_mode_tells_the_model_no_title() -> None:
    run = run_with(TWO_WINDOWS, safe=False)
    run.step._gate = Gate("act", OneApp("Notepad"), confirm=False)  # noqa: SLF001
    assert await went(run, WAYS["method"]) is None
    assert "Shopping" not in (run.step.not_in_front(WAYS["method"]) or "")


def test_a_shortcut_that_closes_needs_the_window_of_an_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """On the desktop or the taskbar Alt+F4 offers to shut the computer down."""
    asked = []
    monkeypatch.setattr(foreground, "shortcut_window", lambda apps_only=False: asked.append(apps_only))
    for chord in ("Alt+F4", "ctrl+w", "win+r"):
        authorizer._shortcut_window(chord)  # noqa: SLF001
    assert asked == [True, True, False]


@pytest.mark.parametrize("kind, taken", [("CabinetWClass", True), ("Progman", False), ("Shell_TrayWnd", False), ("", False)])
def test_the_desktop_and_the_taskbar_are_no_windows_of_an_app(kind: str, taken: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    monkeypatch.setattr(foreground, "_user32", object)
    monkeypatch.setattr(foreground, "_kernel32", object)
    monkeypatch.setattr(foreground, "_declare_show", lambda *_: None)
    monkeypatch.setattr(foreground.WindowsFront, "identity", lambda _: (17, 2))
    monkeypatch.setattr(foreground.WindowsShow, "_program", lambda *_: "explorer")
    monkeypatch.setattr(foreground, "_class_name", lambda *_: kind)
    assert (foreground.shortcut_window(True) is not None) is taken
    assert foreground.shortcut_window() == ("explorer", "17:2")


async def test_a_button_kept_in_a_name_is_known() -> None:
    for before, code in (("", "bar = {0}.element(9)\nbar.click()"), ("n = 9", "{0}.element(n).click()"),
                         ("bar = {0}.element(9)", "bar.click()")):
        run = run_with(safe=True)
        shown_button(run, BARS["win32, a browser"])
        if before:
            await run.asked(before.format(NOTES))
        assert await run.asked(code.format(NOTES)) == 1
        assert "“Shopping - Notepad”" in run.questions[-1]


async def test_a_method_handed_on_names_every_window_it_may_close() -> None:
    run = run_with(TWO_WINDOWS, safe=True)
    assert await run.asked(f"list(map({NOTES}.close_window, (2, 5)))") == 1
    assert SHOPPING in run.questions[0] and UNTITLED in run.questions[0]


async def test_a_method_handed_on_for_another_app_is_named_beside_a_close() -> None:
    run = run_with(TWO_WINDOWS, safe=True)
    assert await run.asked(f'{NOTES}.close_window(2)\nlist(map(computer.app("Calculator").close_window, ns))') == 1
    assert "Notepad" in run.questions[0] and "Calculator" in run.questions[0]


async def test_a_close_beside_an_action_that_is_not_shown_names_every_window() -> None:
    run = run_with(TWO_WINDOWS, safe=True)
    assert await run.asked(f"{NOTES}.close_window(2)\nfor what in names:\n    {NOTES}.element(4).perform_action(what)") == 1
    assert "may close" in run.questions[0] and SHOPPING in run.questions[0] and UNTITLED in run.questions[0]


async def test_an_action_the_code_shows_is_no_close() -> None:
    run = run_with(safe=True)
    await run.asked(f'bar = {BAR}\nfor what in ("Invoke", "Toggle"):\n    bar.perform_action(what)')
    assert not any("close" in question for question in run.questions)


# --- which windows the question names, however the code says which

SHOPPING, UNTITLED = "“Shopping - Notepad”", "“Untitled - Notepad”"
PICKED = f'x = {NOTES}\nws = computer.list_windows(app_name="Notepad").windows\n'
# How the code says the window, and which of windows 2 and 5 it may then be.
WHICH = {
    "a choice of two": ("n = 2 if ws else 5\nx.close_window(n)", {2, 5}),
    "a choice made in branches": ("if ws:\n    n = 2\nelse:\n    n = 5\nx.close_window(n)", {2, 5}),
    "a choice with what was read": ("x.close_window(ws[0].window_ref if ws else 0)", {2, 5}),
    "read, or a number": ("if False:\n    x.close_window(x.text and 0 or 0)", {2, 5}),
    "read": ("x.close_window(ws[0].window_ref)", {2, 5}),
    "found": ("x.close_window(next(w.window_ref for w in ws))", {2, 5}),
    "worked out": ("x.close_window(1 + 1)", {2, 5}),
    "made of text": ("x.close_window(int('2'))", {2, 5}),
    "a parameter": ("def shut(n):\n    x.close_window(n)\nshut(2)", {2, 5}),
    "each in turn": ("for n in (2, 5):\n    x.close_window(n)", {2, 5}),
    "each that is open": ("for w in ws:\n    x.close_window(w.window_ref)", {2, 5}),
    "one after the other": ("x.close_window(2)\nx.close_window(5)", {2, 5}),
    "handed on beside a close": ("x.close_window(2)\nlist(map(x.close_window, ws))", {2, 5}),
    "a number or nothing": ("n = 5 if ws else None\nx.press_key('alt+f4', window=n)", {2, 5}),
    "an element of either": ("bar = x.element(0, window=2) if ws else x.element(0, window=5)\n"
                             "bar.perform_action('Window.Close')", {2, 5}),
    "an element of no window told": ("x.element(0).perform_action('Window.Close')", {2, 5}),
    "keys at an element": ("x.element(3, window=5).press_key('alt+f4')", {5}),
    "the same either way": ("n = 5 if ws else 5\nx.close_window(n)", {5}),
    "a list of numbers": ("for n in [5]:\n    x.close_window(n)", {5}),
    "a number": ("x.close_window(5)", {5}),
}


@pytest.mark.parametrize("code, may", WHICH.values(), ids=WHICH)
async def test_the_question_names_each_window_that_may_close(code: str, may: set[int]) -> None:
    run = run_with(TWO_WINDOWS, safe=True)
    assert await run.asked(PICKED + code) == 1
    assert {n for n, title in ((2, SHOPPING), (5, UNTITLED)) if title in run.questions[0]} == may
    assert "could not be read" not in run.questions[0]


@pytest.mark.parametrize("code, may", [each for each in WHICH.values() if 2 in each[1]], ids=[n for n in WHICH if 2 in WHICH[n][1]])
async def test_the_only_window_is_named(code: str, may: set[int]) -> None:
    run = run_with(safe=True)
    assert await run.asked(PICKED + code) == 1
    assert SHOPPING in run.questions[0]
    if "5" not in code:
        assert "may close the window " + SHOPPING in run.questions[0]


@pytest.mark.parametrize("code, may", WHICH.values(), ids=WHICH)
async def test_normal_mode_asks_about_no_way_to_say_the_window(code: str, may: set[int]) -> None:
    run = run_with(TWO_WINDOWS, safe=False)
    assert await run.asked(PICKED + code) == 0


async def test_a_window_without_a_title_is_not_left_out() -> None:
    run = run_with(ONE_WINDOW + "\napp=3 window=5 <untitled>", safe=True)
    assert await run.asked(PICKED + WHICH["read"][0]) == 1
    assert SHOPPING in run.questions[0] and "title could not be read" in run.questions[0]


async def test_a_window_list_that_cannot_be_read_is_said_to_be_so() -> None:
    run = run_with("", safe=True)
    assert await run.asked(PICKED + WHICH["read"][0]) == 1
    assert "title could not be read" in run.questions[0]


async def answered_after(run: Run, code: str, windows: str) -> str | None:
    """Allows the close, once the windows have become these while the question was open."""

    async def look(asked: str) -> Reply:
        return await screen(windows if run.questions else TWO_WINDOWS)(asked)

    run.step.reads_with(look)
    return await run.step("Go on", code)


THREE = TWO_WINDOWS + "\napp=3 window=6 'New - Notepad'"


@pytest.mark.parametrize("way, windows, runs", [
    ("read", THREE, False), ("read", ONE_WINDOW, True), ("read", TWO_WINDOWS, True), ("read", "", False),
    ("a number", THREE, True), ("a choice of two", THREE, True)])
async def test_only_a_window_that_the_question_named_is_closed(way: str, windows: str, runs: bool) -> None:
    run = run_with(TWO_WINDOWS, safe=True)
    said = await answered_after(run, PICKED + WHICH[way][0], windows)
    assert (said is None) is runs, said


async def test_the_shortcut_closes_the_window_that_was_named() -> None:
    run = run_with(TWO_WINDOWS, safe=True)
    said = await answered_after(run, WAYS["Alt+F4"], "\n".join(reversed(TWO_WINDOWS.splitlines())))
    assert said is not None and SHOPPING in run.questions[0]


@pytest.mark.parametrize("way, kind, why", [
    ("a choice with what was read", "method:IfExp", "any_window"), ("read", "method:Attribute", "any_window"),
    ("a choice of two", "method:Name", "several_windows"), ("a number", "method:Constant", ""),
    ("an element of no window told", "action:none", "any_window")])
async def test_what_the_run_log_is_told_of_a_close_not_run(way: str, kind: str, why: str) -> None:
    run = run_with(TWO_WINDOWS, safe=True)
    await run.asked(PICKED + WHICH[way][0])
    assert run.step.close_told() == {"ways": kind, "unnamed": why, "why": ""}
    await run.asked("print(1)")
    assert run.step.close_told() is None


# --- the folder that the user named, beside the desktop and the taskbar, which are File Explorer's windows too
EXPLORER = "computer.app('explorer')"
FOLDER = r"app=1 window=4 'D:\\Files\\测试文件夹' (foreground app)"
OTHER = r"app=1 window=6 'D:\\Files\\下载' (foreground app)"
TASKBAR, DESKTOP = "app=1 window=1 <untitled> (foreground app)", "app=1 window=2 'Program Manager' (foreground app)"


@pytest.mark.parametrize("words, windows, number, runs", [
    ("关掉那个窗口", [TASKBAR, FOLDER, DESKTOP], 4, True), ("关掉那个窗口", [DESKTOP, FOLDER], 4, True),  # the only folder
    ("关掉那个窗口", [TASKBAR, OTHER, FOLDER, DESKTOP], 6, True), ("关掉那个窗口", [TASKBAR, OTHER, FOLDER, DESKTOP], 4, False),
    ("把测试文件夹的窗口关掉", [TASKBAR, OTHER, FOLDER, DESKTOP], 4, True),  # by the folder's name, where the title is its path
    ("把测试文件夹的窗口关掉", [FOLDER, FOLDER.replace("4", "8").replace("Files", "Old"), DESKTOP], 8, False),  # two of that name
    ("关掉那个窗口", [TASKBAR, FOLDER, DESKTOP], 2, False), ("关掉那个窗口", [TASKBAR, FOLDER, DESKTOP], 1, False)])
async def test_the_desktop_and_the_taskbar_are_not_the_window_used_last(words, windows, number, runs) -> None:
    run = run_with("\n".join(windows), safe=False, words=words)
    said = await went(run, f"{EXPLORER}.close_window({number})")
    assert (said is None) is runs, said
    if not runs:
        first = next(row for row in windows if row not in (TASKBAR, DESKTOP))
        assert first.split()[1] in said
        assert run.step.close_told(said) == {"ways": "method:Constant", "unnamed": "no_title" if number == 1 else "",
                                             "why": "not_the_latest"}


@pytest.mark.parametrize("app", ["explorer", "File Explorer", "文件资源管理器"])
def test_the_model_is_told_only_of_folders_left_open(app: str) -> None:
    from openskydive_bridge.window_close import ClosedWindows, Target
    desk, folder, other = [(1, ""), (2, "Program Manager")], (4, r"D:\Files\测试文件夹"), (6, r"D:\Files\下载")
    assert ClosedWindows().goes(Target(app, 4), [*desk, folder]) is None  # nothing of it is left
    told = ClosedWindows().goes(Target(app, 4), [*desk, folder, other])
    assert told is not None and "had 2 windows" in told and "1 more" in told


async def test_after_the_folder_is_closed_the_desktop_is_not_closed_too() -> None:
    run = run_with("\n".join([TASKBAR, FOLDER, DESKTOP]), safe=False, words="关掉那个窗口")
    assert await went(run, f"{EXPLORER}.close_window(4)") is None
    run.step.reads_with(screen("\n".join([TASKBAR, DESKTOP])))
    assert await went(run, f"{EXPLORER}.close_window(2)") is not None


async def test_every_window_of_the_file_manager_is_still_not_closed_at_once() -> None:
    run = run_with("\n".join([TASKBAR, FOLDER, DESKTOP]), safe=False, words="关掉那个窗口")
    said = await went(run, "for w in computer.list_windows(app_name='explorer').windows:\n"
                           "    computer.app('explorer').close_window(w.window_ref)")
    assert said is not None and run.step.close_told(said)["why"] == "closes_several"


async def test_the_log_names_why_a_close_was_not_run_and_nothing_else() -> None:
    from openskydive_bridge import authorizer
    from openskydive_bridge.window_close import ONLY_IF_ALL, ONLY_ONE, THE_LATEST, WINDOWS_CHANGED
    told = authorizer.why_not_run
    assert told(ONLY_ONE.format(app="Private", left=" 2 open now.")) == "only_one"
    assert told(ONLY_IF_ALL.format(app="Private")) == "closes_several"
    assert told(THE_LATEST.format(app="Private", count=2, window=7)) == "not_the_latest"
    assert told(WINDOWS_CHANGED) == "windows_changed" and told(authorizer.NOT_RUN["act"]) == "declined"
    assert told(authorizer.STEERED_NOTE) == "steered" and told(authorizer.INTERRUPTED) == "interrupted"
    assert told(authorizer.SHORTCUT_WITHHELD) == "shortcut_withheld" and told("Not run: Private window") == "other"
    names = set(authorizer.NOT_RUN_WHY)
    assert all(name.replace("_", "").isalpha() for name in names) and told(None) == ""
