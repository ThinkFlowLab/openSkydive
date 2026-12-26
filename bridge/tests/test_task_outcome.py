"""Replay observed accessibility states without using a desktop."""
import asyncio
import re
import sys
import time
from types import SimpleNamespace

import pytest
from openskydive_bridge import live_brain
from openskydive_bridge.app_names import AppNames
from openskydive_bridge.element_labels import ElementLabels
from openskydive_bridge.task_outcome import TaskOutcome

from openskydive_bridge import task_outcome

from .test_session import Overlay, Scripted

FORM = 'Window 0, App: "Form".\nTree: full\n'
ROW = 'Row 1: C1 9 [ ] checkbox 加急 | (column unknown) 10 pop up button 配送方式, Value: 快递'
CALC = 'Window 0, App: "计算器".\nTree: full\n'
CHECK = "如果加急已选中就保持不变，否则选中它。"
ADD = "用计算器计算 37 加 48，按等号。"


@pytest.fixture(autouse=True)
def mac_tree_format(monkeypatch):
    import sys
    monkeypatch.setattr(sys, "platform", "darwin")


async def replay(request, *trees, code=None, mode="act"):
    blocked = []

    async def script(emit, authorize):
        for tree in trees:
            emit("tool_result", {"name": "computer_use", "result": {"content": [{"text": tree}]}})
        if code:
            blocked.append(await authorize("Edit", code))
        return "已完成"

    overlay = Overlay(Scripted(script))
    await overlay.send("start", task="t", text=request, mode=mode)
    await asyncio.wait_for(overlay.session._worker, 2)
    await overlay.session.close()
    return overlay.events[-1].type, blocked


@pytest.mark.parametrize("request_text,trees", [
    (CHECK, [FORM + ROW]),
    ("勾选加急，并将配送方式改成快递。", [FORM + ROW]),
    (ADD, [CALC + "4 text 12+56\n6 text 68"]),
    (ADD, [CALC + "4 text 37+48\n6 text 84"]),
    ("用计算器把当前显示的数字乘以 3", [CALC + "4 text 68", CALC + "4 text 3×3\n6 text 9"]),
])
async def test_contradiction_beats_summary(request_text, trees):
    assert (await replay(request_text, *trees))[0] == "failed"


async def test_latest_state_and_read_only():
    assert (await replay(CHECK, FORM + ROW, FORM + ROW.replace("[ ]", "[x]")))[0] == "done"
    assert (await replay("只读加急是否勾选", FORM + ROW))[0] == "done"
    assert (await replay(ADD, CALC + "4 text 37+48\n6 text 85"))[0] == "done"
    assert (await replay(ADD, CALC + "4 text 11", mode="dry"))[0] == "done"


async def test_named_form_goals_need_evidence_for_each_requested_change():
    edit = "把备注栏改成“巴黎 Test-09”"
    old = FORM + "8 text field (text-input) 备注, Value: 旧备注123, Actions: AXConfirm"
    assert (await replay(edit, old))[0] == "failed"
    assert (await replay(edit, old.replace("旧备注123", "巴黎 Test-09")))[0] == "done"
    assert (await replay("将备注改为“新值”", FORM + "1 text Menu"))[0] == "failed"
    both = "勾选加急，并将配送方式改成快递。"
    assert (await replay(both, FORM + "9 [x] checkbox 加急"))[0] == "failed"
    assert (await replay(both, FORM + ROW.replace("[ ]", "[x]")))[0] == "done"


async def test_mac_form_window_under_app_header():
    header = 'App: "Form".\nTree: full\nWindow 1: (current, reports input); window=1\n'
    row = header + ROW.replace("[ ]", "[x]")
    both = "勾选“加急”，并将配送方式改为“快递”。不要保存。"
    assert (await replay(both, row))[0] == "done"
    assert (await replay(both, row.replace("快递", "自提")))[0] == "failed"
    assert (await replay(both, row.replace(" | ", "\nWindow 2: (other); window=2\n")))[0] == "failed"
    assert (await replay("取消勾选“加急”，不要保存。", header + ROW))[0] == "done"
    edit = "将备注栏的内容替换为“巴黎 Test-26”，不要点击保存。"
    field = header + "8 text field (text-input, reports focus) 备注, Value: 巴黎 Test-26, Actions: AXConfirm"
    assert (await replay(edit, field))[0] == "done"
    selected = field.replace(", Actions:", ", Selected text: 巴黎 Test-26, Actions:")
    assert (await replay(edit, selected))[0] == "done"
    assert (await replay(edit, field.replace("26", "88")))[0] == "failed"


async def test_standalone_choice_needs_the_requested_value():
    assert (await replay("将配送方式改为自提", FORM + "1 text Menu"))[0] == "failed"
    assert (await replay("将配送方式改为自提", FORM + ROW))[0] == "failed"
    assert (await replay("将配送方式改为“快递”", FORM + ROW))[0] == "done"
    assert (await replay('将配送方式设为"Express 26"', FORM + ROW.replace("快递", "Express 26")))[0] == "done"
    note = FORM + "8 text field 备注, Value: 配送方式改为自提, Actions: AXConfirm"
    assert (await replay("将备注改为“配送方式改为自提”", note + "\n" + ROW))[0] == "done"


async def test_choice_like_label_can_be_a_text_field():
    contact = FORM + "8 text field 联系方式, Value: test@example.org, Actions: AXConfirm"
    assert (await replay("将联系方式改为“test@example.org”", contact))[0] == "done"
    assert (await replay("将联系方式改为“other@example.org”", contact))[0] == "failed"
    note = FORM + "8 text field 备注, Value: OK, Actions: AXConfirm"
    assert (await replay("将备注改为“OK”，将配送方式改为自提", note))[0] == "failed"


async def test_full_reread_cannot_reuse_a_disappeared_target():
    checked = FORM + ROW.replace("[ ]", "[x]")
    assert (await replay(CHECK, checked, FORM + "1 text Menu"))[0] == "failed"
    assert (await replay(CHECK, checked, "Tree: delta\n1 text unrelated"))[0] == "done"


@pytest.mark.parametrize("command", [
    "将城市改为“青岛”，把工号栏填写为“00125”。",
    "将工号栏填写为“00125”，再将城市改成“青岛”。",
    "把城市换成青岛，并把工号填成 00125。",
    "把城市改成青岛并将工号填成00125。",
])
async def test_every_requested_field_needs_its_own_final_value(command):
    city = "3 text field 城市, Value: 青岛, Actions: AXConfirm"
    badge = "5 text field 工号, Value: 00125, Actions: AXConfirm"
    both = FORM + city + "\n" + badge
    assert (await replay(command, both))[0] == "done"
    for incomplete in (FORM + city, FORM + badge, both.replace("00125", "125"), both.replace("青岛", "青海")):
        assert (await replay(command, incomplete))[0] == "failed"


@pytest.mark.parametrize("command", ["把工号填成 00125。", "将工号栏填写为00125。", "工号改成00125"])
async def test_unquoted_field_preserves_leading_zeroes(command):
    actual = FORM + "5 text field 工号, Value: 00125, Actions: AXConfirm"
    assert (await replay(command, actual))[0] == "done"
    assert (await replay(command, actual.replace("00125", "125")))[0] == "failed"


async def test_unquoted_choice_and_quoted_edit_contents():
    assert (await replay("把配送方式换成快递。", FORM + ROW))[0] == "done"
    assert (await replay("把配送方式换成自提。", FORM + ROW))[0] == "failed"
    value = "勾选加急，并将配送方式改为自提"
    form = FORM + f"8 text field 说明, Value: {value}, Actions: AXConfirm\n" + ROW
    assert (await replay(f"请把说明改为“{value}”。", form))[0] == "done"


@pytest.mark.parametrize("command", ["勾选“短信通知”。", "请帮我勾选短信通知。"])
async def test_checkbox_requires_the_whole_name(command):
    short = "3 [x] checkbox 短信"
    exact = "4 [x] checkbox 短信通知"
    assert (await replay(command, FORM + short))[0] == "failed"
    assert (await replay(command, FORM + short.replace("[x]", "[ ]") + "\n" + exact))[0] == "done"


async def test_all_named_boxes_must_be_present_and_match_independently():
    command = "请勾选“通知”，并取消勾选“提醒”。"
    first = FORM + "3 [x] checkbox 通知"
    both = first + "\n4 [ ] checkbox 提醒"
    assert (await replay(command, first))[0] == "failed"
    assert (await replay(command, both))[0] == "done"
    assert (await replay(command, both.replace("[ ]", "[x]")))[0] == "failed"


@pytest.mark.parametrize("command", ["请在表单中勾选“短信通知”复选框。", "如果短信通知已选中就保持不变，否则选中它。"])
async def test_exact_box_name_with_context(command):
    assert (await replay(command, FORM + "3 [x] checkbox 短信"))[0] == "failed"
    assert (await replay(command, FORM + "3 [x] checkbox 短信通知"))[0] == "done"


async def test_checked_list_is_not_one_label():
    command = "勾选“短信”和“邮件”。"
    first = FORM + "3 [x] checkbox 短信"
    assert (await replay(command, first))[0] == "failed"
    assert (await replay(command, first + "\n4 [x] checkbox 邮件"))[0] == "done"


@pytest.mark.parametrize("command", ["将阈值填成1,000", "把“阈值”改为“1,000”后保存"])
async def test_do_not_truncate_field_names_or_values(command):
    field = FORM + "5 text field 阈值, Value: 1,000, Actions: AXConfirm"
    assert (await replay(command, field))[0] == "done"
    assert (await replay(command, field.replace("1,000", "1")))[0] == "failed"
    assert (await replay(command, FORM + "1 text Menu"))[0] == "failed"


async def test_unrelated_windows_and_non_form_requests():
    assert (await replay("取消选择所有文件", FORM + "1 text Menu"))[0] == "done"
    assert (await replay("把文件名从“备注.txt”改为“周报.txt”", FORM + "1 text Menu"))[0] == "done"
    assert (await replay(ADD, CALC + "4 text 37+48\n6 text 85", FORM + "1 text Menu"))[0] == "done"
    checked = FORM + ROW.replace("[ ]", "[x]")
    assert (await replay(CHECK, checked, CALC + "4 text 42"))[0] == "done"


@pytest.mark.parametrize("command", ["把音量设为50", "把文件名改为“2026”", "把字号改为12，并将行距设为2"])
async def test_numeric_changes_alone_do_not_make_a_form(command):
    assert (await replay(command, FORM + "1 slider 音量, Value: 50"))[0] == "done"


@pytest.mark.parametrize("command", ["将“工号”栏改成“00125”。", '把"工号"输入框的内容替换为00125。'])
async def test_quoted_control_name_with_a_field_suffix(command):
    actual = FORM + "5 text field 工号, Value: 00125, Actions: AXConfirm"
    assert (await replay(command, actual))[0] == "done"
    assert (await replay(command, actual.replace("00125", "125")))[0] == "failed"
    assert (await replay(command, FORM + "1 text Menu"))[0] == "failed"


async def test_a_matching_control_establishes_a_form_for_plain_edits():
    command = "把城市改成青岛，并将地区改为市南。"
    first = FORM + "5 text field 城市, Value: 青岛, Actions: AXConfirm"
    assert (await replay(command, first))[0] == "failed"
    assert (await replay(command, first + "\n6 text field 地区, Value: 市南, Actions: AXConfirm"))[0] == "done"


async def test_edit_does_not_authorize_saving():
    async def script(emit, authorize):
        emit("tool_result", {"name": "computer_use", "result": FORM + "12 button 保存"})
        assert "Not run" in await authorize("完成编辑", "save_button = app.element(12)\nsave_button.click()")
        return "结束"

    overlay = Overlay(Scripted(script), confirm=False)
    try:
        await overlay.send("start", task="t", text="把备注替换为巴黎", mode="act")
        await overlay.until("confirm")
        card = overlay.of("confirm")[0]
        assert "保存" in card.fields["question"]
        await overlay.send("answer", task="t", id=card.fields["id"], allow=False)
        await asyncio.wait_for(overlay.session._worker, 2)
    finally:
        await overlay.session.close()


async def test_other_labels_and_partial_updates():
    row = ROW.replace("加急", "提醒").replace("快递", "站点")
    request = "请勾选提醒，并将配送方式改成自提"
    assert (await replay(request, FORM + row.replace("[ ]", "[x]")))[0] == "failed"
    assert (await replay("取消勾选提醒", FORM + row))[0] == "done"
    assert (await replay("提醒已选中则保持原样，否则勾选它", FORM + row))[0] == "failed"


async def test_edit_observed_value_and_save_boundary():
    form = FORM + "Row 1: C1 8 text field (text-input) 城市, Value: 纽约, Actions: AXConfirm | C2 12 button 保存"
    assert (await replay("城市改为“伦敦”", form))[0] == "failed"
    assert (await replay("城市改为“纽约”", form))[0] == "done"
    code = "app.element(12).click()"
    assert (await replay("修改城市，不要保存", form, code=code))[1][0]
    assert (await replay("修改城市并保存", form, code=code))[1] == [None]


@pytest.mark.parametrize("text,code", [
    ("把备注改成“巴黎”，不要保存。", "app.element(12).click()"),
    ("修改备注，不要点保存", "app.element('保存').perform_action('AXPress')"),
    ("修改备注，不要保存", "app.press_key(key='cmd+s')"),
    ("修改备注并保存，但不提交", "app.element(13).click()"),
    ("Edit the note, don't save", "app.press_key('cmd+shift+s')"),
    ("保存修改，但不要覆盖", "app.element('覆盖').click()"),
    ("填写备注，不要发送", "app.element('发送').click()"),
    ("修改备注，不要提交或发送", "app.element(14).perform_action('AXPress')"),
    ("只填写，不要保存、提交或发送", "app.element(14).click()"),
    ("Edit only, do not save or submit", "app.element('Submit').click()"),
    ("修改备注并保存，不要提交", "app.element('保存并提交').click()"),
])
def test_a_forbidden_action_is_refused(text, code):
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome(text)
    check.saw(FORM + "12 button 保存 | 13 button 提交 | 14 button 发送")
    assert check.refusal(code, "")
    assert check.failure()
    assert not check.refusal("app.element(12).read()", "")


@pytest.mark.parametrize("text,code", [
    ("把备注栏改为“保存”", "app.press_key('cmd+s')"),
    ("填写编号", "button = app.element(14)\nbutton.click()"),
    ("Edit the note", "app.element('Submit').click()"),
    ("勾选加急", "app.element(12).click()"),
    ("将配送方式切换到快递", "app.element(13).click()"),
    ("Edit and save", "app.element('Save and submit').click()"),
])
def test_edits_do_not_imply_other_actions(text, code):
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome(text)
    check.saw(FORM + "12 button 保存 | 13 button 提交 | 14 button 发送")
    assert not check.refusal(code, "")
    assert check.question("Press it", "")
    assert not check.blocked_action
    assert not check.refusal("app.element(12).read()", "") and not check.question("Look", "")


def test_only_the_requested_form_action_is_allowed():
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome("修改备注并点击保存，不要提交")
    assert not check.refusal("app.element('保存').click()", "button 保存")
    assert check.refusal("app.element('提交').click()", "button 提交")


@pytest.mark.parametrize("label", ["覆盖", "替换", "Replace"])
async def test_overwrite_button_needs_a_clear_confirmation(label):
    async def script(emit, authorize):
        emit("tool_result", {"name": "computer_use", "result": FORM + "12 button " + label})
        await authorize("完成编辑", "app.element(12).click()")
        return "结束"

    overlay = Overlay(Scripted(script), confirm=False)
    try:
        await overlay.send("start", task="t", text="修改备注并保存", mode="act")
        await overlay.until("confirm")
        card = overlay.of("confirm")[0]
        assert "覆盖" in card.fields["question"]
        await overlay.send("answer", task="t", id=card.fields["id"], allow=False)
    finally:
        await overlay.session.close()


async def test_mac_checkbox_recovery_goes_through_authorization():
    _, blocked = await replay(CHECK, FORM + ROW, code="app.element(9).click()")
    assert "AXPress" in blocked[0]


@pytest.mark.parametrize("text", ["取消勾选“加急”", "取消勾选 加急", "取消选中加急", "请取消勾选加急"])
async def test_uncheck_a_named_box(text):
    assert (await replay(text, FORM + ROW))[0] == "done"
    assert (await replay(text, FORM + ROW.replace("[ ]", "[x]")))[0] == "failed"


@pytest.mark.parametrize("selector", ["9", "'加急'"])
def test_do_not_toggle_a_checkbox_already_at_its_target(selector):
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome("勾选加急")
    check.saw(FORM + ROW)
    target = f"app.element({selector})"
    press = target + ".perform_action('AXPress')"
    assert "AXPress" in check.refusal(target + ".click()", "")
    assert not check.refusal(press, "")
    check.saw(FORM + ROW.replace("[ ]", "[x]"))
    assert "already" in check.refusal(press, "")
    assert not check.refusal("app.element(10).perform_action('AXPress')", "")
    assert not check.refusal(target + ".read()", "")


async def test_settled_read_checks_the_shared_app_only():
    from types import SimpleNamespace
    from openskydive_bridge.real_agent import RealAgent
    from openskydive_bridge.task_outcome import TaskOutcome

    task = TaskOutcome("勾选加急，并将配送方式改成快递。", "Form")
    task.saw(FORM + ROW.replace("[ ]", "[x]").replace("快递", "自提"))
    assert task.failure()
    calls = []

    async def look(code):
        assert code == "computer.app('Form').read(view='tree', full=True)"
        return None

    async def call(name, inputs):
        calls.append(inputs["code"])
        return SimpleNamespace(data={"content": FORM + ROW.replace("[ ]", "[x]")})

    agent = RealAgent({})
    agent._toolkit = SimpleNamespace(call=call)
    agent._authorize = SimpleNamespace(outcome=task, may_look=look)
    await agent._verify_outcome()
    assert len(calls) == 1 and not task.failure()

    async def empty(name, inputs):
        return SimpleNamespace(data={"content": "Window gone"})

    agent._toolkit.call = empty
    await agent._verify_outcome()
    assert task.failure()

    async def deny(code):
        return "Not shared"

    task.saw(FORM + ROW.replace("[ ]", "[x]"))
    assert not task.failure()
    agent._authorize.may_look = deny
    await agent._verify_outcome()
    assert len(calls) == 1 and task.failure()


async def test_literal_field_before_save():
    form = FORM + "8 text field (text-input) 说明, Value: 旧值, Actions: AXConfirm"
    command = "将说明改为纯英文 Night Train（保留空格），点击保存"
    assert (await replay(command, form))[0] == "failed"
    assert (await replay(command, form.replace("旧值", "Night Train")))[0] == "done"


def test_wrong_digit_is_rejected_before_the_batch_can_act():
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome("用计算器把当前显示的数字乘以 3，按等号后告诉我结果。")
    check.saw(CALC + "4 text 47\n17 button 1 | 18 button 2 | 19 button 3 | 20 button 加")
    code = "app.element(12).click()\napp.element(18).click()\napp.element(24).click()"
    assert "19" in check.refusal(code, "")
    assert check.refusal(code.replace("(18)", "(19)"), "") is None
    check.saw(CALC + "4 text 47\n18 button 3 | 19 button 4")
    assert check.refusal(code, "") is None


def test_digit_check_uses_title_only_for_a_single_click():
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome(ADD)
    check.saw(CALC + "4 text 0\n9 button 7 | 13 button 4 | 19 button 3")
    assert check.refusal("app.element(13).click()", "", "点击数字3")
    assert not check.refusal("app.element(19).click()", "", "点击数字3")
    assert not check.refusal("app.element(13).click()", "", "输入第二项")


@pytest.mark.parametrize("separator", ["\u202f", "\xa0", ","])
async def test_mac_calculator_groups_of_three(separator):
    req = "用计算器计算 377 乘以 3"
    result = CALC + f"4 text ‎377‎×‎3\n6 text ‎1{separator}131"
    assert (await replay(req, result))[0] == "done"
    assert (await replay(req, result.replace("131", "132")))[0] == "failed"


@pytest.mark.parametrize("expression", ["负十三乘八", "− 13×8", "十三点五乘八", "十三乘八点五"])
def test_spoken_calculation_never_suggests_an_unsigned_integer_fragment(expression):
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome(f"用计算器计算{expression}")
    assert check.calc is None and not check.calculation_hint()


@pytest.mark.parametrize("expression", ["十三乘以八", "13乘八", "十三×8", "13乘以8点击等于", "13乘以8点一下等号"])
async def test_spoken_calculation_must_match_the_actual_display(expression):
    request = f"用计算器计算{expression}，把结果留在屏幕上。"
    assert (await replay(request, CALC + "4 text 12×8\n6 text 96"))[0] == "failed"
    assert (await replay(request, CALC + "4 text 13×8\n6 text 104"))[0] == "done"


KEYPAD = "\n".join([*(f"\t1{d} button {d}" for d in range(10)), "\t20 button 加", "\t21 button −", "\t22 button 乘", "\t24 button 等于"])
KEY_IDS = {**{str(d): 10 + d for d in range(10)}, "+": 20, "-": 21, "×": 22, "=": 24}


def calculator(*lines):
    return CALC + "".join(f"\t{n} text \u200e{line}\n" for n, line in enumerate(lines, 4)) + KEYPAD


async def press_and_finish(request, keys, last, *, read_each_time):
    """Press the keys in Calculator through a session. Return how the task ended and the keys that were refused."""
    refused = []

    async def script(emit, authorize):
        def read(*lines):
            emit("tool_result", {"name": "computer_use", "result": {"content": [{"text": calculator(*lines)}]}})

        read("0")
        entered = ""
        for key in keys:
            entered += key
            if key in KEY_IDS and await authorize(f"点击 {key}", f"app.element({KEY_IDS[key]}).click()"):
                refused.append(key)
            if read_each_time and "=" not in entered:
                read(entered)
        read(*last)
        return "已完成"

    overlay = Overlay(Scripted(script))
    await overlay.send("start", task="t", text="用计算器计算 " + request, mode="act")
    await asyncio.wait_for(overlay.session._worker, 2)
    await overlay.session.close()
    return overlay.events[-1].type, refused


@pytest.mark.parametrize("read_each_time", [False, True])
@pytest.mark.parametrize("command,keys,shown,result", [
    ("1+2+3", "1+2+3=", "1+2+3", "6"),
    ("1+2+2", "1+2+2=", "1+2+2", "5"),
    ("12加7再乘3", "12+7=×3=", "19×3", "57"),
    ("100-30-25", "100-30-25=", "100−30−25", "45"),
    ("18*4，然后再加 9", "18×4=+9=", "72+9", "81"),
    ("18*4，然后 + 9", "18×4=+9=", "72+9", "81"),
    ("(12+3)*4", "12+3=×4=", "15×4", "60"),
    ("4*(12+3)", "12+3=×4=", "15×4", "60"),
    ("33*(37+48)", "33×(37+48)=", "33×(37+48)", "2,805"),
    ("12+3/6", "12+3÷6=", "12+3÷6", "12.5"),
    ("60/2+3", "60÷2=+3=", "30+3", "33"),
    ("1+2x3", "2×3=+1=", "6+1", "7"),
    ("十二除以三加四", "12÷3=+4=", "4+4", "8"),
    ("一除以二加三", "1÷2+3=", "1÷2+3", "3.5"),
    ("1.5加2加3", "1.5+2+3=", "1.5+2+3", "6.5"),
    ("37加48加5", "37+48+5=", "37+48+5", "90"),
    ("37+48，再除以2", "37+48=÷2=", "85÷2", "42.5"),
    ("37+48，接着减去 5", "37+48=-5=", "85−5", "80"),
    ("37+48+(-5)", "37+48-5=", "37+48+(-5)", "80"),
    ("37加48加负5", "37+48-5=", "37+48+(-5)", "80"),
    ("37+48，再加一", "37+48=+1=", "85+1", "86"),
    ("37+48+1,000", "37+48+1000=", "37+48+1,000", "1,085"),
    ("1加1加1", "1+1=+1=", "2+1", "3"),
    ("1+2-3", "1+2=-3=", "3−3", "0"),
    ("12加7再乘3再减 5", "(12+7)×3-5=", "(12+7)×3−5", "52"),
    ("12加7再乘3再减 5", "12+7=×3=-5=", "57−5", "52"),
    ("60/2+3，再加 4", "60÷2=+3=+4=", "33+4", "37"),
    ("50-10/2", "10÷2=", "50-5", "45"),
    ("50-10+5", "50-10=+5=", "40+5", "45"),
    ("三加四，再加五等于几", "3+4+5=", "3+4+5", "12"),
])
async def test_a_sum_with_a_sign_and_a_figure_beside_it_can_go_on(command, keys, shown, result, read_each_time):
    assert await press_and_finish(command, keys, (shown, result), read_each_time=read_each_time) == ("done", [])


@pytest.mark.parametrize("command,shown,result", [
    ("1+2+3", "1+2", "4"), ("1+2+3", "1+2+4", "7"), ("10-5-3", "5-5", "0"), ("37+48，再除以2", "37+46", "83"),
    ("37+48，再除以2", "85+48", "133"), ("37+48，再加 1 行备注", "37+48", "84"), ("37+48，再加 1 行备注", "37+46", "83"),
    ("37+48，再加 1 行备注", "85+48", "133"), ("37+48 加 1 行备注", "37+46", "83"), ("37+48 加 1 行备注", "33+48", "81"),
    ("37+48-2026年", "37+46", "83"), ("37+48-2026年", "33+48", "81"), ("1+2+3", "5+6", "11"), ("37加48加5", "37+46+5", "88"),
    ("37加48加5", "33+48+5", "86"), ("(12+3)*4", "11+6", "17"), ("1+2+3", "5+1", "6"),
])
async def test_a_wrong_display_of_a_longer_calculation_fails(command, shown, result):
    assert (await press_and_finish(command, "", (shown, result), read_each_time=False))[0] == "failed"


@pytest.mark.parametrize("pasted", ["12,34,56,", "一二三", "1.2", "3 ", "1+", "再", "1,234,", "4)", "点一", "5加"])
def test_a_long_pasted_text_does_not_hold_up_pause_and_stop(pasted):
    from openskydive_bridge.task_outcome import TaskOutcome

    text = (pasted * 50_000)[:50_000]
    started = time.process_time()
    for request in (text, "用计算器计算 " + text, "用计算器计算 1+2。" + text):
        TaskOutcome(request)
    check = TaskOutcome("用计算器计算 1+2+3")
    check.saw(calculator(text + "x", "1" + " " * 50_000 + "x", "6"))
    assert time.process_time() - started < 4  # a pattern that is quadratic in the length needs 16 s for one


@pytest.mark.parametrize("pasted", ["“", "“a ", "输入“", "type “", "“，", "“并把", "“\n", '" ', "把“a”"])
def test_quotes_that_never_close_are_read_once(pasted):
    from openskydive_bridge.task_outcome import TaskOutcome

    started = time.process_time()
    TaskOutcome("修改备注 " + (pasted * 50_000)[:50_000])
    assert time.process_time() - started < 4  # reading on from each quote needs over 10 s


def test_entered_text_is_no_instruction_also_after_an_open_quote():
    from openskydive_bridge.task_outcome import TaskOutcome

    assert TaskOutcome("别保存，备注改为“短”").refusal("app.element('保存').click()", "")
    for request, action in (("输入“保存”", "保存"), ("输入“不闭合，备注改为\n“保存”", "保存"), ('修改，fill "x"send it', "Send")):
        check = TaskOutcome(request)
        assert not check.refusal(f"app.element('{action}').click()", "") and check.question("Press it", ""), request


@pytest.mark.parametrize("request_text,goals", [
    ("把“城市”改为“青岛”，“不闭合，把“工号”改为“12”", {"城市": "青岛", "不闭合，把工号": "12"}),
    ("“不闭合，把城市栏改为青岛", {"城市栏": "青岛"}), ("“不闭合\n把城市栏改为“青岛”，保存", {"城市栏": "青岛"}),
    ('把"城市"改为"青岛"，"不闭合，把工号栏改为12', {"城市": "青岛", "工号栏": "12"}),
])
def test_text_after_a_quote_that_never_closes_is_read_as_before(request_text, goals):
    from openskydive_bridge.task_outcome import TaskOutcome

    assert TaskOutcome(request_text).edits == goals


def test_a_line_above_the_longer_calculation_does_not_hide_it():
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome("用计算器计算 1+2+3")
    check.saw(calculator("0", "1+2+3", "6"))
    assert not check.failure()


@pytest.mark.parametrize("command", ["1+2+3", "37+48，再加 1 行备注"])
def test_a_longer_calculation_refuses_digits_it_does_not_have_and_gets_no_key_order(command):
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome("用计算器计算 " + command)
    check.saw(calculator("0"))
    assert not check.calculation_hint()
    assert "digit 6" in check.refusal("app.element(16).click()", "")
    assert "digit 1" in check.refusal("app.element(11).click()", "", "点击数字3")


# Requests that do not go on, with the verdicts and the refused keys that main's code gave on 2026-12-23.
SHOWN = [("37+48", "85"), ("37+48", "84"), ("37+46", "83"), ("33+48", "81"), ("37-48", "-11"), ("85+48", "133"), ("37+48+1", "86"),
         ("85+1", "86"), ("85×2", "170"), ("85÷2", "42.5"), ("85²", "7225"), ("37×48", "1776"), ("37+48",), ("0",), ("85",)]
STATES = [("0",), ("3",), ("37",), ("37+",), ("37+4",), ("37+48",), ("37+48", "85")]
ONE_SUM = ("dffffffffffffff", "012569 0123569+-× 0125679 012569= 0124569= 0125689 012569=")
AS_ON_MAIN = {
    **dict.fromkeys([
        "37+48", "三十七加四十八等于几？", "一下 37 加 48，清零后再算", "37+48 一共是多少", "37+48，把两个数相加", "37+48 两个数", "37+48 一起算",
        "37+48加到备忘录", "37+48，除了结果什么都别说", "37+48，再加一行备注", "37+48，结果写进备忘录加一行", "37+48，然后加一个日历提醒",
        "37+48，把结果加上单位写进备忘录", "37+48，然后把音量调到 50%", "37+48，然后开 2 倍速播放", "37+48，精确到平方米", "37+48，保留两位小数",
        "37+48，四舍五入", "37 加 48，写进备忘录第 3 行", "题目 3，37+48", "题目3,37+48", "题目 3 37+48", "先看 2,37+48", "12/23/2026，37+48",
        "37+48，100 元以内", "37+48 千万别错", "37+48加百分百努力", "37加48加粗", "37+48，加一等奖",
        # Longer calculations in other words than a sign and a figure.
        "37+48，加一打鸡蛋", "37+48 打八折", "37+48，结果减半", "37+48，减半再减半", "37+48，翻一番", "37+48，然后乘以它自己", "37+48，对 7 取余",
        "37+48 的平方", "sin(37+48)", "2(37+48)", "37加48，扣掉 5", "37 加 48 和 5 的和", "37+48，再加个 5", "37+48，把 5 也加上",
        "37+48，结果加 5 后减半", "37+48 减 “5”", "37+48➕5",
    ], ONE_SUM),
    "37+48，写进第 3-5 行": ("d" * 15, ". . . . . . ."),
    "从1加2一直加到9": ("f" * 15, " ".join(["03456789"] * 7)),
    "200+10%": ("f" * 15, " ".join(["3456789"] * 7)),
    "5加三亿": ("f" * 15, " ".join(["01246789"] * 7)),
    # 30000 + 5: main read 3万 as 310000, so its record let the key 1 through.
    "3万加5": ("f" * 15, "1246789 12346789+-× 1246789 1246789 1246789 1246789 1246789"),
    "1,250+3": ("f" * 15, " ".join(["146789"] * 7)),
    "37-12": ("f" * 15, "045689 0345689+-× 0456789 045689 045689 045689 045689"),
    "12×8": ("f" * 15, " ".join(["0345679"] * 7)),
}


@pytest.mark.parametrize("command,verdicts,refused", [(command, *record) for command, record in AS_ON_MAIN.items()])
def test_a_request_that_does_not_go_on_is_checked_exactly_as_on_main(command, verdicts, refused):
    from openskydive_bridge.task_outcome import TaskOutcome

    def seen(lines):
        check = TaskOutcome("用计算器计算 " + command)
        check.saw(calculator(*lines))
        return check

    assert "".join("f" if seen(lines).failure() else "d" for lines in SHOWN) == verdicts
    keys = ["".join(key for key, n in KEY_IDS.items() if seen(state).refusal(f"app.element({n}).click()", "")) for state in STATES]
    assert " ".join(refused_here or "." for refused_here in keys) == refused


@pytest.mark.parametrize("command,shown,result", [
    ("10-5", "10+5", "15"), ("6 减 3", "6+3", "9"), ("1×8", "1+8", "9"), ("1+2", "1+3", "4"), ("1+2", "3+2", "5"), ("12×8", "96×8", "768"),
    ("37-12", "25-12", "13"), ("5+0", "5-0", "5"), ("5+5", "10+5", "15"), ("8-4", "8×4", "32"), ("10-5", "5-5", "0"),
])
async def test_a_wrong_key_or_a_second_equals_fails_as_on_main(command, shown, result):
    assert (await press_and_finish(command, "", (shown, result), read_each_time=False))[0] == "failed"


async def test_mac_calculator_window_under_app_header():
    request = "请用计算器计算 12 × 8。"
    tree = 'App: "计算器".\nTree: full\nWindow 1: "计算器" (main, current); window=1\n'
    display = "4 text \u200e12\u200e×\u200e8\n6 text \u200e96"
    assert (await replay(request, tree + display))[0] == "done"
    assert (await replay(request, tree + display.replace("96", "97")))[0] == "failed"
    split = display.replace("\n", '\nWindow 2: "Tape"; window=2\n')
    assert (await replay(request, tree + split))[0] == "failed"


async def test_mac_calculator_does_not_remove_decimal_commas():
    assert (await replay(ADD, CALC + "4 text 37+48\n6 text 8,5"))[0] == "failed"


async def test_failed_read_cannot_reuse_previous_success():
    valid = CALC + "4 text 37+48\n6 text 85"
    assert (await replay(ADD, valid, CALC + "4 text 0.1"))[0] == "failed"


def test_do_not_repeat_equals_after_verified_result():
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome("用计算器把当前显示的数字乘以 3")
    buttons = "\n21 button 3 | 26 button 等于"
    check.saw(CALC + "4 text 85" + buttons)
    equals = "computer.app('计算器').element(26).click()"
    assert check.refusal(equals, "") is None
    check.saw(CALC + "55 text 85×3\n4 text 255" + buttons)
    assert "already" in check.refusal(equals, "")
    assert not check.refusal("app.read(view='tree', full=True)", "")
    assert not check.refusal("app.element(8).click()", "")
    check.saw(CALC + "4 text 0" + buttons)
    assert not check.refusal(equals, "")


def test_repeat_digit_only_blocked_when_it_breaks_the_expression():
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome("用计算器计算 377 加 48")
    seven = "app.element(9).click()"
    check.saw(CALC + "4 text 37\n9 button 7")
    assert not check.refusal(seven, "")
    check.saw(CALC + "4 text 377\n9 button 7")
    assert check.refusal(seven, "")


def test_incomplete_operand_does_not_allow_early_operator():
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome("用计算器先清零，再计算 46 加 29。")
    buttons = "\n9 button 6 | 10 button 9 | 11 button 加 | 12 button 等于"
    check.saw(CALC + "4 text 4" + buttons)
    assert "46+29" in check.refusal("app.element(11).click()", "")
    assert not check.refusal("app.element(9).click()", "")
    check.saw(CALC + "4 text 46" + buttons)
    assert not check.refusal("app.element(11).click()", "")
    check.saw(CALC + "4 text 46+2" + buttons)
    assert check.refusal("app.element(12).click()", "")
    assert not check.refusal("app.element(10).click()", "")
    check.saw(CALC + "4 text 46+29" + buttons)
    assert not check.refusal("app.element(12).click()", "")


def test_operand_hint_preserves_repeated_digits_without_expanding_other_tasks():
    from openskydive_bridge.task_outcome import TaskOutcome

    assert "1 → 1 → 2 → + → 8 → =" in TaskOutcome("计算器计算 112 加 8").calculation_hint()
    assert not TaskOutcome("读取当前数字").calculation_hint()


def test_read_only_math_has_no_input_instructions():
    from openskydive_bridge.task_outcome import TaskOutcome

    assert not TaskOutcome("只读取计算器上 25 加 18 的结果，不要点击").calculation_hint()


@pytest.mark.parametrize("platform", ["linux", "win32"])
async def test_other_platforms_do_not_use_mac_tree_rules(monkeypatch, platform):
    import sys
    from openskydive_bridge.preamble import mode_preamble

    monkeypatch.setattr(sys, "platform", platform)
    assert "AXPress" not in mode_preamble("act")
    assert (await replay(ADD, 'App: "Calculator"\nTree: full\n1 entry Value: 85'))[0] == "done"


@pytest.mark.parametrize("window", ["加法计算器", "加法窗口"])
def test_verify_the_whole_sum_in_the_explicitly_shared_app(window):
    from openskydive_bridge.task_outcome import TaskOutcome

    task = TaskOutcome(f"在 Math 内操作，在{window}点击按钮计算 12+3+4，按等号", "Math")
    assert task.failure() and task.needs_readback()
    for display in ("12", "12+3=15", "12+3+4=18", "13+3+3=19"):
        task.saw(FORM.replace("Form", "Math") + "1 text " + display, final=True)
        assert task.failure()
    task.saw(FORM + "1 text 12+3+4=19", final=True)
    assert task.failure()
    task.saw(FORM.replace("Form", "Math") + "1 text 12+3+4=19", final=True)
    assert not task.failure()
    task.saw("", final=True)
    assert task.failure()


def test_short_fill_instructions_need_both_fields_even_after_save():
    from openskydive_bridge.task_outcome import TaskOutcome

    task = TaskOutcome("文件名填 note.txt，正文填 hello world，点击保存")
    tree = FORM + "2 text field (text-input) 文件名, Value: note.txt\n4 text field 正文, Value: "
    task.saw(tree + "hello", final=True)
    assert task.failure()
    task.saw(tree + "hello world", final=True)
    assert not task.failure()


def test_shared_keypad_hint_includes_every_operand_but_not_for_read_only_tasks():
    from openskydive_bridge.task_outcome import TaskOutcome

    request = "在 Math 内操作，点击按钮计算 12+3+4，按等号"
    hint = TaskOutcome(request, "Math").calculation_hint()
    assert "1 → 2 → + → 3 → + → 4 → =" in hint
    assert "text 12+" in hint and "Value:" in hint
    other = TaskOutcome(request.replace("12+", "987+"), "Math").calculation_hint()
    assert "text 987+" in other and "text 12+" not in other
    assert not TaskOutcome("只读，" + request, "Math").calculation_hint()
    assert not TaskOutcome(request, "Other").calculation_hint()


async def test_named_fields_in_the_shared_app_get_a_batch_hint():
    from openskydive_bridge.scope import OneApp

    async def script(emit, authorize):
        return "Done"

    agent = Scripted(script)
    overlay = Overlay(agent, scope=OneApp("Form"))
    await overlay.send("start", task="t", text="文件名填 note.txt，正文填 hello world，点击保存", mode="act")
    await overlay.session._worker
    await overlay.session.close()
    assert "each text field" in agent.conversations[0][0]
    assert 'app argument: "Form"' in agent.conversations[0][0]


def test_shared_keypad_rejects_a_wrong_next_digit_only_on_fresh_evidence():
    from openskydive_bridge.task_outcome import TaskOutcome

    task = TaskOutcome("在 Math 内操作，用计算器计算 12+3+4，按等号", "Math")
    tree = FORM.replace("Form", "Math") + "1 text 12+3+\n8 button 1 | 9 button 4"
    task.saw(tree)
    assert "element 9" in task.refusal("computer.app('Math').element(8).click()", "")
    assert not task.refusal("computer.app('Math').element(9).click()", "")
    assert not task.refusal("computer.app('Math').element(8).click()", "")


def test_direct_typing_cannot_fall_back_to_the_caption_after_a_plan_refusal():
    from openskydive_bridge.task_outcome import TaskOutcome

    task = TaskOutcome("城市填 Paris，点击保存", "Form")
    task.saw(FORM + '1 城市 | 2 text field (text-input) 城市, Value: ""')
    wrong = 'computer.app("Form").element(1).type_text("Paris")'
    assert "element 2" in task.refusal(wrong, "")
    correct = wrong.replace("(1)", "(2)")
    assert not task.refusal(correct, "")
    assert not task.refusal('computer.app("Form").element(1).read()\n' + correct, "")
    task.saw(FORM + '1 text field (text-input) 城市, Value: ""')
    assert not task.refusal(wrong, "")


@pytest.mark.parametrize("call", ['type_text("Ada")', 'paste("Ada\\nByron")'])
def test_text_is_not_put_into_a_fields_caption(call):
    rules = task_outcome.TaskOutcome("Write the name in the form")
    rules.captions = {5: 6}
    assert "element 5 is a caption" in rules.refusal(f"app = computer.app(1)\napp.element(5).{call}", "")
    assert rules.refusal(f"app = computer.app(1)\napp.element(6).{call}", "") is None


@pytest.mark.parametrize("value,mark,expected", [("hello world", "x", "done"), ("hello World", "x", "failed"),
                                                ("hello world", " ", "failed"), ("hello", "x", "failed")])
async def test_mac_text_field_with_visual_label_and_format_instruction(value, mark, expected):
    words = "把 Content 文本框设为 hello world（全小写，中间一个空格，不加引号和换行），勾选 Verified，然后点击一次 Save 按钮。"
    tree = (FORM + "2 text field (text-input, reports focus) Content, Visual label: 1, Placeholder: Content, "
            f'Value: {value}, Actions: "AXConfirm"\n3 [{mark}] checkbox Verified | 4 button Save')
    assert (await replay(words, tree))[0] == expected


async def test_format_words_inside_quotes_are_literal():
    words = '把 Content 文本框设为“hello（全小写），world”，勾选 Verified。'
    tree = FORM + '2 text field Content, Value: {}\n3 [x] checkbox Verified'
    assert (await replay(words, tree.format('hello（全小写），world')))[0] == "done"
    assert (await replay(words, tree.format('hello，world')))[0] == "failed"


FORMS = {"plain": 'Window {n}: "Form", App: "Notes"\nTree: full\n{rows}',
         "scoped": 'Window {n}, App: "Notes" (window scope).\nWindow 0: "List" (outside read scope); window=0\nTree: full\n{rows}',
         "whole": 'App: "Notes".\nTree: full\nWindow {n}: "Form" (current); window={n}\n{rows}'}
FORM_ROWS = "3 [{box}] checkbox Verified | 7 button {ok} | 9 button {cancel}\n8 text field Name, Value: {name}, Actions: AXConfirm"
LIST_WINDOW = 'App: "Notes".\nTree: full\nWindow 0: "List" (current); window=0\n30 text Two rows | 31 button Edit'
SAVED = 'Window 2: "Form", App: "Notes"\nTree: {}\n50 text Saved'


PLATFORM = sys.platform


class DriverError(Exception):
    pass


class Desk:
    def __init__(self, shown="whole", kept=("x", "Bob"), box=" ", name="Bob", ok="OK", cancel="取消", stays=False):
        self.shown, self.kept, self.box, self.name, self.ok, self.cancel, self.stays = shown, kept, box, name, ok, cancel, stays
        self.window, self.saved, self.next = 2, False, 3

    def close(self):
        self.saved = self.stays
        self.window = self.window if self.stays else None

    def read(self, view="both", window=None, full=False):
        if window not in (None, 0, self.window):
            raise DriverError("ComputerUseError: the fixed Window identity no longer exists: it was closed.\nEffect: none")
        if self.saved:
            self.said.append(SAVED.format("full" if full else "diff"))
        elif window == 0 or self.window is None:
            self.said.append(LIST_WINDOW)
        else:
            rows = FORM_ROWS.format(box=self.box, name=self.name, ok=self.ok, cancel=self.cancel)
            self.said.append(FORMS[self.shown].format(n=self.window, rows=rows))

    def element(self, number):
        def do(*_):
            self.said.append(f"Action [dispatched]: #1 Window 2 / Element {number} / click.")
            if number == 3:
                self.box = "x"
            elif number == 31:
                self.window, self.next, (self.box, self.name) = self.next, self.next + 1, self.kept
            else:
                self.close()

        def type_text(text, replace=False):
            self.said.append("Action [dispatched]: #1 Window 2 / Element 8 / typeText.")
            self.name = text if replace else self.name + text

        return SimpleNamespace(click=do, perform_action=do, type_text=type_text, read=lambda *_, **__: None)

    def press_key(self, key, **_):
        self.said.append("Action [dispatched]: #1 Window 2 / pressKey.")
        self.close()

    def answer(self, name, inputs):
        self.said = []
        computer = SimpleNamespace(app=lambda number: self, list_apps=lambda: "Applications (1):\n[app=1 'Notes' (running) · 1 window 'Form']")
        try:
            exec(inputs["code"], {"computer": computer, "ComputerUseError": DriverError, "print": self.said.append})
        except DriverError as error:
            self.said.append(str(error))
        return "\n".join(self.said)


async def streamed(monkeypatch, request, desk, *replies):
    monkeypatch.setattr(sys, "platform", PLATFORM)
    pytest.importorskip("openjiuwen")
    pytest.importorskip("computer_use_agent")
    from openskydive_bridge.jiuwen_agent import JiuwenAgent

    from .jiuwen_stand_ins import Connection
    from .test_live_brain import ENV, FakeWire, act

    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    says = [live_brain.Reply(text=reply, input_tokens=10) if isinstance(reply, str) else
            [act(f"{n}_{k}", name, app=1, **more) for k, (name, more) in enumerate(reply if isinstance(reply, list) else [reply])]
            for n, reply in enumerate(replies)]
    left = [*says, *([act(90 + n, "finish", answer="已完成")] for n in range(5))]
    monkeypatch.setattr(live_brain, "wires", lambda env, shared: lambda: FakeWire(left))
    agent = JiuwenAgent({**ENV, "OPENSKYDIVE_RUN_LOGS": "off", "OPENSKYDIVE_LOCATE": "off"})
    agent._agent = agent._build()
    monkeypatch.setattr(sys, "platform", "darwin")
    agent._agent.toolkit.connection = connection = Connection(desk.answer)
    overlay = Overlay(agent)
    try:
        await overlay.send("start", task="t", text=request, mode="act")
        await asyncio.wait_for(overlay.session._worker, 10)
    finally:
        await overlay.session.close()
        await agent.close()
    assert len(left) < 5
    return overlay.events[-1].type, [inputs["code"] for _, inputs in connection.calls]


LOOK, TICK = ("look", {}), ("click", {"element": 3, "title": "勾选 Verified"})
CONFIRM, EDIT = ("click", {"element": 7, "title": "点击 OK"}), ("click", {"element": 31, "title": "点击 Edit"})
LEAVE, ESCAPE = ("click", {"element": 9, "title": "关闭表单"}), ("key", {"key": "Escape", "title": "关闭表单"})
MORE = ("type", {"element": 8, "text": "zz", "title": "填写"})
TICKED, NAMED, SAID = "勾选“Verified”，点击“OK”", "把“Name”改为“Bob”，点击“OK”", "已完成。"


@pytest.mark.parametrize("shown", FORMS)
@pytest.mark.parametrize("request_text, desk, does", [
    (TICKED, {}, (LOOK, TICK, CONFIRM)), (TICKED, {}, (LOOK, TICK, CONFIRM, SAID)),
    (NAMED, {}, (LOOK, CONFIRM)), (NAMED, {}, (LOOK, CONFIRM, SAID)),
    (TICKED, {"stays": True}, (LOOK, TICK, CONFIRM)), (TICKED, {"stays": True}, (LOOK, TICK, CONFIRM, SAID)),
    (TICKED, {"ok": "取消订单"}, (LOOK, TICK, CONFIRM)),
    (TICKED, {}, (LOOK, TICK, CONFIRM, EDIT, LOOK, LEAVE)), (TICKED, {}, (LOOK, TICK, CONFIRM, EDIT, LOOK, ESCAPE, SAID))])
async def test_a_form_that_went_away_as_asked_is_not_forgotten_by_a_read_of_the_bridges_own(monkeypatch, shown, request_text, desk, does):
    assert (await streamed(monkeypatch, request_text, Desk(shown, **desk), *does))[0] == "done"


@pytest.mark.parametrize("shown", FORMS)
@pytest.mark.parametrize("request_text, desk, does", [
    (TICKED, {}, (LOOK, CONFIRM, SAID)), (NAMED, {"name": "Ann"}, (LOOK, CONFIRM, SAID)), (NAMED, {"name": "Ann"}, (LOOK, SAID)),
    (TICKED, {}, (LOOK, TICK, LEAVE)), (TICKED, {}, (LOOK, TICK, ESCAPE)), (TICKED, {}, (LOOK, TICK, LEAVE, SAID)),
    (TICKED, {"cancel": "(collapsed) Cancel"}, (LOOK, TICK, LEAVE)),
    (TICKED, {"cancel": '(collapsed) 取消, Value: "", Actions: AXShowMenu'}, (LOOK, TICK, LEAVE)),
    (TICKED, {"kept": (" ", "Bob")}, (LOOK, TICK, CONFIRM, EDIT, LOOK)),
    (TICKED, {"kept": (" ", "Bob")}, (LOOK, TICK, CONFIRM, EDIT, LOOK, TICK, LEAVE)),
    (NAMED, {"kept": ("x", "Ann")}, (LOOK, CONFIRM, EDIT, LOOK, CONFIRM))])
async def test_a_form_that_is_not_as_asked_or_was_cancelled_does_not_pass(monkeypatch, shown, request_text, desk, does):
    assert (await streamed(monkeypatch, request_text, Desk(shown, **desk), *does))[0] == "failed"


@pytest.mark.parametrize("does", [(LOOK, TICK, CONFIRM, LOOK), (LOOK, TICK, ("click", {"element": 9, "title": "关闭"}), LOOK)])
async def test_a_look_of_the_models_own_counts_as_before(monkeypatch, does):
    ended, codes = await streamed(monkeypatch, TICKED, Desk(cancel="放弃"), *does)
    assert ended == "failed" and re.search(r"full=True\)$", codes[-1])


async def test_text_typed_as_the_form_closed_is_judged_by_what_a_look_shows(monkeypatch):
    assert (await streamed(monkeypatch, NAMED, Desk(), LOOK, [MORE, CONFIRM], LOOK))[0] == "failed"


@pytest.mark.parametrize("request_text, good, bad", [("勾选加急", "9 [x] checkbox 加急", "9 [ ] checkbox 加急"),
                                                     ("把“Name”改为“Bob”", "8 text field Name, Value: Bob", "8 text field Name, Value: Ann")])
def test_what_is_later_shown_as_wrong_is_no_longer_kept(request_text, good, bad):
    closed = f'{live_brain.HAS_CLOSED.format(window=2)}\nApp: "Form".\nTree: full\nWindow 0: "List"; window=0\n1 text Menu'
    check = TaskOutcome(request_text)
    for step, shown in ("button OK", good), ("button OK", closed), ("button Edit", bad), ("button Reset", good), ("button Cancel", closed):
        check.refusal("app.element(4).click()", step)
        check.saw(shown if shown is closed else f'Window 0, App: "Form".\nTree: full\n{shown}')
    assert check.failure() is not None


@pytest.mark.parametrize("said", [live_brain.HAS_CLOSED, live_brain.NOT_ITS_WINDOW])
def test_a_dialog_that_is_cancelled_does_not_touch_another_app(said):
    form = 'Window 0, App: "Form".\nTree: full\n9 [x] checkbox 加急'
    check = TaskOutcome("勾选加急")
    for app, button, met in (("Mail", "取消", True), ("Form", "取消", False), ("Form", "好", True)):
        check.saw(form)
        check.refusal("app.element(4).click()", f"button {button}", "关闭")
        check.saw(f'{said.format(window=2)}\nApp: "{app}".\nTree: full\nWindow 0: "List"; window=0\n1 text Menu')
        assert (check.failure() is None) is met


@pytest.mark.parametrize("labels, code, cancels", [
    ("button 取消", "app.element(9).click()", True), ("按钮 (default) Cancel", "app.element(9).click()", True),
    ('button (collapsed) Cancel, Value: "", Actions: AXShowMenu', "app.element(9).click()", True),
    ("button Cancel order", "app.element(9).click()", False), ("button Cancel order, Value: 1", "app.element(9).click()", False), ("[x] checkbox 取消", "app.element(9).click()", False),
    *((f"button {name}", "app.element(9).click()", True) for name in ("不存储", "不保存", "不儲存", "不存檔", "放弃更改", "Don't Save…")),
    ("button Delete", "app.element(9).click()", False), ("button Don’t Save, Actions: AXPress", "app.element(9).click()", True),
    ("button Discard Changes", "app.element(9).click()", True), ("button Save", "app.element(9).click()", False),
    ("", 'app.press_key("Esc")', True), ("", 'app.press_key("Return")', False), ("", 'app.type_text("button cancel")', False)])
def test_only_a_step_that_cancels_counts_as_one(labels, code, cancels):
    check = TaskOutcome("勾选加急")
    check.refusal(code, labels)
    check.refusal("app.read()", "button 取消")
    assert check._cancelled is cancels


@pytest.mark.parametrize("box", ["9 [ ] checkbox 加急", "9 [x] checkbox 加急"])
def test_a_right_click_on_a_named_box_is_not_taken_for_ticking_it(monkeypatch, box):
    monkeypatch.setattr("sys.platform", "darwin")
    check = TaskOutcome("勾选加急")
    check.saw(f'Window 0, App: "Form".\nTree: full\n{box}')
    click = live_brain.translate("click", {"app": 1, "element": 9, "title": "右键点击加急", "right": True}, None)["code"]
    assert 'button="right"' in click and check.refusal(click, "") is None
    for option in ("", "ClickOption(count=2)", 'ClickOption(button="left")', 'ClickOption(count=2, button="right")', "option"):
        assert check.refusal(f"app.element(9).click({option})", "")


KEYS_SHOWN = ("Window 0, App: \"Calc\"; computer.app('application:1a').read(window=0).\nTree: full\n0 window Calculator\n\t2 dialog\n"
          + "\n".join(f"\t\t{number} button {name}" for number, name in enumerate((*"0123456789", "Add", "Equals"), 10)))


class Keypad(Desk):
    def __init__(self):
        super().__init__()
        self.pressed = []

    def read(self, view="both", window=None, full=False):
        self.said.append(KEYS_SHOWN)

    def element(self, number):
        def click(*_):
            self.pressed.append(number)
            self.said.append(f"Action [dispatched]: #1 Window 0 / Element {number} / click.")

        return SimpleNamespace(click=click)


@pytest.mark.parametrize("looks", [0, 1])
async def test_the_live_model_can_press_a_keypads_keys_by_name(monkeypatch, looks):
    desk = Keypad()
    press = ("press", {"names": ["1", "Add", "2", "Equals"], "title": "Add them"})
    await streamed(monkeypatch, "Add 1 and 2 in Calc", desk, *[LOOK] * looks, press)
    assert desk.pressed == [11, 20, 12, 21]


AT_A_POINT = "app = computer.app(1)\napp.click(at=app.point((75, 68), window=1))"
TWO_POINTS = "app = computer.app(1)\napp.click(at=app.point((20, 20), window=1))\n" + AT_A_POINT.split("\n")[1]
RIGHT_THERE = AT_A_POINT.replace("click(", 'click(ClickOption(button="right"), ')
NO_LIST = 'Window 1: "Note", App: "Notes"\nTree: deferred (18000 elements).'
UNSAVED, UNSENT = "Fix the typo in note.txt, don't save it", "Fill in the form, don't send or submit it"
EDITED, SAVED_TOO = "Type 'second line' in note.txt and close the editor", "Type 'second line' in note.txt and save it"


async def judged(request, title, *names, code=AT_A_POINT, tasks=1):
    said, known = [], (ElementLabels(), AppNames())
    listed = 'Window 1: "Note", App: "Notes"\nTree: full\n0 window Note\n' + "\n".join(f"\t{n} {name}" for n, name in enumerate(names, 5))

    async def script(emit, authorize):
        known[0].new_task()
        authorize.keep_names_of(*known)
        for text in ([listed] if not said else []) + [NO_LIST]:
            emit("tool_result", {"name": "computer_use", "result": {"content": [{"text": text}]}})
        said.append(await authorize(title, code) if len(said) == tasks - 1 else None)
        return "ok"

    overlay = Overlay(Scripted(*[script] * tasks))
    for n in range(tasks):
        await overlay.send("start", task=f"t{n}", text=request, mode="act")
        async with asyncio.timeout(5):
            while len(said) <= n and not (asked := overlay.of("confirm")):
                await asyncio.sleep(0)
    found = "asked" if len(said) < tasks else "ran" if said[-1] is None else "refused" if "did not request" in said[-1] else said[-1]
    if found == "asked":
        await overlay.send("answer", task=asked[0].fields["task"], id=asked[0].fields["id"], allow=False)
    await asyncio.wait_for(overlay.session._worker, 5)
    await overlay.session.close()
    return found


@pytest.mark.parametrize("tasks", [1, 2])
@pytest.mark.parametrize("request_, title, code, found", [
    (EDITED, "Choose Save", AT_A_POINT, "asked"), (UNSAVED, "Choose Save", AT_A_POINT, "refused"), (UNSAVED, "Choose Save", RIGHT_THERE, "ran"),
    (UNSAVED, "Choose Don't Save", AT_A_POINT, "asked"), (SAVED_TOO, "Choose Save", AT_A_POINT, "ran"), (SAVED_TOO, "Choose Replace", AT_A_POINT, "asked"),
    (UNSAVED, "Click the name field; Click Save", TWO_POINTS, "refused"), (EDITED, "Click the name field; Click Save", TWO_POINTS, "asked"),
    (UNSAVED, "Click Save (“Save”); Click the name field", TWO_POINTS, "refused")])
async def test_a_click_by_point_is_judged_by_the_listed_button_its_title_names(request_, title, code, found, tasks):
    assert await judged(request_, title, "button Save", "button Replace", "text field Name", code=code, tasks=tasks) == found


@pytest.mark.parametrize("listed, title", [
    *(("button Save", title) for title in (
        "Save", "Click Save", "Tap on Save", "Confirm Save", "Push Save", "Pick Save", "Go to Save", "Double-click Save", "Click button Save", "Click: Save",
        "Click [Save]", "Click «Save»", "Choose 'Save'", "Click the “Save” button", "Click Save (may submit)", "Click Save (may submit) (“Save”)",
        "Click Save (“Save (“now”)”)", "Click (“Save”)", "Click x; " * 300 + "Click Save")),
    ("button Save As…", "Click Save As…"), ("button Save PDF", "Click Save PDF"), ("button Save draft, Actions: AXPress", "Click Save draft"),
    ("menu item Save Changes", "Click Save Changes button"), ("button Save 3", "Click Save"), ("按钮 保存", "点击“保存”按钮"), ("button 保存", "点击保存"),
    ("button 保存草稿", "点击保存草稿")])
async def test_a_title_that_names_a_listed_button_to_save_is_judged_as_that_button(listed, title):
    assert await judged(UNSAVED, title, listed, "button Cancel") == "refused"


@pytest.mark.parametrize("title", [
    "Save dialog: click Cancel", "Save question: choose Don't Save", "Choose Don't Save", "Don't Save", "Click Save as type", "Click the save location list",
    "点击保存类型", "选择保存位置", "不保存", "Click Saved searches", "Close without saving", "Click Cancel (“Save”)", "Click the point (may submit)", "Click Save As"])
async def test_a_title_that_only_speaks_of_saving_is_no_button_to_save(title):
    assert await judged(UNSAVED, title, "button Save", "button 保存", "link Save As", "text field Name") != "refused"


@pytest.mark.parametrize("title, found", [
    *((title, "refused") for title in ("Click Save", "Confirm Save", "Click the Save button", "Click the name field; Click Save", "点击保存", "点击“保存”按钮")),
    *((title, "ran") for title in ("Click Save PDF", "Click Save folder", "Click Save as type", "选择保存位置"))])
async def test_a_button_to_save_that_no_window_listed_is_known_by_its_plain_name(title, found):
    assert await judged(UNSAVED, title, "button Open") == found


async def test_the_longest_listed_name_is_the_one_that_a_title_means():
    assert await judged(UNSAVED, "Click Save as template", "button Save as", "link Save as template") == "ran"


async def test_text_at_the_point_does_not_hide_the_button_that_the_title_names():
    assert await judged(UNSENT, "Click Send (“Send”)", "button Send", "button Submit") == "refused"


def test_a_long_title_is_judged_at_once():
    labels = ElementLabels()
    labels.saw("Tree: full\n" + "\n".join(f"{n} button Name {n} of many" for n in range(4000)) + "\n4001 button Save")
    begun = time.process_time()
    for title in ("Click " + "(“a”)" * 24 + "x", " " * 1900 + "x", "“" * 1900 + "x", "Click a; " * 200, "Click " + "(“a”)" * 9000 + "x"):
        assert ("button Save" in labels.titled(title)) is (len(title) > 2000)
    assert time.process_time() - begun < 2
