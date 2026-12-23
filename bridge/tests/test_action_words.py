"""What a request says about saving, submitting, sending and overwriting: allowed, forbidden, or asked about."""
import asyncio
import sys
import time

import pytest

from openskydive_bridge.action_words import said_about

from .test_session import Overlay, Scripted

FORM = 'Window 0, App: "Form".\nTree: full\n12 button 保存 | 13 button 提交 | 14 button 发送 | 15 button 覆盖 | 16 button Replace\n'
CLICKS = {"save": 12, "submit": 13, "send": 14, "overwrite": 15, "replace": 16}


@pytest.mark.parametrize("words,actions", [
    ("Edit the note and save it", "save"), ("Fill in the form, then submit it", "submit"), ("Save it", "save"),
    ("Send Bob a mail that says 30 people", "send"), ("Please save the file as notes", "save"), ("Edit and save", "save"),
    ("Can you edit the note and save it?", "save"), ('Change City to "Berlin" and click "Save"', "save"), ("Save and submit it", "save submit"),
    ("Edit the note, now save it", "save"), ("save it but don't send it", "save"), ("save it without sending it", "save"),
    ("After editing the note, save it", "save"), ("overwrite the old file", "overwrite"),
    ("修改备注并保存", "save"), ("修改备注，然后点击保存按钮", "save"), ("给小王发送消息：明天30个人", "send"), ("填写表单后提交", "submit"),
    ("把文件保存到桌面", "save"), ("请帮我修改备注并保存，不要提交", "save"), ("保存但不要发送", "save"), ("现在保存", "save"),
    ("可以保存了", "save"), ("能不能修改备注并保存？", "save"), ("将备注改为“巴黎”，再点保存", "save"), ("保存和提交", "save submit"),
    ("把“备注”改为“不要发送”，保存", "save"), ("不要改标题，把备注改短，保存", "save"),
])
def test_a_plain_command_allows(words, actions):
    assert " ".join(sorted(said_about(words).allowed)) == actions


@pytest.mark.parametrize("words,actions", [
    ("Edit the note, do not save it", "save"), ("Edit it, don't save or submit", "save submit"), ("Do not save and submit", "save submit"),
    ("Edit the note without saving", "save"), ("save it but don't send it", "send"), ("never overwrite anything", "overwrite"),
    ("Edit the note without sending or saving it", "save send"),
    ("Edit the note, do not save, submit or send", "save"), ("修改备注，不要保存", "save"), ("只填写，不要保存、提交或发送", "save send submit"), ("保存但不要发送", "send"), ("不要保存并提交", "save submit"),
    ("修改备注，不要点击“保存”", "save"), ("先不要发送好吗？", "send"),
])
def test_a_recognised_ban_forbids(words, actions):
    said = said_about(words)
    assert " ".join(sorted(said.forbidden)) == actions and not said.allowed & said.forbidden


@pytest.mark.parametrize("words,action", [
    ("let me read it before you save it", "save"), ("ask me before you send it", "send"), ("dont save it", "save"),
    ("I told you not to save it", "save"), ("I will send it myself", "send"), ("If it looks right, send it", "send"),
    ("send it after I confirm", "send"), ("Did you send it?", "send"), ("why did you not save?", "save"), ("Do not send it and save it", "save"),
    ("rename the file to save.txt", "save"), ("change the title to Save the date", "save"), ("tell me how to submit it", "submit"),
    ("save it, but wait for me first", "save"), ("hold on, save it later", "save"), ('add "please send me the file"', "send"),
    ("等我确认后再发送", "send"), ("我自己发送", "send"), ("我没让你保存", "save"), ("别忘了保存", "save"), ("没问题保存吧", "save"),
    ("如果没问题，就发送", "send"), ("发送前问我", "send"), ("发送了吗？", "send"), ("为什么没有保存？", "save"), ("把标题改为保存计划", "save"),
    ("把发送按钮改成红色", "send"), ("先别存，保存之前给我看", "save"), ("先等一下，保存", "save"), ("保存的文件名改短", "save"),
])
def test_anything_else_that_names_an_action_neither_allows_nor_forbids_it(words, action):
    said = said_about(words)
    assert action in said.named and action not in said.allowed | said.forbidden


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")


async def click(request, action, *, title="Press it", allow=None, code=None, confirm=False):
    """Click buttons in a session. Return the notes for the model, the questions, and how the task ended."""
    notes = []

    async def script(emit, authorize):
        emit("tool_result", {"name": "computer_use", "result": {"content": [{"text": FORM}]}})
        for each in action.split():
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
                    assert allow is not None, cards[-1].fields["question"]
                    await overlay.send("answer", task="t", id=cards[answered].fields["id"], allow=allow)
                    answered += 1
                await asyncio.sleep(0.002)
        return notes, [card.fields for card in overlay.of("confirm")], overlay.events[-1].type
    finally:
        await overlay.session.close()


@pytest.mark.parametrize("confirm", [False, True])
@pytest.mark.parametrize("request_text,action", [
    ('Type "running late" in the chat with Mara and post it', "send"), ('Reply to Mara\'s email, type "OK, see you at 5" and mail it', "send"),
    ("Fill in the visitor form with my name and finish the registration", "submit"), ("Edit the title to Q3 plan and keep the change", "save"),
    ("Check my inbox and forward the invoice to Kai", "send"), ("Check in for my flight on the airline page", "submit"),
    ("Edit the draft and email it to Bob", "send"), ("Edit the note, dont save it", "save"), ("Edit the note, let me read it before you save it", "save"),
    ("给小明发微信，输入“我晚点到”", "send"), ("输入“你好”然后发给小明", "send"), ("在表单里填写姓名“李雷”，然后完成报名", "submit"),
    ("把标题改成“周会”，然后发给小王", "send"), ("修改备注，先别存", "save"), ("等我确认后再发送", "send"), ("Ask me before you send it", "send"),
])
async def test_an_action_neither_allowed_nor_forbidden_is_asked_about(mac, request_text, action, confirm):
    notes, cards, end = await click(request_text, action, allow=True, confirm=confirm)
    assert notes == [None] and len(cards) == 1 and end != "failed"
    notes, cards, end = await click(request_text, action, allow=False, confirm=confirm)
    assert "Not run" in notes[0] and len(cards) == 1 and end != "failed"


@pytest.mark.parametrize("request_text,title,question,allow", [
    ("Edit the note", "Press it", "Save (Press it)?", "Save"), ("Edit the note", "Save the note", "Save the note?", "Save"),
    ("修改备注", "点击按钮", "保存 （点击按钮）?", "保存"), ("修改备注", "保存 备注", "保存 备注?", "保存"),
])
async def test_the_card_names_the_action(mac, request_text, title, question, allow):
    _, cards, _ = await click(request_text, "save", title=title, allow=False)
    assert (cards[0]["question"], cards[0]["allow"]) == (question, allow)


@pytest.mark.parametrize("request_text,action", [
    ("修改备注，不要保存", "save"), ("Edit the draft, do not send it", "send"), ("Edit the note without saving", "save"),
    ("打开邮件，不要发送", "send"), ("save it but don't send it", "send"), ("保存但不要覆盖", "overwrite"),
])
async def test_a_forbidden_action_is_refused_without_a_question(mac, request_text, action):
    notes, cards, end = await click(request_text, action, confirm=True)
    assert "Not run" in notes[0] and not cards and end == "failed"


@pytest.mark.parametrize("request_text,action", [
    ("修改备注并保存", "save"), ("Edit the note and save it", "save"), ("Send Bob a mail", "send"), ("打开表单", "save"),
    ("See my settings", "save"), ("修改备注并保存，不要提交", "save"),
])
async def test_a_requested_action_and_a_request_without_an_edit_follow_the_usual_rule(mac, request_text, action):
    notes, cards, end = await click(request_text, action)
    assert notes == [None] and not cards and end != "failed"


async def test_a_forbidden_save_leaves_the_question_before_overwriting(mac):
    assert len((await click("open the form, without saving", "overwrite", allow=True))[1]) == 1
    assert not (await click("把 A 替换为 B，不要保存", "replace"))[1]


async def test_a_save_that_was_asked_about_makes_replace_an_overwrite(mac):
    notes, cards, _ = await click("修改备注", "save replace", allow=True)
    assert notes == [None, None] and "覆盖" in cards[1]["question"]
    assert not (await click("把 A 替换为 B", "replace"))[1]


def test_the_overwrite_card_names_the_file_or_the_shared_app():
    from openskydive_bridge.task_outcome import TaskOutcome

    for request, app, path, question in (("Edit and save", None, "", "Overwrite existing content"), ("Edit and save", "Notes", "", "Overwrite existing content Notes"),
                                         ("修改并保存", "Notes", "/a.txt", "覆盖已有内容 /a.txt")):
        check = TaskOutcome(request, app)
        assert not check.refusal("app.element('Overwrite').click()", "") and check.question("Press it", path) == question


async def test_only_the_step_at_hand_is_asked_about(mac):
    asks = []

    async def script(emit, authorize):
        for button in ("Close", "Overwrite"):
            step = ("Press it", f"app.element('{button}').click()")
            await authorize(*step)
            asks.append(authorize.asks(*step))
        return "ok"

    overlay = Overlay(Scripted(script), confirm=False)
    await overlay.send("start", task="t", text="Edit and save", mode="act")
    await overlay.until("confirm")
    await overlay.send("answer", task="t", id=overlay.of("confirm")[0].fields["id"], allow=False)
    await asyncio.wait_for(overlay.session._worker, 2)
    await overlay.session.close()
    assert asks == [False, True]


def test_only_a_click_of_a_checked_length_is_judged():
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome("Edit the note, do not submit it")
    code = "app.element('Submit').click()"
    assert check.refusal(code.ljust(16_000), "") and not check.refusal(code.ljust(16_001), "")
    assert not check.refusal("note = '.click('\napp.element('Submit').read()", "")


async def test_a_save_shortcut_is_asked_about(mac):
    notes, cards, _ = await click("Edit the note", "save", code="app.press_key('cmd+s')", allow=True)
    assert notes == [None] and cards[0]["question"] == "Save (Press it)?"


@pytest.mark.parametrize("pasted", ["save ", "do not ", "把", "如果", "“", "check ", "and ", "，", "不要保存、", "请", "保存"])
def test_a_long_pasted_text_is_read_once(pasted):
    started = time.process_time()
    said_about((pasted * 50_000)[:50_000])
    assert time.process_time() - started < 3
