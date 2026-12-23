"""The macOS result check after the person changed the task while it ran. No desktop, no model."""
import asyncio
import sys

import pytest

from .test_session import Overlay, SteerableScript

FORM = 'Window 0, App: "Form".\nTree: full\n'
BUTTONS = "\t12 button 保存 | 13 button 提交 | 14 button 发送 | 15 button Save | 16 button Submit | 17 button Send\n"
CLICKS = {"保存": 12, "提交": 13, "发送": 14, "save": 15, "submit": 16, "send": 17}


@pytest.fixture(autouse=True)
def on_a_mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("HOME", "/Users/kai")


async def run(request, changes, *trees, click=None, before="", whole=None):
    """A task that is changed while it runs: ``before`` is on screen first, ``trees`` after the last change."""
    ready, clicked = asyncio.Event(), []

    async def script(emit, authorize):
        def read(tree):
            emit("tool_result", {"name": "computer_use", "result": {"content": [{"text": tree}]}})

        if before:
            read(before)
        await ready.wait()
        for tree in trees:
            read(tree)
        if click:
            clicked.append(await authorize("Press it", f"app.element({CLICKS[click]}).click()"))
        return "ok"

    overlay = Overlay(SteerableScript(script), confirm=False)
    await overlay.send("start", task="t", text=request, mode="act")
    await asyncio.sleep(0.01)
    if whole:
        overlay.session._ends_sentence = lambda command: command.text == whole
    for change in [*changes, *([whole] if whole else [])]:
        await overlay.send("follow_up", task="t", text=change, steer=True)
    ready.set()
    await asyncio.wait_for(overlay.session._worker, 2)
    await overlay.session.close()
    return overlay.events[-1].type, clicked


@pytest.mark.parametrize("request_text,change,action", [
    ("给小王发送消息：明天30个人", "不是30，改成20", "发送"),
    ("Send Bob a mail that says 30 people", "replace 30 with 20", "send"),
    ("Send Bob a mail about the party", 'add "do not send flowers"', "send"),
    ("修改备注并保存", "把标题也改成“周会”", "保存"),
    ("打开表单", "快一点", "保存"),
    ("Fill in the form and submit it", "type Kai as the name", "submit"),
])
async def test_a_change_keeps_what_the_request_asked_for(request_text, change, action):
    assert await run(request_text, [change], FORM + BUTTONS, click=action) == ("done", [None])
    assert await run(request_text, [change, "快一点"], FORM + BUTTONS, click=action) == ("done", [None])


@pytest.mark.parametrize("request_text,changes,action", [
    ('Change City to "Berlin", do not save', ["a bit faster please"], "save"),
    ("Edit the draft to Bob, do not send it", ["make the title shorter"], "send"),
    ("修改备注，不要提交", ["快一点", "标题短一点"], "提交"),
    ("修改备注并保存", ["不要保存"], "保存"),
    ("给小王发送消息", ["别发送", "语气客气一点"], "发送"),
    ("修改备注，不要保存", ["可以保存了", "还是不要保存"], "保存"),
    ("打开邮件", ["不要发送", "快一点"], "发送"),
    ("Edit the draft, do not send it", ["I told you not to send it"], "send"),
    ("Edit the draft, do not send it", ["I didn't ask you to send it"], "send"),
    ("修改备注，不要保存", ["我没让你保存"], "保存"),
    ("Edit the draft, do not send it", ['add "please send me the file"'], "send"),
    ("打开表单", ["点击“编辑”"], "保存"),
])
async def test_an_action_stays_forbidden_until_the_person_names_it(request_text, changes, action):
    ended, clicked = await run(request_text, changes, FORM + BUTTONS, click=action)
    assert ended == "failed" and "Not run" in clicked[0]


@pytest.mark.parametrize("request_text,changes,action", [
    ("修改备注，不要保存", ["现在保存"], "保存"),
    ('Change City to "Berlin", do not save', ["a bit faster please", "now save it"], "save"),
    ("Edit the draft, do not send or save it", ["send it"], "send"),
    ("Edit the draft, do not send it", ["don't wait, send it"], "send"),
    ("修改备注，不要保存", ["点击“保存”"], "保存"),
])
async def test_naming_a_forbidden_action_allows_it(request_text, changes, action):
    assert await run(request_text, changes, FORM + BUTTONS, click=action) == ("done", [None])


async def test_allowing_one_action_leaves_the_others_forbidden():
    ended, clicked = await run("Edit the draft, do not send or save it", ["send it"], FORM + BUTTONS, click="save")
    assert ended == "failed" and "Not run" in clicked[0]


async def test_a_forbidden_button_seen_before_the_change_is_still_known():
    ended, clicked = await run("Edit the draft, do not send it", ["faster"], click="send", before=FORM + BUTTONS)
    assert ended == "failed" and "Not run" in clicked[0]


async def test_a_ban_given_before_the_spoken_sentence_ended_is_kept():
    whole = "打开邮件然后看一下日程"
    ended, clicked = await run("打开邮件然后", ["不要保存"], FORM + BUTTONS, click="保存", whole=whole)
    assert ended == "failed" and "Not run" in clicked[0]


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


@pytest.mark.parametrize("change,shown", [("do not send", "/Users/kai/a.txt"), ("put it in Documents", None)])
async def test_the_overwrite_question_names_no_path_that_a_change_may_have_revised(change, shown):
    ready = asyncio.Event()

    async def script(emit, authorize):
        await ready.wait()
        emit("tool_result", {"name": "computer_use", "result": SHEET + "\t12 button Replace"})
        await authorize("Finish", "app.element(12).click()")
        return "ok"

    overlay = Overlay(SteerableScript(script), confirm=False)
    try:
        await overlay.send("start", task="t", text=SAVE, mode="act")
        await overlay.send("follow_up", task="t", text=change, steer=True)
        ready.set()
        await overlay.until("confirm")
        question = overlay.of("confirm")[0].fields["question"]
        assert "Overwrite" in question and "None" not in question and ("/Users/kai/a.txt" in question) is (shown is not None)
    finally:
        await overlay.session.close()
