"""The macOS result check after the person changed the task while it ran. No desktop, no model."""
import asyncio
import sys

import pytest

from .test_session import Overlay, SteerableScript

FORM = 'Window 0, App: "Form".\nTree: full\n'
BUTTONS = "\t12 button 保存 | 13 button 提交 | 14 button 发送 | 18 button 覆盖\n"
CLICKS = {"save": 12, "submit": 13, "send": 14, "overwrite": 18, "replace": 19}
GATE = "Press it?"  # the gate's own question about a button that sends or submits: the check's names the action
# Steps that store a click and use it later, in the same worker.
APP = 'app = computer.app("Form")\n'
STORED = {"keep_send": APP + "press = app.element(14).click", "define_send": APP + "def press():\n    app.element(14).click()",
          "keep_long": APP + "press = app.element(14).click".ljust(15_900), "press": "press()", "press_and_save": "press()\napp.element(12).click()", "press_long": "press()".ljust(15_900),
          "keep_close": APP + "press = app.element(3).click", "close": APP + "app.element(3).click()", "forget": "press = 5", "look": APP + "print(app.read().text)"}


@pytest.fixture(autouse=True)
def on_a_mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("HOME", "/Users/kai")


async def run(request, changes, *trees, click="", before="", whole=None, allow=True, between=""):
    """A task that is changed while it runs: ``before`` and the clicks ``between`` come first, ``trees`` after the changes."""
    started, ready, notes = asyncio.Event(), asyncio.Event(), []

    async def script(emit, authorize):
        def read(tree):
            emit("tool_result", {"name": "computer_use", "result": {"content": [{"text": tree}]}})

        async def press(actions):
            for action in actions.split():
                notes.append(await authorize("Press it", STORED.get(action) or f"app.element({CLICKS[action]}).click()"))

        if before:
            read(before)
        await press(between)
        started.set()
        await ready.wait()
        for tree in trees:
            read(tree)
        await press(click)
        return "ok"

    overlay, answered = Overlay(SteerableScript(script), confirm=True), 0

    async def answer_until(done):
        nonlocal answered
        while not done():
            cards = overlay.of("confirm")
            if len(cards) > answered:
                await overlay.send("answer", task="t", id=cards[answered].fields["id"],
                                   allow=cards[answered].fields["question"] == GATE or allow)
                answered += 1
            await asyncio.sleep(0.002)

    try:
        async with asyncio.timeout(3):
            await overlay.send("start", task="t", text=request, mode="act")
            await answer_until(started.is_set)
            if whole:
                overlay.session._ends_sentence = lambda command: command.text == whole
            for change in [*changes, *([whole] if whole else [])]:
                await overlay.send("follow_up", task="t", text=change, steer=True)
            ready.set()
            await answer_until(overlay.session._worker.done)
        return overlay.events[-1].type, notes, [
            card.fields["question"] for card in overlay.of("confirm") if card.fields["question"] != GATE]
    finally:
        await overlay.session.close()


@pytest.mark.parametrize("request_text,changes,action", [
    ("给小王发送消息：明天30个人", ["不是30，改成20"], "send"), ("Send Bob a mail that says 30 people", ["replace 30 with 20"], "send"),
    ("修改备注并保存", ["把标题也改成“周会”"], "save"), ("Fill in the form and submit it", ["type Kai as the name"], "submit"),
    ("给小王发送消息：明天30个人", ["先别发，把30改成20"], "send"), ("修改备注并保存", ["先别存，把标题改成周会"], "save"),
    ("Edit the note and save it", ["hold on, let me look first, replace 30 with 20"], "save"), ("Order a ticket", ["type Kai as the name"], "submit"),
    ("给小王发送消息：明天30个人", ["不是30，改成20", "快一点"], "send"),
])
async def test_a_change_with_an_edit_asks_before_an_action_it_does_not_name(request_text, changes, action):
    ended, notes, cards = await run(request_text, changes, FORM + BUTTONS, click=action)
    assert ended != "failed" and notes == [None] and len(cards) == 1


@pytest.mark.parametrize("request_text,changes,action", [
    ("给小王发送消息", ["快一点"], "send"), ("修改备注并保存", ["a bit faster please"], "save"), ("打开表单", ["快一点"], "save"),
    ("修改备注并保存", ["不要提交"], "save"), ("Send Bob a mail", ["send it now"], "send"),
])
async def test_other_words_leave_what_the_request_allows(request_text, changes, action):
    ended, notes, cards = await run(request_text, changes, FORM + BUTTONS, click=action)
    assert ended != "failed" and notes == [None] and not cards


@pytest.mark.parametrize("request_text,changes,action", [
    ('Change City to "Berlin", do not save', ["a bit faster please"], "save"), ("Edit the draft to Bob, do not send it", ["make the title shorter"], "send"),
    ("Edit the draft, do not send it", ["replace 30 with 20"], "send"), ("修改备注，不要提交", ["快一点", "标题短一点"], "submit"),
    ("修改备注并保存", ["不要保存"], "save"), ("给小王发送消息", ["别发送", "语气客气一点"], "send"), ("打开邮件", ["不要发送", "快一点"], "send"),
    ("修改备注，不要保存", ["可以保存了", "还是不要保存"], "save"), ("Edit the draft, do not send or save it", ["send it"], "save"),
    ("Edit the note", ["save it but don't send it"], "send"), ("修改备注", ["保存但不要发送"], "send"),
])
async def test_an_action_stays_forbidden_until_a_change_names_it(request_text, changes, action):
    ended, notes, cards = await run(request_text, changes, FORM + BUTTONS, click=action)
    assert ended == "failed" and "Not run" in notes[0] and not cards


@pytest.mark.parametrize("request_text,changes,action", [
    ("修改备注，不要保存", ["现在保存"], "save"), ("修改备注，不要保存", ["保存但不要发送"], "save"), ("修改备注，不要保存", ["没问题保存吧"], "save"),
    ("修改备注，不要保存", ["别忘了保存"], "save"), ("Edit the note, do not save it", ["save it but don't send it"], "save"),
    ("Edit the note, do not save it", ["let me read it before you save it"], "save"), ("Edit the draft, do not send it", ["ask me before you send it"], "send"),
    ("修改备注，不要发送", ["等我确认后再发送"], "send"), ("修改备注，不要发送", ["我自己发送"], "send"), ("Edit the note, do not save it", ["dont save it"], "save"),
    ("Edit the draft, do not send it", ["can you send it now?"], "send"), ("修改备注，不要发送", ["可以发送了"], "send"),
    ("Edit the draft, do not send it", ["Did you send it?"], "send"), ("修改备注，不要发送", ["发送了吗？"], "send"),
    ("Edit the note, do not save it", ["why did you not save?"], "save"), ("Edit the note, do not save it", ["save it", "a bit faster please"], "save"),
    ("Edit the note, do not save it", ["I told you not to save it", "replace 30 with 20"], "save"),
])
async def test_a_change_that_names_a_forbidden_action_makes_it_a_question(request_text, changes, action):
    ended, notes, cards = await run(request_text, changes, FORM + BUTTONS, click=action)
    assert ended != "failed" and notes == [None] and len(cards) == 1


@pytest.mark.parametrize("request_text,changes,action", [
    ("Edit the note", ["now save it"], "save"), ("修改备注", ["现在保存"], "save"), ("修改备注", ["现在保存", "快一点"], "save"),
    ("Edit the draft to Bob", ["send it", "do not save"], "send"), ("Send Bob a mail that says 30 people", ["replace 30 with 20", "send it"], "send"),
])
async def test_an_unnamed_action_runs_once_a_change_names_it(request_text, changes, action):
    ended, notes, cards = await run(request_text, changes, FORM + BUTTONS, click=action)
    assert ended != "failed" and notes == [None] and not cards


@pytest.mark.parametrize("request_text,changes,action", [
    ("Edit the note, do not save it", ["save it", "save it"], "save"), ("修改备注，不要保存", ["现在保存", "快一点", "保存吧"], "save"),
    ("Edit the note", ["do not save it", "now save it", "now save it"], "save"), ("Edit the note", ["now save it", "replace 30 with 20"], "save"),
])
async def test_an_action_that_was_once_forbidden_or_is_left_out_of_a_later_edit_still_asks(request_text, changes, action):
    ended, notes, cards = await run(request_text, changes, FORM + BUTTONS, click=action)
    assert ended != "failed" and notes == [None] and len(cards) == 1


async def test_a_skipped_action_runs_once_the_person_names_it():
    first = {"before": FORM + BUTTONS, "between": "save", "click": "save", "allow": False}
    ended, notes, cards = await run("修改备注", ["快一点"], **first)
    assert ended != "failed" and "said no to save" in notes[1] and len(cards) == 1
    ended, notes, cards = await run("修改备注", ["现在保存"], **first)
    assert ended != "failed" and notes[1] is None and len(cards) == 1


async def test_a_blocked_action_fails_the_task_only_while_it_is_forbidden():
    first = {"before": FORM + BUTTONS, "between": "save"}
    assert (await run("修改备注，不要保存", ["快一点"], **first))[0] == "failed"
    assert (await run("修改备注，不要保存", ["现在保存"], **first))[0] != "failed"


async def test_overwriting_for_a_requested_save_still_asks_after_a_change():
    for change in ("快一点", "把标题也改成“周会”", "不要提交", "不要保存"):
        assert len((await run("修改备注并保存", [change], FORM + BUTTONS, click="overwrite"))[2]) == 1
    ended, _, cards = await run("修改备注并保存", ["不要覆盖"], FORM + BUTTONS, click="overwrite")
    assert ended == "failed" and not cards


@pytest.mark.parametrize("request_text,change,question", [
    ("修改备注", "a bit faster please", "覆盖已有内容?"), ("Edit the note", "快一点", "覆盖已有内容?"), ("Edit the note", "faster", "Overwrite existing content?"),
])
async def test_an_unnamed_overwrite_still_asks_after_a_change_in_the_persons_language(request_text, change, question):
    assert (await run(request_text, [change], FORM + BUTTONS, click="overwrite"))[2] == [question]


async def test_a_save_that_a_change_forbids_makes_replace_no_overwrite():
    tree = FORM + BUTTONS + "\t19 button Replace\n"
    ended, notes, cards = await run("Edit the note and save it", ["do not save it"], tree, click="replace")
    assert ended != "failed" and notes == [None] and not cards
    assert len((await run("Edit the note and save it", ["a bit faster please"], tree, click="replace"))[2]) == 1


async def test_a_forbidden_button_seen_before_the_change_is_still_known():
    ended, notes, _ = await run("Edit the draft, do not send it", ["faster"], click="send", before=FORM + BUTTONS)
    assert ended == "failed" and "Not run" in notes[0]


@pytest.mark.parametrize("keep", ["keep_send", "define_send"])
async def test_a_click_stored_before_a_change_is_judged_by_the_words_since(keep):
    first = {"before": FORM + BUTTONS, "between": keep, "click": "press"}
    ended, notes, cards = await run("Edit the draft and send it", ["do not send it"], **first)
    assert ended == "failed" and notes[0] is None and "send" in notes[1] and not cards
    ended, notes, cards = await run("Send Bob a mail", ["不是30，改成20"], **first)
    assert ended != "failed" and notes == [None, None] and len(cards) == 1
    ended, notes, cards = await run("Edit the draft and send it", ["a bit faster please"], **first)
    assert ended != "failed" and notes == [None, None] and not cards


async def test_a_long_step_does_not_hide_a_stored_click():
    ended, notes, _ = await run("Edit the draft and send it", ["do not send it"], before=FORM + BUTTONS, between="keep_long", click="press_long")
    assert ended == "failed" and "send" in notes[1]


async def test_a_stored_click_and_a_click_of_the_step_are_one_question():
    first = {"before": FORM + BUTTONS, "between": "keep_send", "click": "press_and_save"}
    _, notes, cards = await run("Send Bob a mail", ["不是30，改成20"], **first)
    assert notes == [None, None] and cards == ["发送和保存 （Press it）?"]


async def test_a_refusal_for_a_stored_click_says_how_to_press_another_control():
    first = {"before": FORM + BUTTONS, "between": "keep_send keep_close"}
    _, notes, _ = await run("Edit the draft and send it", ["do not send it"], click="press", **first)
    assert "name the control again in the same step" in notes[2]
    ended, notes, _ = await run("Edit the draft and send it", ["do not send it"], click="close", **first)
    assert ended != "failed" and not any(notes)
    _, notes, _ = await run("Edit the draft and send it", ["do not send it"], FORM + BUTTONS, click="send")
    assert "again in the same step" not in notes[0]


async def test_a_ban_leaves_other_stored_clicks_and_looks_alone():
    for between, click in (("keep_close", "press"), ("send", "keep_close press"), ("keep_send", "look"), ("keep_send", "forget look")):
        ended, notes, cards = await run("Edit the draft and send it", ["do not send it"], before=FORM + BUTTONS, between=between, click=click)
        assert ended != "failed" and not any(notes) and not cards, (between, click)


async def test_a_ban_given_before_the_spoken_sentence_ended_is_kept():
    ended, notes, _ = await run("打开邮件然后", ["不要保存"], FORM + BUTTONS, click="save", whole="打开邮件然后看一下日程")
    assert ended == "failed" and "Not run" in notes[0]


CITY = "\t3 text field 城市, Value: {}, Actions: AXConfirm\n"
BADGE = "\t5 text field 工号, Value: {}, Actions: AXConfirm\n"


@pytest.mark.parametrize("change", ["不要保存", "不要提交，也不要发送", "把工号栏填写为“125”", "把“城市”改为“青岛”"])
async def test_a_change_beside_the_requested_values_leaves_them_checked(change):
    async def ends(city):
        return (await run("把城市栏改为“青岛”", [change], FORM + CITY.format(city) + BADGE.format("125")))[0]

    assert await ends("青岛") == "done"
    assert await ends("青海") == "failed"


async def test_a_value_seen_before_a_ban_needs_no_second_look():
    assert (await run("把城市栏改为“青岛”", ["不要保存"], before=FORM + CITY.format("青岛")))[0] == "done"


async def test_the_newest_value_of_a_field_counts():
    async def ends(city):
        return (await run("把城市栏改为“青岛”", ["把城市栏改为“上海”"], FORM + CITY.format(city)))[0]

    assert await ends("上海") == "done"
    assert await ends("青岛") == "failed"


@pytest.mark.parametrize("request_text,change,tree", [
    ("把“人数”改为“30”", "不是30，改成20", '\t3 text field 人数, Value: 20, Actions: AXConfirm\n'),
    ("把“人数”改为“30”", "把30改成20", '\t3 text field 人数, Value: 20, Actions: AXConfirm\n'),
    ("把城市栏改为“青岛”", "把“城市”改为“上海”", CITY.format("上海")),
    ('把城市栏改为“berlin”', "全部改成大写", CITY.format("BERLIN")),
    ("把城市栏改为“青岛”", "算了，城市不用动", CITY.format("北京")),
    ("勾选“通知”", "算了，不用了", "\t3 [ ] checkbox 通知\n"),
])
async def test_a_reworded_value_is_not_judged_by_the_old_one(request_text, change, tree):
    assert (await run(request_text, [change], FORM + tree))[0] == "done"


async def test_a_calculation_is_checked_until_its_numbers_may_have_changed():
    request, calculator = "用计算器计算 37 加 48", 'Window 0, App: "计算器".\nTree: full\n'
    for change, shown, end in (("不要保存", "37+48\n5 text 84", "failed"), ("不要保存", "37+48\n5 text 85", "done"),
                               ("不是48，改成49", "37+49\n5 text 86", "done"),
                               ("用计算器计算 1 加 2", "1+2\n5 text 3", "done"), ("用计算器计算 1 加 2", "37+48\n5 text 85", "failed")):
        assert (await run(request, [change], calculator + "4 text " + shown))[0] == end, change


TEXTEDIT = 'App: "TextEdit".\nTree: full\n'
SHEET = TEXTEDIT + "0 sheet Save, Actions: AXRaise\n"
SAVE = 'In TextEdit write "hello" and save it as /Users/kai/a.txt'


def saved(path, text="hello"):
    return (TEXTEDIT + f"0 standard window a, Document: file://{path}, Actions: AXRaise\n"
            f"\t2 text area (text-input) Value: {text}, Actions: AXShowMenu\n")


@pytest.mark.parametrize("change,path,text,end", [
    ("do not send", "/Users/kai/a.txt", "hello", "done"),
    ("do not send", "/Users/kai/b.txt", "hello", "failed"),
    ("do not send", "/Users/kai/a.txt", "Hello", "failed"),
    ("save it as /Users/kai/b.txt", "/Users/kai/b.txt", "hello", "done"),
    ("save it as /Users/kai/b.txt", "/Users/kai/a.txt", "hello", "failed"),
    ("put it in Documents, with a capital H", "/Users/kai/Documents/a.txt", "Hello", "done"),
])
async def test_a_textedit_save_is_checked_after_a_change(change, path, text, end):
    assert (await run(SAVE, [change], SHEET, saved(path, text)))[0] == end


async def test_a_cancelled_textedit_save_is_no_failure():
    assert (await run(SAVE, ["不要保存"], TEXTEDIT + "0 standard window a\n", before=SHEET))[0] == "done"


async def test_a_denied_textedit_save_is_reported_again_after_a_change():
    alert = TEXTEDIT + "0 sheet Alert, Actions: AXRaise\n1 text “a.txt” could not be saved. You don’t have permission."
    assert (await run(SAVE, ["a bit faster"], SHEET, alert))[0] == "failed"
    assert (await run(SAVE, ["put it in Documents"], saved("/Users/kai/Documents/a.txt"), before=SHEET + alert))[0] == "done"


@pytest.mark.parametrize("change,named", [("do not send", True), ("put it in Documents", False)])
async def test_the_overwrite_question_names_no_path_that_a_change_may_have_revised(change, named):
    _, _, cards = await run(SAVE, [change], SHEET + "\t18 button Replace\n", click="overwrite")
    assert len(cards) == 1 and "Overwrite" in cards[0] and ("/Users/kai/a.txt" in cards[0]) is named
