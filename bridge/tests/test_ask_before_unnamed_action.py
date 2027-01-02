"""Safe mode asks about an action that an edit request does not name. Normal mode does not. Both refuse one it forbids."""
import asyncio
import sys

import pytest

from .test_session import Overlay, Scripted

FORM = ('Window 0, App: "Form".\nTree: full\n12 button Save | 13 button Submit | 14 button Send | 15 button Overwrite | 16 button Replace\n')
GATE = "Press it?"  # the gate's own question about a button that sends or submits: the check's names the action
CLICKS = {"save": 12, "submit": 13, "send": 14, "overwrite": 15, "replace": 16}


@pytest.fixture(autouse=True, params=["darwin", "win32"])
def platform(monkeypatch, request):
    monkeypatch.setattr(sys, "platform", request.param)


async def click(request, actions, *, title="Press it", allow=None, code=None, confirm=True):
    """Click buttons in a session. Return the notes for the model, the questions, and how the task ended."""
    notes = []

    async def script(emit, authorize):
        emit("tool_result", {"name": "computer_use", "result": {"content": [{"text": FORM}]}})
        for each in actions.split():
            notes.append(await authorize(title, code or f"app.element({CLICKS[each]}).click()"))
        return "ok"

    overlay = Overlay(Scripted(script), confirm=confirm)
    try:
        await overlay.send("start", task="t", text=request, mode="act")
        answered = 0
        async with asyncio.timeout(2):
            while not overlay.session._worker.done():
                cards = overlay.of("confirm")
                if len(cards) > answered:
                    gate = cards[answered].fields["question"] == GATE
                    assert gate or allow is not None, cards[-1].fields["question"]
                    await overlay.send("answer", task="t", id=cards[answered].fields["id"], allow=gate or allow)
                    answered += 1
                await asyncio.sleep(0.002)
        return notes, [card.fields for card in overlay.of("confirm") if card.fields["question"] != GATE], overlay.events[-1].type
    finally:
        await overlay.session.close()


@pytest.mark.parametrize("request_text,action", [
    ("Check my inbox and forward the invoice to Kai", "send"), ("Check in for my flight on the airline page", "submit"),
    ('Type "running late" in the chat with Mara and post it', "send"), ('Reply to Mara\'s email, type "OK, see you at 5" and mail it', "send"),
    ("Fill in the visitor form with my name and finish the registration", "submit"), ("Edit the title to Q3 plan and keep the change", "save"),
    ("Edit the draft and email it to Bob", "send"), ("给小明发微信，输入“我晚点到”", "send"), ("输入“你好”然后发给小明", "send"),
    ("在表单里填写姓名“李雷”，然后完成报名", "submit"), ("把标题改成“周会”，然后发给小王", "send"), ("修改备注，先别存", "save"),
    ("修改备注", "overwrite"),
])
async def test_an_action_that_an_edit_does_not_name_is_asked_about(request_text, action):
    notes, cards, end = await click(request_text, action, allow=True)
    assert notes == [None] and len(cards) == 1 and end != "failed"
    notes, cards, end = await click(request_text, action, allow=False)
    assert "said no" in notes[0] and len(cards) == 1 and end != "failed"
    notes, cards, end = await click(request_text, action, confirm=False)
    assert notes == [None] and not cards and end != "failed"  # Normal mode


@pytest.mark.parametrize("request_text,action", [
    ("修改备注，不要保存", "save"), ("Edit the draft, do not send it", "send"), ("打开邮件，不要发送", "send"), ("Edit it, don't save or submit", "submit"),
    ("Edit the note and save it, but do not overwrite", "overwrite"),
])
@pytest.mark.parametrize("confirm", [False, True])
async def test_a_forbidden_action_is_refused_without_a_question(request_text, action, confirm):
    notes, cards, end = await click(request_text, action, confirm=confirm)
    assert "Not run" in notes[0] and not cards and end == "failed"


async def test_a_forbidden_action_in_the_same_step_is_refused_before_any_question():
    code = "app.element(12).click()\napp.element(14).click()"
    notes, cards, end = await click("Edit the draft, do not send it", "save", code=code)
    assert "send" in notes[0] and not cards and end == "failed"


@pytest.mark.parametrize("request_text,action", [
    ("Edit the note and save it", "save"), ("Close the document, don't quit without saving", "save"), ("Edit the note and save it before closing", "save"),
    ("修改备注并保存，不要关闭", "save"), ("修改备注，我检查完再保存", "save"), ("Send Bob a mail", "send"), ("打开表单", "save"), ("Order a ticket", "submit"),
])
async def test_what_ran_before_runs_without_a_new_question(request_text, action):
    notes, cards, end = await click(request_text, action)
    assert notes == [None] and not cards and end != "failed"


async def test_a_skipped_action_is_not_asked_about_again():
    notes, cards, end = await click("修改备注", "save save submit save", allow=False)
    assert ["保存" in card["question"] or "提交" in card["question"] for card in cards] == [True, True]
    assert all("Not run" in note for note in notes) and "said no to save" in notes[1] == notes[3] and end != "failed"


async def test_overwriting_for_a_requested_save_is_asked_about_each_time():
    assert len((await click("修改备注并保存", "overwrite overwrite", allow=True))[1]) == 2
    notes, cards, _ = await click("修改备注并保存", "overwrite overwrite", allow=False)  # the very same step, and nothing new was said
    assert len(cards) == 1 and all("said no" in note for note in notes)


async def test_an_allowed_action_is_asked_about_each_time():
    assert len((await click("修改备注", "save save", allow=True))[1]) == 2


@pytest.mark.parametrize("request_text,title,question,allow", [
    ("Edit the note", "Press it", "Save (Press it)?", "Save"), ("Edit the note", "Save the note", "Save the note?", "Save"),
    ("修改备注", "点击按钮", "保存 （点击按钮）?", "Allow"), ("修改备注", "保存 备注", "保存 备注?", "Allow"),
])
async def test_the_card_names_the_action(request_text, title, question, allow):
    _, cards, _ = await click(request_text, "save", title=title, allow=False)
    assert (cards[0]["question"], cards[0]["allow"]) == (question, allow)


async def test_two_actions_in_one_step_are_one_question():
    code = "app.element(12).click()\napp.element(13).click()"
    notes, cards, _ = await click("Edit the note", "save", code=code, allow=True)
    assert notes == [None] and [card["question"] for card in cards] == ["Save and submit (Press it)?"]


async def test_replace_is_an_overwrite_only_after_a_yes_to_the_save():
    notes, cards, _ = await click("修改备注", "save replace", allow=True)
    assert notes == [None, None] and "覆盖" in cards[1]["question"]
    notes, cards, _ = await click("修改备注", "save replace", allow=False)
    assert "said no" in notes[0] and notes[1] is None and len(cards) == 1
    assert not (await click("把 A 替换为 B", "replace"))[1]


async def test_only_the_step_at_hand_waits_for_a_question():
    waits = []

    async def script(emit, authorize):
        for button in ("Close", "Save"):
            step = ("Press it", f"app.element('{button}').click()")
            await authorize(*step)
            waits.append(await authorize.asks(*step))
        return "ok"

    overlay = Overlay(Scripted(script), confirm=True)
    await overlay.send("start", task="t", text="Edit the note", mode="act")
    await overlay.until("confirm")
    await overlay.send("answer", task="t", id=overlay.of("confirm")[0].fields["id"], allow=False)
    await asyncio.wait_for(overlay.session._worker, 2)
    await overlay.session.close()
    assert waits == [False, True]


STORED = {
    "a method": ("press = app.element({}).click", "press()"), "a list": ("steps = [app.element({}).click]", "steps[0]()"),
    "a function": ("def go():\n    app.element({}).click()", "go()"), "getattr": ('press = getattr(app.element({}), "click")', "press()"), "an action": ("press = app.element({}).perform_action", "press('AXPress')"),
}


async def in_steps(request, steps, *, title="Press it", confirm=True, allow=True):
    """Run steps one after the other in one worker. Return the notes, the questions and how the task ended."""
    notes = []

    async def script(emit, authorize):
        emit("tool_result", {"name": "computer_use", "result": {"content": [{"text": FORM}]}})
        for step in steps:
            notes.append(await authorize(title, step))
        return "ok"

    overlay, answered = Overlay(Scripted(script), confirm=confirm), 0
    try:
        await overlay.send("start", task="t", text=request, mode="act")
        async with asyncio.timeout(2):
            while not overlay.session._worker.done():
                cards = overlay.of("confirm")
                if len(cards) > answered:
                    await overlay.send("answer", task="t", id=cards[answered].fields["id"], allow=allow)
                    answered += 1
                await asyncio.sleep(0.002)
        return notes, [card.fields["question"] for card in overlay.of("confirm")], overlay.events[-1].type
    finally:
        await overlay.session.close()


@pytest.mark.parametrize("stored", STORED)
async def test_a_stored_send_that_is_not_named_is_one_question(stored):
    keep, use = STORED[stored]
    notes, cards, end = await in_steps("Edit the draft and mail it to Bob", [keep.format(14), use])
    assert notes == [None, None] and cards == ["Send (Press it)?"] and end != "failed"


@pytest.mark.parametrize("stored", STORED)
async def test_a_forbidden_send_cannot_be_stored(stored):
    notes, cards, end = await in_steps("Edit the draft, do not send it", [STORED[stored][0].format(14)], confirm=True)
    assert "send" in notes[0] and not cards and end == "failed"


@pytest.mark.parametrize("stored", STORED)
async def test_a_stored_action_that_the_request_names_follows_the_usual_rule(stored):
    keep, use = STORED[stored]
    notes, cards, _ = await in_steps("Edit the note and save it", [keep.format(12), use])
    assert notes == [None, None] and not cards


async def test_a_look_at_a_button_through_getattr_is_no_press():
    for step in ('print(getattr(app.element(14), "text"))', "app.element(14).read()"):
        notes, cards, end = await in_steps("Edit the draft, do not send it", [step])
        assert notes == [None] and not cards and end != "failed"


async def test_a_risky_title_on_a_stored_send_is_one_question_in_the_step_that_uses_it():
    keep, use = STORED["a method"]
    _, cards, _ = await in_steps("Send Bob a mail", [keep.format(3), use], title="Send the mail", confirm=True)
    assert cards == ["Send the mail?", "Send the mail?"]  # as on main: each of the two steps has a risky title


async def test_a_save_shortcut_is_asked_about():
    notes, cards, _ = await click("Edit the note", "save", code="app.press_key('cmd+s')", allow=True)
    assert notes == [None] and cards[0]["question"] == "Save (Press it)?"


@pytest.mark.parametrize("request_text,app,path,question", [
    ("Edit and save", None, "", "Overwrite existing content"), ("Edit and save", "Notes", "", "Overwrite existing content Notes"),
    ("修改并保存", "Notes", "/a.txt", "覆盖已有内容 /a.txt"),
])
def test_the_overwrite_card_names_the_file_or_the_shared_app(request_text, app, path, question):
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome(request_text, app)
    assert not check.refusal("app.element('Overwrite').click()", "") and check.question("Press it", path) == question


async def test_a_withdrawn_question_is_neither_a_skip_nor_a_yes():
    notes = []

    async def script(emit, authorize):
        emit("tool_result", {"name": "computer_use", "result": FORM})
        for number in (12, 16, 12):  # Save, Replace, Save
            notes.append(await authorize("Press it", f"app.element({number}).click()"))
        return "ok"

    overlay = Overlay(Scripted(script), confirm=True)
    try:
        await overlay.send("start", task="t", text="Edit the note", mode="act")
        await overlay.until("confirm")
        overlay.session._confirmations.withdraw()
        async with asyncio.timeout(2):
            while len(overlay.of("confirm")) < 2:
                await asyncio.sleep(0.002)
        await overlay.send("answer", task="t", id=overlay.of("confirm")[1].fields["id"], allow=True)
        await asyncio.wait_for(overlay.session._worker, 2)
        assert notes[0] and notes[1:] == [None, None] and len(overlay.of("confirm")) == 2
    finally:
        await overlay.session.close()
