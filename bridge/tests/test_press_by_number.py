"""Pressing a control by the number on it: which control that is, when it is asked about, and that a number that is gone presses nothing."""

import asyncio
import json

import pytest

import openskydive_bridge.session as session_mod
from openskydive_bridge import numbers_board
from openskydive_bridge.commands.numbers import clicked
from openskydive_bridge.instant import Target
from openskydive_bridge.protocol import Command
from openskydive_bridge.runs_commands import Apps
from tests.numbered_window import AT, Bar, Window
from tests.test_press_by_name import FRONT, HEAD

LINES = ("4 button Save", "5 button Save", "6 button", "7 button Delete draft", "8 [ ] checkbox Gift")
BOXES = {4: (110, 120, 80, 24), 5: (210, 120, 80, 24), 6: (310, 120, 24, 24), 7: (110, 160, 80, 24), 8: (110, 200, 80, 24)}
GONE_ZH = "未执行：编号 2 所在的控件已不在原处，或现在不能按下。请再说一次“显示数字”。"
GONE = "Not run: the control with number 2 is no longer there, or cannot be pressed now. Say “show numbers” again."


@pytest.fixture(autouse=True)
def _on_a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")
    monkeypatch.setattr(numbers_board, "LOOK_EVERY_S", 0.01)
    monkeypatch.setattr(numbers_board, "DRAWN_WITHIN_S", 0.2)


async def numbered(**given) -> Bar:
    bar = Bar(Window(*LINES, boxes=BOXES), **given)
    await bar.says("show numbers")
    assert set(bar.shows) == {1, 2, 3, 4, 5}
    return bar


@pytest.mark.parametrize("words, number", (
    ("click 14", 14), ("click on 1", 1), ("click number 7", 7), ("click on number 99", 99), ("点击14", 14), ("点击 14", 14), ("单击3", 3), ("点一下3号", 3),
    ("14", None), ("click 0", None), ("click 100", None), ("click 014", None), ("press 14", None), ("tap 5", None), ("click 14 times", None),
    ("click fourteen", None), ("click 14 and 15", None), ("triple-click 14", None), ("点击14次", None), ("点击", None), ("14号", None), ("点5", None),
))
def test_the_words_that_name_a_number(words, number):
    heard = clicked(words)
    assert (None if heard is None else (heard[0].step, heard[1])) == (None if number is None else ("press", number))


@pytest.mark.asyncio
@pytest.mark.parametrize("words, number, said", (
    ("click 1", 4, "Pressed “Save”."), ("click 2", 5, "Pressed “Save”."), ("Please click number 2.", 5, "Pressed “Save”."), ("点击2", 5, "已按下“Save”。"),
))
async def test_each_of_two_controls_with_one_name_is_pressed_by_its_number(words, number, said):
    bar = await numbered()
    assert await bar.says(words) == said
    assert bar.desktop.pressed == [number] and bar.planner.queries == []
    assert not [event for event in bar.events if event.type == "confirm"] and bar.shows == {}
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("allow, said, pressed", ((True, "Pressed “Delete draft”.", [7]), (False, "Skipped: Press “Delete draft”.", [])))
async def test_the_question_about_a_risky_control_has_its_name_and_not_its_number(allow, said, pressed):
    bar = await numbered()
    assert await bar.says("click 4", allow=allow) == said and bar.desktop.pressed == pressed
    assert [event.fields["question"] for event in bar.events if event.type == "confirm"] == ["Press “Delete draft”?"]
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("words, allow, asked, said, pressed", (
    ("click 3", True, "Press “control 3, which has no name”?", "Pressed “control 3, which has no name”.", [6]),
    ("click 3", False, "Press “control 3, which has no name”?", "Skipped: Press “control 3, which has no name”.", []),
    ("点击3", True, "按下“没有名称的控件 3”?", "已按下“没有名称的控件 3”。", [6]),
))
async def test_a_control_without_a_name_is_asked_about_and_shown(words, allow, asked, said, pressed):
    bar = await numbered()
    await bar.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    async with asyncio.timeout(2):
        while not (questions := [event.fields for event in bar.events if event.type == "confirm"]):
            await asyncio.sleep(0.005)
    assert bar.shows == {3: BOXES[6]} and bar.drawn[-1]["outlined"] is True and bar.drawn[-1]["seconds"] == 300 and bar.desktop.pressed == []
    assert questions[0]["question"] == asked
    await bar.session.handle(Command("answer", {"id": questions[0]["id"], "allow": allow}))
    async with asyncio.timeout(2):
        while bar.events[-1].type != "done":
            await asyncio.sleep(0.005)
    assert bar.events[-1].fields["summary"] == said and bar.desktop.pressed == pressed and bar.shows == {}
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("now, box", (
    (("4 button Save", "5 button Delete"), (210, 120, 80, 24)), (("4 button Save",), (210, 120, 80, 24)), (("5 link Save",), (210, 120, 80, 24)),
    (("5 button (disabled) Save",), (210, 120, 80, 24)), (("5 button Save",), (210, 123, 80, 24)), (("5 button Save",), (207, 120, 80, 24)),
    (("5 button Save",), (210, 120, 83, 24)), (("5 button Save",), (210, 120, 80, 27)), (("5 button Save",), None),
))
async def test_a_number_whose_control_is_not_the_same_presses_nothing(now, box):
    bar = await numbered()
    bar.desktop._lines = now
    bar.desktop.boxes = {number: place for number, place in (bar.desktop.boxes | {5: box}).items() if place is not None}
    assert await bar.says("click 2") == GONE and bar.desktop.pressed == [] and bar.planner.queries == [] and bar.shows == {}
    await bar.session.close()


@pytest.mark.asyncio
async def test_a_place_may_differ_by_what_a_system_rounds():
    bar = await numbered()
    bar.desktop.boxes[5] = (212, 118, 82, 22)
    assert await bar.says("click 2") == "Pressed “Save”." and bar.desktop.pressed == [5]
    await bar.session.close()


@pytest.mark.asyncio
async def test_a_driver_that_began_anew_gives_its_numbers_to_other_controls():
    bar = await numbered()
    bar.desktop.app = "instance:B:2"
    assert await bar.says("点击2") == "未执行：编号 2 所在的控件已不在原处，或现在不能按下。请再说一次“显示数字”。" and bar.desktop.pressed == []
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("front", (None, Target("Shop", 7, "Shop", small_window=9), Target("Shop", 8, "Shop", visible_count=1)))
async def test_a_window_that_is_not_there_to_press_in_is_not_left_to_the_model(front, monkeypatch):
    monkeypatch.setattr(numbers_board, "LOOK_EVERY_S", 5)
    now = [FRONT]
    bar = await numbered(front=lambda: now[0])
    now[0] = front
    if front is not None and front.window == 8:
        bar.desktop.app = "instance:A:8"
    assert await bar.says("click 2") == GONE and bar.desktop.pressed == [] and bar.planner.queries == []
    await bar.session.close()


@pytest.mark.asyncio
async def test_a_control_that_moves_while_the_question_is_open_is_not_pressed():
    bar = await numbered()
    looks = len(bar.desktop.codes)
    answer = bar.desktop._answer

    def moves(code: str) -> str:
        if len(bar.desktop.codes) > looks + 1:
            bar.desktop.boxes[6] = (310, 140, 24, 24)
        return answer(code)

    bar.desktop._answer = moves
    assert await bar.says("click 3", allow=True) == "Not run: “control 3, which has no name” changed before it was pressed." and bar.desktop.pressed == []
    await bar.session.close()


@pytest.mark.asyncio
async def test_the_frame_goes_before_the_press_and_with_the_window():
    bar = await numbered()
    call, shown = bar.desktop.call, []

    async def seen(title: str, code: str):
        shown.append((".click(" in code, dict(bar.shows)))
        return await call(title, code)

    bar.desktop.call = seen
    await bar.says("click 1")
    assert shown == [(False, {1: BOXES[4]}), (False, {}), (True, {})]
    await bar.session.close()


@pytest.mark.asyncio
async def test_the_frame_goes_when_the_window_moves_while_the_question_is_open():
    now = [AT]
    bar = await numbered(place=lambda window: now[0])
    await bar.session.handle(Command("start", {"task": "t", "text": "click 3", "mode": "act"}))
    async with asyncio.timeout(2):
        while not [event for event in bar.events if event.type == "confirm"]:
            await asyncio.sleep(0.005)
        assert bar.shows
        now[0] = (0.0, 0.0, 800.0, 600.0)
        while bar.shows:
            await asyncio.sleep(0.005)
    await bar.session.handle(Command("stop", {"task": "t"}))
    assert bar.desktop.pressed == []
    await bar.session.close()


def two(**given) -> Bar:
    """A window with a button that is called 2, as a page of results has."""
    return Bar(Window("4 button Save", "5 button 2", boxes={4: BOXES[4], 5: BOXES[5]}), **given)


async def gone(bar: Bar) -> None:
    async with asyncio.timeout(2):
        while bar.shows:
            await asyncio.sleep(0.005)


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ("title", "time", "esc", "used"))
async def test_a_number_that_went_just_now_does_not_press_a_button_with_that_name(why):
    now, clock = [FRONT], [1000.0]
    bar = two(front=lambda: now[0])
    bar.session._numbers._clock = lambda: clock[0]
    await bar.says("show numbers")
    if why == "title":
        now[0] = Target("Shop", 7, "Shop (1)", visible_count=1)
    elif why == "time":
        clock[0] += numbers_board.STAY_S
    elif why == "esc":
        await bar.session.handle(Command("numbers_shown", {"id": bar.drawn[-1]["id"], "shown": []}))
        assert bar.session._numbers.shown is None
    if why == "used":
        await bar.says("click 1")
    elif why != "esc":
        await gone(bar)
    pressed = list(bar.desktop.pressed)
    clock[0] += numbers_board.LATELY_S - 0.1
    assert await bar.says("click 2") == GONE and await bar.says("点击2") == GONE_ZH
    assert await bar.says("double-click 2") == GONE and await bar.says("右击2") == GONE_ZH
    ended = sum(event.type in ("done", "failed") for event in bar.events)
    await asyncio.sleep(0.2)
    assert sum(event.type in ("done", "failed") for event in bar.events) == ended, "one answer and nothing after it"
    assert bar.desktop.pressed == pressed and bar.planner.queries == []
    clock[0] += 0.1
    await bar.says("click 2")
    assert bar.desktop.pressed == [*pressed, 5]
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ("hide numbers", "隐藏数字"))
async def test_after_hiding_them_a_number_is_a_name_at_once(words):
    bar = two()
    await bar.says("show numbers")
    await bar.says(words)
    await bar.says("click 2")
    assert bar.desktop.pressed == [5]
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ("hide numbers", "隐藏数字"))
async def test_hide_numbers_is_about_the_app_of_that_name_only_when_no_number_shows(words):
    hidden: list[str] = []

    def resolve(name: str):
        def hide(allowed) -> bool:
            hidden.append(name)
            return allowed()
        return hide

    bar = two()
    bar.session.use_hide(resolve)
    await bar.says("show numbers")
    await bar.says(words)
    assert not bar.shows and hidden == []
    await bar.says(words)
    assert len(hidden) == 1
    await bar.session.close()


@pytest.mark.asyncio
async def test_a_number_that_did_not_show_is_a_name_at_once():
    bar = Bar(Window("4 button Save", "5 button 7", boxes={4: BOXES[4]}))
    await bar.says("show numbers")
    await bar.says("click 7")
    assert bar.desktop.pressed == [5]
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("allow, pressed", ((True, [6]), (False, [])))
async def test_a_control_without_a_name_is_asked_about_in_normal_mode_too(allow, pressed):
    bar = await numbered(confirm=False)
    await bar.says("click 3", allow=allow)
    assert bar.desktop.pressed == pressed
    assert [event.fields["question"] for event in bar.events if event.type == "confirm"] == ["Press “control 3, which has no name”?"]
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("name, step, asked", (("Empty Trash", "deletes_for_good", True), ("Save", "no", False)))
async def test_a_press_is_judged_by_its_control_and_not_by_the_words_that_name_a_number(name, step, asked):
    heard: list[str] = []

    async def judge(question: str) -> str:
        heard.append(question)
        return json.dumps({"step": step, "charged": "", "payee": ""}) if "next step" in question else '{"answer": "never", "amount": "", "payee": ""}'

    bar = Bar(Window(f"4 button {name}", boxes={4: BOXES[4]}, app="Shop"), confirm=False, judge=judge)
    await bar.says("show numbers")
    await bar.says("click 1", allow=True if asked else None)
    assert len(heard) == 1 and f"button {name}" in heard[0] and "The user said: click 1" in heard[0]
    assert bar.desktop.pressed == [4] and any(event.type == "confirm" for event in bar.events) is asked
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ("click 14", "点击14"))
async def test_without_numbers_it_means_a_control_with_that_name(words):
    bar = Bar(Window("4 button 14", boxes={4: (110, 120, 80, 24)}))
    await bar.says(words)
    assert bar.desktop.pressed == [4] and bar.planner.queries == []
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ("click 14", "14"))
async def test_a_number_that_is_not_shown_is_no_number(words):
    bar = await numbered()
    assert await bar.says(words) == "Planner handled it." and bar.desktop.pressed == [] and bar.shows == {}
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, said", (("dry", "Dry run: Press “Save” (nothing clicked or pressed)."), ("guide", "Press “Save”")))
async def test_other_modes_press_nothing(mode, said):
    bar = await numbered()
    assert await bar.says("click 2", mode=mode) == said and bar.desktop.pressed == [] and not bar.drawn[-1]["outlined"]
    await bar.session.close()


@pytest.mark.asyncio
async def test_asking_before_everything_asks_here_too():
    bar = await numbered(confirm_all=True)
    await bar.says("click 1", allow=False)
    assert bar.desktop.pressed == [] and [event.fields["question"] for event in bar.events if event.type == "confirm"] == ["Press “Save”?"]
    await bar.session.close()


@pytest.mark.asyncio
async def test_an_app_that_became_a_terminal_gets_no_press():
    bar = await numbered()
    bar.session._runs_commands = lambda: Apps(commands=frozenset({"shop"}), open=True)
    assert await bar.says("click 2") == GONE and bar.desktop.pressed == []
    await bar.session.close()


@pytest.mark.asyncio
async def test_a_press_the_driver_did_not_send_is_told_and_one_it_may_have_sent_too():
    for error, told in (("ComputerUseError: click: hit_mismatch.\nEffect: none", GONE),
                        ("ComputerUseError: click: lost.\nEffect: possible", "openSkydive cannot tell whether it pressed “Save”. Look at the app before you try again.")):
        bar = await numbered()
        call = bar.desktop.call

        async def fails(title: str, code: str):
            return {"content": [{"type": "text", "text": error}], "isError": True} if ".click(" in code else await call(title, code)

        bar.desktop.call = fails
        assert await bar.says("click 2") == told and bar.planner.queries == [] and bar.shows == {}
        await bar.session.close()


@pytest.mark.asyncio
async def test_a_control_without_a_name_is_told_of_when_its_press_is_unsure():
    bar = await numbered()
    call = bar.desktop.call

    async def lost(title: str, code: str):
        return {"content": [{"type": "text", "text": "ComputerUseError: lost.\nEffect: possible"}], "isError": True} if ".click(" in code else await call(title, code)

    bar.desktop.call = lost
    assert await bar.says("click 3", allow=True) == (
        "openSkydive cannot tell whether it pressed “control 3, which has no name”. Look at the app before you try again.")
    await bar.session.close()


@pytest.mark.asyncio
async def test_a_terminal_that_opens_while_the_question_is_open_gets_no_press():
    bar = await numbered()
    looks = len(bar.desktop.codes)
    bar.session._runs_commands = lambda: Apps(commands=frozenset({"shop"}), open=True) if len(bar.desktop.codes) > looks + 1 else Apps(others=frozenset({"shop"}))
    assert await bar.says("click 3", allow=True) == "Not run: “control 3, which has no name” changed before it was pressed." and bar.desktop.pressed == []
    await bar.session.close()


@pytest.mark.asyncio
async def test_only_the_window_and_that_control_are_looked_at_again():
    bar = await numbered()
    bar.desktop.asked.clear()
    await bar.says("click 2")
    assert bar.desktop.asked == [0, 5, 0, 5] and HEAD.startswith("Window 0")
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("words, option, said", (
    ("double-click 2", "ClickOption(count=2)", "Double-clicked “Save”."), ("double click on number 2", "ClickOption(count=2)", "Double-clicked “Save”."),
    ("双击2", "ClickOption(count=2)", "已双击“Save”。"), ("right-click 2", 'ClickOption(button="right")', "Right-clicked “Save”."),
    ("右击2号", 'ClickOption(button="right")', "已右键点击“Save”。"), ("右键点击2", 'ClickOption(button="right")', "已右键点击“Save”。"),
))
async def test_a_double_and_a_right_click_go_to_the_control_with_the_number(words, option, said):
    bar = await numbered()
    assert await bar.says(words) == said and bar.desktop.pressed == [5] and bar.planner.queries == []
    assert f".element(5).click({option}" in bar.desktop.codes[-1]
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("words, asked", (("double-click 4", "Double-click “Delete draft”?"), ("right-click 3", "Right-click “control 3, which has no name”?")))
async def test_they_ask_first_as_a_click_does(words, asked):
    bar = await numbered()
    await bar.says(words, allow=False)
    assert bar.desktop.pressed == [] and [event.fields["question"] for event in bar.events if event.type == "confirm"] == [asked]
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ("double-click 2", "右击2"))
async def test_they_need_a_number_that_shows(words):
    bar = Bar(Window("4 button 2", boxes={4: (110, 120, 80, 24)}))
    assert await bar.says(words) == "Planner handled it." and bar.desktop.pressed == []
    await bar.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("line, words, press", (
    ("4 link News, Secondary Actions: jump", "click 1", 'perform_action("jump")'), ("4 link News, Secondary Actions: jump", "right-click 1", "click(ClickOption("),
    ("4 [ ] checkbox Gift", "double-click 1", "click(ClickOption("),
    ("4 [ ] checkbox Gift", "click 1", 'perform_action("AXPress")'), ("4 button Save", "click 1", "click("),
))
async def test_an_action_of_a_links_own_is_for_a_plain_click(line, words, press, monkeypatch):
    monkeypatch.setattr("openskydive_bridge.aimed_agent.sys.platform", "darwin")
    bar = Bar(Window(line, boxes={4: (110, 120, 80, 24)}))
    await bar.says("show numbers")
    await bar.says(words)
    assert f".element(4).{press}" in bar.desktop.codes[-1]
    await bar.session.close()
