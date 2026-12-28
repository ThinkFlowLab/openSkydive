"""Numbers on the controls of the window in front: which controls get one, and when the numbers go."""

import asyncio
import json
from collections.abc import Sequence
from dataclasses import replace
from types import SimpleNamespace

import pytest

import openskydive_bridge.session as session_mod
from openskydive_bridge import code_check, instant, numbers_board
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.instant import Target
from openskydive_bridge.numbered import look_lines, number_them, arranged
from openskydive_bridge.numbers_agent import show_numbers
from openskydive_bridge.protocol import Command
from openskydive_bridge.runs_commands import Apps
from openskydive_bridge.scope import EveryApp, OneApp
from tests.numbered_window import AT, Bar, Window
from tests.test_press_by_name import FRONT, TREES, tree

LINES = ("4 button Save", "5 button Save", "6 button", "7 text Hello", "8 text field Name", "9 link More")
BOXES = {4: (110, 120, 80, 24), 5: (210, 120, 80, 24), 6: (310, 120, 24, 24), 7: (110, 160, 80, 24), 8: (110, 200, 80, 24), 9: (110, 240, 80, 24)}
NO_PLACES = 'INSTANT_PLACES {"places": [], "unread": 0}'
SHOWN = "The controls have numbers up to 4. Say or type “click” and a number to press one. Esc takes the numbers away."


@pytest.fixture(autouse=True)
def _on_a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


@pytest.fixture(autouse=True)
def _soon(monkeypatch):
    monkeypatch.setattr(numbers_board, "LOOK_EVERY_S", 0.01)
    monkeypatch.setattr(numbers_board, "DRAWN_WITHIN_S", 0.2)


async def _until(there) -> None:
    async with asyncio.timeout(2):
        while not there():
            await asyncio.sleep(0.005)


@pytest.mark.asyncio
@pytest.mark.parametrize("words, said", (
    ("show numbers", SHOWN), ("Please show me the numbers.", SHOWN), ("Show the numbers", SHOWN),
    ("显示数字", "控件上已显示编号，最大为 4。说或输入“点击”加编号即可按下；按 Esc 可隐藏编号。"), ("请显示编号。", "控件上已显示编号，最大为 4。说或输入“点击”加编号即可按下；按 Esc 可隐藏编号。"),
))
async def test_every_control_that_can_be_pressed_has_a_number_at_its_place(words, said):
    bar = Bar(Window(*LINES, boxes=BOXES))
    assert await bar.says(words) == said
    assert bar.shows == {1: BOXES[4], 2: BOXES[5], 3: BOXES[6], 4: BOXES[9]}
    assert bar.planner.queries == [] and bar.drawn[-1]["seconds"] == 30 and bar.drawn[-1]["outlined"] is False
    assert bar.session._numbers.shown.source == 'Window 0: "Shop", App: "Shop"; computer.app(\'instance:A:1\').read(window=0).'
    await bar.session.close()
    assert bar.shows == {} and bar.desktop.pressed == []
    assert (bar.drawn[-1]["outlined"], bar.drawn[-1]["seconds"], bar.drawn[-1]["id"]) == (False, 0, bar.drawn[0]["id"])


@pytest.mark.asyncio
@pytest.mark.parametrize("words", (
    "show numbers and save", "show numbers in the sheet", "show page numbers", "numbers", "显示数字键盘", "显示行号", "don't show numbers", "show numbers?",
))
async def test_other_words_about_numbers_are_for_the_model(words):
    bar = Bar(Window(*LINES, boxes=BOXES))
    assert await bar.says(words) == "Planner handled it." and len(bar.planner.queries) == 1 and bar.drawn == []
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("words, told", (("hide numbers", "There are no numbers on the screen."), ("隐藏数字", "屏幕上没有编号。"), ("Hide the numbers.", None)))
async def test_they_go_when_asked(words, told):
    bar = Bar(Window(*LINES, boxes=BOXES))
    await bar.says("show numbers")
    said = await bar.says(words)
    assert (told is None or said == told) and bar.shows == {} and bar.planner.queries == []
    assert await bar.says(words) == said
    await bar.session.close()


@pytest.mark.asyncio
async def test_with_the_local_commands_off_the_model_hears_of_hiding_too():
    bar = Bar(Window(*LINES, boxes=BOXES), instant=False)
    assert await bar.says("hide numbers") == "Planner handled it."
    await bar.session.close()


@pytest.mark.asyncio
async def test_they_go_when_another_task_starts_and_nothing_is_said_twice():
    bar = Bar(Window(*LINES, boxes=BOXES))
    await bar.says("show numbers")
    await bar.says("write a poem")
    assert bar.shows == {} and [bool(each["marks"]) for each in bar.drawn] == [True, False]
    await bar.says("write another poem")
    assert len(bar.drawn) == 2
    await bar.session.close()


@pytest.mark.asyncio
async def test_private_mode_takes_them_away():
    bar = Bar(Window(*LINES, boxes=BOXES))
    await bar.says("show numbers")
    await bar.session.handle(Command("private_mode", {"on": True}))
    assert bar.shows == {}
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("front", (
    Target("Shop", 8, "Shop", visible_count=1), Target("Notes", 7, "Shop", visible_count=1), Target("Shop", 7, "Cart", visible_count=1), None,
))
async def test_they_go_when_the_window_is_another_or_shows_something_else(front):
    now = [FRONT]
    bar = Bar(Window(*LINES, boxes=BOXES), front=lambda: now[0])
    await bar.says("show numbers")
    await asyncio.sleep(0.05)
    assert bar.shows
    now[0] = front
    await _until(lambda: not bar.shows)
    await bar.session.close()


@pytest.mark.asyncio
async def test_they_stay_while_openskydives_own_bar_has_the_keyboard():
    now, own = [FRONT], [True]
    bar = Bar(Window(*LINES, boxes=BOXES), front=lambda: now[0], bar_in_front=lambda: own[0])
    await bar.says("show numbers")
    now[0] = None
    await asyncio.sleep(0.05)
    assert bar.shows
    own[0] = False
    await _until(lambda: not bar.shows)
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("place", ((101.0, 100.0, 800.0, 600.0), (100.0, 100.0, 800.0, 500.0), None))
async def test_they_go_when_the_window_moves_or_changes_its_size(place):
    now = [AT]
    bar = Bar(Window(*LINES, boxes=BOXES), place=lambda window: now[0] if window == 7 else pytest.fail("another window"))
    await bar.says("show numbers")
    await asyncio.sleep(0.05)
    assert bar.shows
    now[0] = place
    await _until(lambda: not bar.shows)
    await bar.session.close()


@pytest.mark.asyncio
async def test_they_go_when_the_wheel_turns_after_they_came():
    turned = [60.0]
    bar = Bar(Window(*LINES, boxes=BOXES), wheel=lambda kind: turned[0] if kind == "scroll" else pytest.fail(kind))
    await bar.says("show numbers")
    await asyncio.sleep(0.05)
    assert bar.shows
    bar.session._numbers._clock = lambda: 1000.0
    turned[0] = 0.0
    await bar.says("show numbers")
    await asyncio.sleep(0.05)
    assert bar.shows, "the wheel that turned as they came"
    bar.session._numbers._clock = lambda: 1000.1
    await _until(lambda: not bar.shows)
    await bar.session.close()


@pytest.mark.asyncio
async def test_they_go_after_their_time():
    bar = Bar(Window(*LINES, boxes=BOXES))
    now = [1000.0]
    bar.session._numbers._clock = lambda: now[0]
    await bar.says("show numbers")
    now[0] += numbers_board.STAY_S - 1
    await asyncio.sleep(0.05)
    assert bar.shows
    now[0] += 1
    await _until(lambda: not bar.shows)
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", ("front", "place", "wheel", "bar"))
async def test_they_go_when_it_can_no_longer_be_told_what_is_under_them(broken, caplog):
    fails = [False]

    def told(name, answer):
        def reader(*_: object) -> object:
            if fails[0] and name == broken:
                raise OSError("the display is gone")
            return answer
        return reader

    front = told("front", FRONT)
    bar = Bar(Window(*LINES, boxes=BOXES), front=lambda: None if fails[0] and broken == "bar" else front(), place=told("place", AT),
              wheel=told("wheel", 60.0), bar_in_front=told("bar", True))
    await bar.says("show numbers")
    await asyncio.sleep(0.05)
    assert bar.shows
    fails[0] = True
    await _until(lambda: not bar.shows)
    assert "OSError" in caplog.text and bar.session._numbers.shown is None
    await bar.session.close()


@pytest.mark.asyncio
async def test_the_app_can_take_them_away_and_only_those_it_shows():
    bar = Bar(Window(*LINES, boxes=BOXES))
    await bar.says("show numbers")
    board, asked = bar.session._numbers, bar.drawn[-1]["id"]
    await bar.session.handle(Command("numbers_shown", {"id": "other", "shown": []}))
    await bar.session.handle(Command("numbers_shown", {"id": asked, "shown": [1]}))
    assert board.shown is not None
    await bar.session.handle(Command("numbers_shown", {"id": asked, "shown": []}))
    assert board.shown is None and len(bar.drawn) == 1
    await bar.session.close()
    assert len(bar.drawn) == 1


@pytest.mark.asyncio
async def test_a_number_the_person_cannot_see_is_none():
    bar = Bar(Window(*LINES, boxes=BOXES), unseen=frozenset({1, 4}))
    assert "numbers up to 3" in await bar.says("show numbers")
    assert set(bar.session._numbers.shown.controls) == {2, 3}
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ("not drawn", "no places", "no controls", "elsewhere", "no window", "not in full", "terminal", "gone", "invalid", "private", "off", "no header", "no place"))
async def test_what_cannot_be_shown_is_for_the_model_once(change, monkeypatch):
    lines = ("7 text Hello",) if change == "no controls" else LINES
    boxes = {} if change == "no places" else BOXES
    desktop = Window(*lines, boxes=boxes, space="windows:window" if change == "elsewhere" else "windows:screen")
    desktop.valid = change != "invalid"
    if change == "no header":
        monkeypatch.setattr("tests.numbered_window.tree", lambda *shown: tree(*shown).replace("computer.app(", "app("))
    if change == "no window":
        del desktop.boxes[0]
    if change == "not in full":
        monkeypatch.setattr("tests.numbered_window.tree", lambda *shown: tree(*shown).replace("Tree: full", "Tree: partial"))
    bar = Bar(desktop, draws=change != "not drawn", front=(lambda: None) if change == "gone" else lambda: FRONT, instant=change != "off",
              scope=OneApp("Shop") if change == "private" else EveryApp())
    if change == "no place":
        bar.session._numbers = None
        bar.session.use_numbers(None, None)
    if change == "terminal":
        bar.session._runs_commands = lambda: Apps(commands=frozenset({"shop"}), open=True)
    assert await bar.says("show numbers") == "Planner handled it."
    assert len(bar.planner.queries) == 1 and "show numbers" in bar.planner.queries[0] and bar.shows == {}
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, told", (("dry", "Dry run: Show numbers on the controls (nothing clicked or pressed)."), ("guide", "Show numbers on the controls")))
async def test_other_modes_draw_nothing(mode, told):
    bar = Bar(Window(*LINES, boxes=BOXES))
    assert await bar.says("show numbers", mode=mode) == told and bar.drawn == [] and bar.desktop.codes == []
    await bar.session.close()


@pytest.mark.asyncio
async def test_a_window_that_left_while_it_was_read_gets_no_numbers():
    looks = iter([FRONT, Target("Shop", 8, "Shop", visible_count=1)])
    bar = Bar(Window(*LINES, boxes=BOXES), front=lambda: next(looks))
    assert (await bar.says("show numbers")).startswith("Not run: the target window changed") and bar.drawn == []
    await bar.session.close()


@pytest.mark.asyncio
async def test_stop_while_the_app_draws_takes_them_away():
    bar = Bar(Window(*LINES, boxes=BOXES), draws=False)
    await bar.session.handle(Command("start", {"task": "t", "text": "show numbers", "mode": "act"}))
    await _until(lambda: bar.drawn)
    await bar.session.handle(Command("stop", {"task": "t"}))
    assert bar.shows == {} and bar.session._numbers.shown is None and [bool(each["marks"]) for each in bar.drawn] == [True, False]
    await bar.session.close()


def seen(*lines: str, boxes: dict[int, Sequence[float]], space: str = "macos:screen", window: Sequence[float] = (0, 0, 800, 600), more: str = "", unread: int = 0) -> str:
    rows = [[number, space, *box] for number, box in ({0: window} | boxes).items()]
    return f"{tree(*lines)}{more}INSTANT_PLACES {json.dumps({'places': rows, 'unread': unread})}"


def names(found: str) -> dict[int, tuple[int, str]]:
    return {number: (one.control.number, one.control.name) for number, one in number_them(found)[0].items()}


@pytest.mark.parametrize("box, inside", (
    ((0, 0, 10, 10), True), ((-5, -5, 10, 10), True), ((799, 0, 1, 1), True), ((-6, 0, 10, 10), False), ((0, -6, 10, 10), False), ((794, 0, 10, 10), True), ((795, 0, 10, 10), False),
    ((0, 594, 10, 10), True), ((0, 595, 10, 10), False), ((0, 0, 0, 10), False), ((0, 0, 10, 0), False), ((None, 0, 10, 10), False), ((True, 0, 10, 10), False),
))
def test_only_a_control_whose_middle_is_in_the_window_gets_one(box, inside):
    assert bool(names(seen("4 button Save", boxes={4: box}))) is inside


@pytest.mark.parametrize("line, pressed", (
    ("4 button Save", True), ("4 link Save", True), ("4 tab Save", True), ("4 [ ] checkbox Save", True), ("4 toggle switch Save", True), ("4 radio button Save", True),
    ("4 button (disabled) Save", False), ("4 button Save, Click: unavailable", False), ("4 text Save", False), ("4 text field Save", False),
))
def test_which_controls_can_be_pressed(line, pressed):
    assert bool(names(seen(line, boxes={4: (0, 0, 10, 10)}))) is pressed


def test_a_control_scrolled_out_of_the_page_gets_none():
    boxes = {number: (number * 20, 0, 10, 10) for number in (4, 5, 6, 7)}
    more = "Viewport bounds of element 0 (reported geometry): outside: 5–6; intersect edge: 4, 7\n"
    assert names(seen("4 button A", "5 button B", "6 button C", "7 button D", boxes=boxes, more=more)) == {1: (4, "A"), 2: (7, "D")}


def test_two_controls_in_one_place_get_one_number_and_the_name():
    boxes = {4: (0, 0, 10, 10), 5: (0, 0, 10, 10), 6: (0, 0, 10, 10), 7: (0, 0, 10, 11)}
    assert names(seen("4 link", "5 button Buy", "6 link Buy", "7 button Last", boxes=boxes)) == {1: (5, "Buy"), 2: (7, "Last")}


def test_controls_with_two_names_in_one_place_get_no_number():
    boxes = {4: (0, 0, 10, 10), 5: (0, 0, 10, 10), 6: (0, 0, 10, 10), 7: (20, 0, 10, 10)}
    found = seen("4 link", "5 button Keep", "6 button Delete all", "7 button Last", boxes=boxes)
    assert names(found) == {1: (7, "Last")} and number_them(found)[1] == 3


@pytest.mark.parametrize("many, left", ((99, 0), (100, 1), (140, 41)))
def test_the_controls_after_the_most_get_none(many, left):
    boxes = {number: (number, 0, 10, 10) for number in range(1, many + 1)}
    found, rest = number_them(seen(*(f"{number} button B{number}" for number in boxes), boxes=boxes))
    assert (list(found), rest) == (list(range(1, 100)), left)


@pytest.mark.parametrize("printed", ("tree\nCaptured details (same observation):\n4 native element\nINSTANT_PLACES {}\nend", "INSTANT_PLACES {}\ntree\nend"))
def test_the_places_come_after_the_tree_whichever_the_driver_shows_first(printed):
    assert [line for line in arranged(printed).splitlines() if line] == ["tree", "end", "INSTANT_PLACES {}"]


def test_the_controls_there_was_no_time_for_are_counted_too():
    assert number_them(seen("4 button A", boxes={4: (0, 0, 10, 10)}, unread=7))[1] == 7


def test_a_slow_driver_is_asked_for_a_while_only(monkeypatch):
    now, asked, printed = [0.0], [], []

    def read_details(*, element: int, length: int) -> SimpleNamespace:
        asked.append(element)
        now[0] += 0.75
        return SimpleNamespace(text="")

    monkeypatch.setattr("time.perf_counter", lambda: now[0])
    app = SimpleNamespace(read=lambda **options: SimpleNamespace(text=tree(*(f"{number} button B" for number in range(4, 9))), read_details=read_details))
    exec("\n".join(look_lines("app", "0", None)), {"app": app, "ComputerUseError": LookupError, "print": printed.append})
    assert asked == [0, 4, 5] and json.loads(printed[-1].removeprefix("INSTANT_PLACES ")) == {"places": [], "unread": 3}


@pytest.mark.asyncio
async def test_the_person_hears_how_many_got_none():
    boxes = {number: (100 + number, 100, 10, 10) for number in range(1, 121)}
    bar = Bar(Window(*(f"{number} button B{number}" for number in boxes), boxes=boxes))
    assert (await bar.says("show numbers")).startswith("The first 99 controls have a number, and 21 more have none.")
    assert (await bar.says("显示数字")).startswith("前 99 个控件已显示编号，另有 21 个没有。") and len(bar.shows) == 99
    await bar.session.close()


@pytest.mark.parametrize("found", ("", f"{NO_PLACES}\n", f"{NO_PLACES}\n{NO_PLACES}\n"))
def test_without_one_list_of_places_there_are_no_numbers(found):
    assert number_them(tree("4 button Save") + found) == ({}, 0)


@pytest.mark.parametrize("system", sorted(TREES))
def test_the_places_of_a_real_browser_are_asked_for_by_the_controls_it_shows(system):
    asked: list[int] = []
    window = Window(boxes={})
    window._lines = ()
    shown = TREES[system]

    class Seen:
        text = shown

        def read_details(self, *, element: int, length: int):
            asked.append(element)
            raise LookupError

    class App:
        def read(self, **options):
            return Seen()

    printed: list[str] = []
    exec("\n".join(look_lines("app", "0", None)), {"app": App(), "ComputerUseError": LookupError, "print": printed.append})
    wanted = {control.number for control in number_controls(shown) if control.enabled}
    assert 0 in asked and wanted <= set(asked) and printed == [NO_PLACES] and asked == sorted(set(asked))


def number_controls(shown: str):
    from openskydive_bridge.controls import PRESSED, controls

    return [control for control in controls(shown) if control.kind in PRESSED]


@pytest.mark.parametrize("platform", ("darwin", "win32", "linux"))
def test_the_look_only_reads(platform):
    target = replace(FRONT, program="shop")
    intent = instant.intent_of(show_numbers(None), "show numbers")
    code = instant.build_step(intent, target=target, scope=EveryApp(), platform=platform).code
    assert "read_details" in code and code_check.check(code) is None and not takes_over_input(code) and not keys_to_front(code)
