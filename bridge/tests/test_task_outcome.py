"""Replay observed accessibility states without using a desktop."""
import asyncio

import pytest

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
    code = "save_button = app.element(12)\nsave_button.click()"
    _, denied = await replay("把备注替换为巴黎", FORM + "12 button 保存", code=code)
    assert denied[0] and "save" in denied[0].lower()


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
    ("把备注栏改为“保存”", "app.press_key('cmd+s')"),
    ("修改备注，不要保存", "app.press_key(key='cmd+s')"),
    ("修改备注并保存，但不提交", "app.element(13).click()"),
    ("填写编号", "button = app.element(14)\nbutton.click()"),
    ("Edit the note, don't save", "app.press_key('cmd+shift+s')"),
    ("Edit the note", "app.element('Submit').click()"),
    ("保存修改，但不要覆盖", "app.element('覆盖').click()"),
    ("填写备注，不要发送", "app.element('发送').click()"),
    ("修改备注，不要提交或发送", "app.element(14).perform_action('AXPress')"),
    ("只填写，不要保存、提交或发送", "app.element(14).click()"),
    ("Edit only, do not save or submit", "app.element('Submit').click()"),
    ("勾选加急", "app.element(12).click()"),
    ("将配送方式切换到快递", "app.element(13).click()"),
    ("修改备注并保存，不要提交", "app.element('保存并提交').click()"),
    ("Edit and save", "app.element('Save and submit').click()"),
])
def test_edits_do_not_imply_other_actions(text, code):
    from openskydive_bridge.task_outcome import TaskOutcome

    check = TaskOutcome(text)
    check.saw(FORM + "12 button 保存 | 13 button 提交 | 14 button 发送")
    assert check.refusal(code, "")
    assert check.failure()
    assert not check.refusal("app.element(12).read()", "")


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


# The request, the digit that belongs to it but not to its first two numbers, and what Calculator shows at the end.
LONGER_SUMS = [
    ("用计算器计算 1+2+3", 3, "1+2+3", "6"),
    ("用计算器算 12加7再乘3", 3, "19×3", "57"),
    ("用计算器计算 100-30-25", 5, "100-30-25", "45"),
    ("用计算器算 18*4，然后再加 9", 9, "72+9", "81"),
    ("用计算器算 18*4，然后 + 9", 9, "72+9", "81"),
    ("用计算器计算 (12+3)*4", 4, "(12+3)×4", "60"),
    ("用计算器计算 4*(12+3)", 4, "4×(12+3)", "60"),
    ("用计算器计算 12+3/6", 6, "12+3÷6", "12.5"),
    ("用计算器计算 60/2+3", 6, "60÷2+3", "33"),
    ("用计算器计算 1+2x3", 3, "1+2×3", "7"),
    ("用计算器计算十二除以三加四", 2, "12÷3+4", "8"),
    ("用计算器计算 2加3的和与 4 相乘", 4, "5×4", "20"),
    ("用计算器计算 12加7，把 5 也加上", 5, "19+5", "24"),
    ("用计算器计算 12加7，再除 5", 5, "19÷5", "3.8"),
    ("用计算器把当前显示的数字乘以 3，再减 5", 5, "9-5", "4"),
    ("用计算器计算 12+3 的平方", 5, "15²", "225"),
    ("用计算器计算 200+10%", 5, "200+10%", "220"),
    ("用计算器计算 1.5加2加3", 5, "1.5+2+3", "6.5"),
    ("用计算器计算 1,250+3", 2, "1250+3", "1253"),
    ("用计算器计算 3+1,250", 2, "3+1250", "1253"),
    ("用计算器计算 5加三亿", 0, "5+300000000", "300000005"),
]


@pytest.mark.parametrize("command,digit,shown,result", LONGER_SUMS)
async def test_a_longer_calculation_is_not_judged_by_its_first_two_numbers(command, digit, shown, result):
    from openskydive_bridge.task_outcome import TaskOutcome

    tree = CALC + f"4 text {shown}\n6 text {result}\n1{digit} button {digit}"
    ended, refused = await replay(command, tree, code=f"app.element(1{digit}).click()")
    assert (ended, refused) == ("done", [None])
    assert not TaskOutcome(command).calculation_hint()


@pytest.mark.parametrize("words", [
    "{}，再减去 5", "{}，再减少 5", "{}，结果和 5 相除", "{}，再除以它本身", "{}，加进 5 里", "{}，再被 5 除", "{}，再乘以它本身",
    "{} 的立方", "{} 的三次方", "{} 开方", "{} 的平方根", "根号 {}", "√({})", "{}²", "{}^2", "{} 的倒数", "{} 的阶乘",
    "{} 的平均数", "{} 的四分之三", "{} 的一半", "{} 的两倍", "100-({})", "100/({})", "({})-(5)", "({})（÷5）", "5+（{}）", "{}％",
    "-({})", "负（{}）",
])
def test_every_wording_of_further_arithmetic_leaves_the_sum_unchecked(words):
    from openskydive_bridge.task_outcome import TaskOutcome

    assert TaskOutcome("用计算器计算 " + words.format("37+48")).calc is None
    assert TaskOutcome("用计算器计算 " + words.format("三十七加四十八")).calc is None


@pytest.mark.parametrize("command", [
    "用计算器算一下 37 加 48。",
    "用计算器先清除之前的内容，再计算 37 加 48，把结果添加到备忘录第 3 行。",
    "用计算器计算 37 加 48，看看是不是等于 85，删除 2 条旧记录。",
    "用计算器计算 37+48，写进 12 月 23 日的日记。",
    "用计算器计算（37+48），用加法，不要用乘法。",
    "打开计算器，三十七加四十八等于几？除了计算器什么都别打开。",
])
async def test_other_words_and_numbers_do_not_stop_the_check_of_one_sum(command):
    from openskydive_bridge.task_outcome import TaskOutcome

    assert (await replay(command, CALC + "4 text 37+48\n6 text 85"))[0] == "done"
    assert (await replay(command, CALC + "4 text 37+48\n6 text 84"))[0] == "failed"
    check = TaskOutcome(command)
    check.saw(CALC + "4 text 0\n16 button 6")
    assert check.refusal("app.element(16).click()", "")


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
