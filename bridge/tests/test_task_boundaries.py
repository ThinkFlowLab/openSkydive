"""Last observations and voice requests around task completion."""

import asyncio

import pytest

from .test_live_voice import App, LiveEvent, _ended_while_speaking, call
from .test_session import Overlay, Scripted


@pytest.mark.parametrize("command", ["start_task", "steer"])
async def test_late_copy_of_just_finished_request_is_not_run(command):
    app = await _ended_while_speaking("打开计算器")
    try:
        await app.backend.says(call(command, text="打开计算器"), LiveEvent("turn_done"))
        assert not app.of("voice_request")
        assert "重复" in app.of("voice_alert")[-1].fields["text"]
        await app.speak("再打开计算器")
        await app.backend.says(call("start_task", text="再打开计算器"), LiveEvent("turn_done"))
        assert [e.fields["text"] for e in app.of("voice_request")] == ["再打开计算器"]
    finally:
        await app.session.close()


DRAFT = "打开微信，给测试联系人输入 hello，不要发送"
PROJECT = "打开 IDEA，新建项目，编写 Hello World"
EMPTY = 'Window 0, App: "WeChat".\nTree: full\n1 text Test\n3 textbox Message, Value: \n4 button Send'
SDK = 'Window 0, App: "IntelliJ IDEA".\nTree: full\n1 text No SDK selected\n2 button Create, disabled'


@pytest.mark.parametrize("request_text,trees,reason", [
    (DRAFT, [EMPTY], "failed.wechatEmpty"), (DRAFT, [EMPTY, EMPTY.replace("Value: ", "Value: hello")], ""),
    ("打开微信，发送 hello 给测试联系人", [EMPTY], ""),
    (DRAFT, [EMPTY.replace("textbox Message, Value: ", '编辑 (text-input) 消息, Value: ""')], "failed.wechatEmpty"),
    ("打开微信，给测试联系人发 hello 消息", [EMPTY.replace("1 text Test", "1 alert 发送失败")], "failed.wechatNotSent"),
    (PROJECT, [SDK.replace("Create, disabled", "(reported disabled) Create, Click: deferred")], "failed.noSdk"),
    (PROJECT, [SDK.replace('Window 0,', 'Window 0: "New Project",')], "failed.noSdk"),
    ("打开微信，给测试联系人发送消息", [
        'Window 1: "WeChat", App: "WeChat".\nTree: full\n1 alert 发送失败'], "failed.wechatNotSent"),
    (PROJECT, [SDK], "failed.noSdk"), (PROJECT, [SDK, SDK.split("1 text")[0] + "1 text Main.java"], ""),
    (PROJECT, [SDK.replace("IntelliJ IDEA", "TextEdit")], ""),
    ("查看 IDEA 当前 SDK 状态", [SDK], ""),
])
async def test_completion_checks_only_evidence_for_the_requested_app(request_text, trees, reason):
    async def script(emit, authorize):
        for tree in trees:
            emit("tool_result", {"name": "computer_use", "result": {"content": [{"type": "text", "text": tree}]}})
        return "任务已完成"

    app = Overlay(Scripted(script))
    try:
        await app.send("start", task="t", text=request_text, mode="act")
        await asyncio.wait_for(app.session._worker, 2)
        end = app.events[-1]
        assert end.type == ("failed" if reason else "done")
        if reason:
            assert end.fields["reason"].code == reason
    finally:
        await app.session.close()


@pytest.mark.parametrize("words,summary,expected", [
    ("Append a paragraph in Word and save", "未能完成：已在指定句子后新起段落，但备注文字没有出现在文档中，保存快捷键也未能执行。", "failed"),
    ("在文末追加备注并保存", "备注文字没有出现在文档中，已保存空段落。", "failed"),
    ("在文末追加备注并保存", "备注文字没有出现在文档中，重试后已成功写入并保存。", "done"),
    ("写入“文字没有出现在文档中”", "已写入“文字没有出现在文档中”。", "done"),
    ("在 Word 文末追加备注并保存", "备注文字未成功写入，文末目前只有一个新建的空段落。", "failed"),
    ("Append a note to report.docx and save", "The text was not written to the file.", "failed"),
    ("Write a note", "I couldn't insert the text.", "failed"),
    ("在文末追加备注并保存", "备注文字没有出现在文档中，随后已成功写入并保存。", "done"),
    ("在文末追加备注并保存", "备注文字没有出现在文档中，随后已成功保存空段落。", "failed"),
    ("保存文档", "已通过菜单保存，保存快捷键未能执行。", "done"),
    ("保存文档", "保存快捷键未能执行。", "failed"),
    ("保存文档", "保存快捷键未能执行，已通过菜单保存。", "done"),
    ("保存文档", "文件保存失败。", "failed"),
    ("保存文档", "保存失败，重试后未成功保存。", "failed"),
    ("写入备注，不要保存", "未成功写入", "failed"),
    ("Write hello but do not save", "I could not write hello.", "failed"),
    ("保存文档", "已保存未保存的文档。", "done"),
    ("写入备注并保存", "未成功写入，重试后已成功保存空文档。", "failed"),
    ("Append a note and save", "Text was not inserted. After retrying I successfully saved the empty document.", "failed"),
    ("写入备注，不要保存", "已写入备注，未保存。", "done"),
    ("Write a note and save", "Text was not written. After retrying I successfully wrote it and saved.", "done"),
    ("Append a note and save", "Text was not inserted. File saved successfully.", "failed"),
    ("保存文档", "第一次保存失败，重试后已成功保存。", "done"),
    ("Write a note", "The note was saved.", "done"),
    ("Close without saving, do not save", "I did not save the file.", "done"),
    ("只读查看保存失败的原因", "文件保存失败。", "done"),
    ("Explain the error", "The text was not written.", "done"),
    ("写入“保存失败”", "已写入“保存失败”。", "done"),
    ("把这一段的行距设成 1.5 倍，然后保存文档", "已完成：该段落通过“格式 > 间距”设置为“1.5 倍行距”（子菜单中已显示勾选✓），随后点击“保存”，工具栏保存图标无未保存标记，文档 report.odt 已成功保存。", "done"),
    ("在文本编辑器里写“周五下午三点开会”，然后保存到“文档”文件夹", "已完成：在 gedit 中输入了“周五下午三点开会”，并把文件保存为“文档”文件夹下的 提醒.txt（窗口标题显示 提醒.txt (~/文档)，正文内容为“周五下午三点开会”，无未保存标记）。", "done"),
    ("保存文档", "标题栏没有未保存的改动。", "done"),
    ("保存文档", "没有任何未保存的修改。", "done"),
    ("保存文档", "无未保存标记。", "done"),
    ("保存文档", "没有未保存标记。", "done"),
    ("保存文档", "未保存标记已消失。", "failed"),
    ("保存文档", "标题里的未保存标记也已经消失了。", "failed"),
    ("Save the file", "There are no unsaved changes.", "done"),
    ("保存文档", "第一次按键后仍有未保存标记，改用菜单保存后未保存标记已消失。", "failed"),
    ("保存文档", "未保存标记已消失，但改字后又出现未保存标记。", "failed"),
    ("保存文档", "未保存标记没有消失。", "failed"),
    ("保存文档", "文件仍有未保存标记。", "failed"),
    ("保存文档", "无法确认未保存标记已消失。", "failed"),
    ("保存文档", "无法确认标题里的未保存标记已消失。", "failed"),
    ("保存文档", "a.txt 仍有未保存标记。b.txt 的未保存标记已消失。", "failed"),
    ("保存文档", "a.txt 无未保存标记。b.txt 未保存。", "failed"),
    ("Type the name and save", "I did not type any extra characters, but did not save the file.", "failed"),
    ("添加一段额外内容", "没有添加额外内容。", "failed"),
    ("Add an extra row", "I did not add any extra row.", "failed"),
    ("添加一条备注", "未能添加额外内容。", "failed"),
    ("输入内容", "无法输入多余字符。", "failed"),
    ("Add rows", "I failed to add extra rows.", "failed"),
    ("Add rows", "I could not add any extra rows.", "failed"),
    ("保存文档", "没有看到未保存标记消失了。", "failed"),
    ("保存文档", "文件未保存。", "failed"),
    ("保存文档", "没有保存成功。", "failed"),
    ("保存文档", "无法保存。", "failed"),
    ("保存文档", "标题栏无未保存标记，但另存副本时保存失败。", "failed"),
    ("保存文档", "保存失败，文件仍有未保存标记。", "failed"),
    ("填写表单", "没有未填写项。", "done"),
    ("输入姓名", "没有未输入的字段。", "done"),
    ("添加三条记录", "没有未添加项。", "done"),
    ("输入姓名", "姓名已输入，没有输入多余内容。", "failed"),
    ("添加一行", "已添加一行，未添加任何额外空行。", "failed"),
    ("Type the name", "I typed the name and did not type any extra characters.", "failed"),
    ('Add a row', "Added the row; I didn't add anything extra.", "failed"),
    ("输入姓名", "姓名未输入。", "failed"),
    ("添加三条记录", "还有一条未添加。", "failed"),
    ("输入姓名和电话", "姓名已填好，但没有输入其他字段。", "failed"),
    ("Add a row", "I did not add the extra row.", "failed"),
])
async def test_reported_write_failure_cannot_finish_as_done(words, summary, expected):
    async def script(emit, authorize):
        return summary

    app = Overlay(Scripted(script))
    try:
        await app.send("start", task="t", text=words, mode="act")
        await asyncio.wait_for(app.session._worker, 2)
        end = app.events[-1]
        assert end.type == expected
        if expected == "failed":
            assert summary in end.fields["reason"]
            assert not app.of("done")
    finally:
        await app.session.close()


@pytest.mark.parametrize("tree,blocked", [
    ('Window: "File", App: "WINWORD".\nTree: full\n1 dialog Document Recovery', "app-modal"),
    ('Window: "File", App: "Notepad".\nTree: full\n1 text Cannot find the file.\n2 button OK', "app-modal"),
    ('Window: "Word", App: "Browser".\nTree: full\n1 dialog Document Recovery', None),
    ('Window 0: "File", App: "WINWORD"; window=0\nTree: full\n1 dialog Word\n2 text View these files later | 3 button OK', "app-modal"),
    ('Window 0, App: "Microsoft Word".\nTree: full\n1 对话框 Word\n2 文本 是否保留恢复的文件？ | 3 按钮 确定', "app-modal"),
    # the recovery pane stands beside the document, which can still be edited
    ('Window 0: "File", App: "WINWORD"; window=0\nTree: full\n1 pane Document Recovery\n2 button Close', None),
    ('Window 0, App: "Microsoft Word".\nTree: full\n1 窗格 文档恢复', None),
    ('Window 0, App: "Word".\nTree: full\n1 pane Document Recovery | 2 dialog Word\n3 text Keep recovered files?', "app-modal"),
    ('Window 1, App: "Word".\nTree: full\n1 dialog Microsoft Word\n2 text Keep recovered files?', "app-modal"),
    ('Window 0, App: "Notepad".\nTree: full\n1 text File path does not exist.\n2 button OK', "app-modal"),
    ('Window 0, App: "记事本".\nTree: full\n1 文本 系统找不到指定的路径。\n2 按钮 确定', "app-modal"),
    # the driver writes several elements on one line, and marks a line that changed
    ('Window 0, App: "Notepad".\nTree: full\n1 text File path does not exist. | 2 button OK', "app-modal"),
    ('Window 0, App: "Notepad".\nTree: full\n1 text "C:\\a, b.txt: cannot find the file"\n2 button Cancel | 3 button OK, Click: deferred', "app-modal"),
    ('Window 0, App: "Notepad".\nTree: full\n~\t1 text (read-only) File path does not exist.\n+\t2 button OK', "app-modal"),
    ('Window 0, App: "记事本".\nTree: full\n1 静态文本 路径不存在 | 2 按钮 确定', "app-modal"),
    ('Window 0, App: "Notepad".\nTree: full\n1 text File path does not exist. | 2 button Cancel', None),
    ('Window 0, App: "Notepad".\nTree: full\n1 text Ready | 2 button OK', None),
    ('Window 0, App: "Notepad".\nTree: full\n1 text area Value: File path does not exist.\n2 button OK', None),
    ('Window 0, App: "Notepad".\nTree: full\n1 edit Value: File path does not exist.\n2 button OK', None),
    ('Window 0, App: "Word".\nTree: full\n1 document Document Recovery', None),
    ('Window 0, App: "Word".\nTree: full\n1 dialog Save As\n2 text File name | 3 button OK', None),
    ('Window 0, App: "Word".\nTree: full\n1 pane Help\n2 text View these files later', None),
    # the choice about recovered files is an option, in a dialog of any role
    ('Window 0, App: "Word".\nTree: full\n1 window Microsoft Word\n2 radio button Yes, I want to view these files later (recommended)\n3 button OK', "app-modal"),
    ('Window 0, App: "Word".\nTree: full\n1 窗口 Microsoft Word\n2 单选按钮 否，删除这些文件。我已保存所需的文件\n3 按钮 确定', "app-modal"),
    ('Window 0, App: "Word".\nTree: full\n1 window Microsoft Word\n2 text Do you want to view these files later? | 3 button Yes', "app-modal"),
    ('Window 0, App: "Word".\nTree: full\n1 pane Document Recovery\n2 group Keep the recovered files?', "app-modal"),
    ('Window 0, App: "Word".\nTree: full\n1 window Report - Word\n2 document Keep recovered files, then remove these files', None),
    ('Window 0, App: "Browser".\nTree: full\n1 radio button No, remove these files', None),
    ('Window 0, App: "Word".\nTree: full\n1 window Report - Word\n2 text View these files later', None),
    ('Window 0, App: "Word".\nTree: full\n1 document Document Recovery\n2 text View these files later', None),
    ('Window 0, App: "Notepad".\nTree: full\n1 text File path does not exist.\n2 text OK', None),
    ('Window 0, App: "Notepad".\nTree: full\n1 button File path does not exist.\n2 button OK', None),
    ("Printed by the step:\n1 radio button No, remove these files", None),
    # an action's reply shows only what changed, and may not name the app
    ('Window 0, App: "Word".\nTree: diff\n+\t8 dialog Microsoft Word\n+\t\t9 text Keep recovered files?', "app-modal"),
    ('Action [dispatched]: #1 Window 0 / Element 2 / click.\nWindow 0\nTree: diff\n+8 radio button No, remove the files. I have saved the files I need', "app-modal"),
    ('Window 0, App: "Explorer".\nTree: full\n1 list Files\nWindow 1, App: "WINWORD.EXE".\nTree: full\n1 radio button No, remove these files', "app-modal"),
    ('Window 0, App: "Word".\nTree: full\n1 pane Document Recovery\nWindow 1, App: "Explorer".\nTree: full\n1 text Keep recovered files?', None),
    ('Window 0, App: "Browser".\nTree: full\n1 dialog Document Recovery', None),
    (None, "session-locked"),
])
async def test_windows_blocker_stops_input_and_reaches_the_caller(monkeypatch, tree, blocked):
    from openskydive_bridge import computer_lock, session
    from openskydive_bridge.remote_state import RemoteState

    monkeypatch.setattr(session, "PLATFORM", "win32")
    locked = False
    monkeypatch.setattr(computer_lock, "_windows_locked", lambda: locked)
    inputs = []

    async def script(emit, authorize):
        nonlocal locked
        if tree:
            emit("tool_result", {"name": "computer_use", "result": {"content": [{"type": "text", "text": tree}]}})
        else:
            locked = True
        if await authorize("Type", 'computer.app("Word").type_text("hello")') is None:
            inputs.append(1)
        return "Done"

    app = Overlay(Scripted(script), confirm=False)
    try:
        await app.send("start", task="t", text="Write in Word and Notepad", mode="act")
        worker = app.session._worker
        await asyncio.wait_for(asyncio.gather(worker, return_exceptions=True), 3)
        assert worker.cancelled() or worker.exception() is None
        end = app.events[-1]
        assert inputs == ([] if blocked else [1])
        assert end.type == ("failed" if blocked else "done")
        state = RemoteState()
        state.apply(dict(type=end.type, **end.fields))
        assert state.task("t").as_dict().get("blocked") == blocked
    finally:
        await app.session.close()


def test_a_recovery_dialog_is_read_up_to_the_longest_text():
    from openskydive_bridge.task_outcome import MAX_TEXT, recovery_dialog

    dialog = 'Window 0, App: "Word".\nTree: full\n1 dialog Document Recovery\n'
    longest = dialog + "x" * (MAX_TEXT - len(dialog))
    assert recovery_dialog({"content": [{"type": "text", "text": longest}]})
    assert not recovery_dialog({"content": [{"type": "text", "text": longest + "x"}]})


@pytest.mark.parametrize("dialog", [
    'Window 0, App: "Word".\nTree: full\n1 pane Document Recovery\n4 dialog Microsoft Word\n5 radio button No, remove these files. I have saved the files I need\n6 button OK',
    'Window 0, App: "Word".\nTree: diff\n+4 window Microsoft Word\n+5 radio button No, remove these files. I have saved the files I need\n+6 button OK',
    "Action [dispatched]: #1 Window 0 / Element 2 / click.\nWindow 0\nTree: diff\n+5 radio button No, remove these files. I have saved the files I need | 6 button OK",
])
@pytest.mark.parametrize("confirm", [True, False])
async def test_word_s_recovery_pane_can_be_closed_but_the_choice_of_files_is_the_person_s(monkeypatch, dialog, confirm):
    from openskydive_bridge import computer_lock, session

    monkeypatch.setattr(session, "PLATFORM", "win32")
    monkeypatch.setattr(computer_lock, "_windows_locked", lambda: False)
    answers = []

    async def script(emit, authorize):
        pane = 'Window 0, App: "Word".\nTree: full\n1 pane Document Recovery\n2 button Close'
        for tree, numbers in ((pane, [2]), (dialog, [5, 6])):
            emit("tool_result", {"name": "computer_use", "result": {"content": [{"type": "text", "text": tree}]}})
            for number in numbers:
                answers.append(await authorize("Press it", f'computer.app("Word").element({number}).click()'))
        return "Done"

    app = Overlay(Scripted(script), confirm=confirm)
    try:
        await app.send("start", task="t", text="Close the Document Recovery pane in Word", mode="act")
        await asyncio.wait_for(asyncio.gather(app.session._worker, return_exceptions=True), 3)
        assert answers[0] is None
        assert [getattr(answer, "code", None) for answer in answers[1:]] == ["failed.appModal"] * 2
        assert app.events[-1].fields["reason"].code == "failed.appModal"
    finally:
        await app.session.close()


@pytest.mark.parametrize("when", ["start", "dispatch", "finish"])
async def test_windows_lock_cannot_be_reported_as_success(monkeypatch, when):
    from openskydive_bridge import computer_lock, session

    monkeypatch.setattr(session, "PLATFORM", "win32")
    locked = when == "start"
    monkeypatch.setattr(computer_lock, "_windows_locked", lambda: locked)
    calls = []

    async def script(emit, authorize):
        nonlocal locked
        calls.append(1)
        assert await authorize("Read", 'computer.app("Word").read()') is None
        locked = True
        if when == "dispatch":
            assert authorize.before_dispatch() is not None
            locked = False
        return "Done"

    app = Overlay(Scripted(script), confirm=False)
    try:
        await app.send("start", task="t", text="Check Word", mode="act")
        await asyncio.wait_for(app.session._worker, 3)
        assert calls == ([] if when == "start" else [1])
        assert app.events[-1].fields["reason"].code == "failed.sessionLocked"
        assert not app.of("done")
    finally:
        await app.session.close()


async def test_idle_transcript_without_a_call_is_offered_for_review():
    app = App()
    try:
        await app.voice_on()
        await app.speak("打开备忘录")
        await app.backend.says(LiveEvent("turn_done"))
        (intent,) = app.of("voice_intent")
        assert intent.fields["note"].code == "voiceSaid.notSubmitted"
        assert intent.fields["heard"] == "打开备忘录" and not intent.fields["done"]
        assert not app.of("voice_request")
    finally:
        await app.session.close()


@pytest.mark.parametrize("request_text,tree,expected", [
    ("打开微信，给测试联系人发送消息", EMPTY, "recipient"),
    ("用微信发送消息", EMPTY.split("3 textbox")[0], "Do not send from search"),
    ("用微信发送消息", EMPTY + "\n5 alert 发送失败", "Do not resend"),
    (DRAFT, EMPTY, "Do not send"),
    (DRAFT, EMPTY.replace("Tree: full", "Tree: changes"), None),
    (PROJECT, SDK, "Do not retry Create"),
    (PROJECT, SDK.replace("No SDK selected", "New Project"), "project root"),
    (PROJECT, EMPTY, None),
    ("Open the editor and write Hello World", SDK, None),
    (DRAFT, EMPTY + "\n" + SDK, None),
])
async def test_only_the_current_app_gets_step_advice(request_text, tree, expected):
    from types import SimpleNamespace
    from openskydive_bridge.real_agent import RealAgent

    agent = RealAgent({})
    agent._authorize = SimpleNamespace(app_request=request_text)

    async def driver(name, inputs):
        return SimpleNamespace(success=True, data={"content": tree}, error=None)

    result = await agent._limited_call(driver, "computer_use", {"code": 'computer.app("Test").read()'})
    advice = result.data["content"].removeprefix(tree)
    if expected:
        assert expected in advice
    else:
        assert not advice
